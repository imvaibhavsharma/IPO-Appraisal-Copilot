"""Generate stage: calculate, policy, freeze, IPO Working and IC Note from one frozen version (s8_generate)."""

import io
import re
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from tests.api_support import assert_excel_views_valid

D = Decimal


@pytest.fixture
def case(session):
    from app.models.case import Case
    from app.models.enums import (Availability, Confidence, ExceptionType, IpoType, PeriodType, ReportingBasis,
                                  Severity, ValidationStatus)
    from app.models.exception import ExceptionRecord
    from app.models.extracted_field import ExtractedField

    c = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
             appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(c)
    session.flush()

    def add(key, value, unit=None, basis=ReportingBasis.NOT_APPLICABLE, period=None):
        f = ExtractedField(case_id=c.id, field_name=key, unit=unit, reporting_basis=basis,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=5, page_label="1")
        if period:
            f.period_type, f.period_start, f.period_end, f.period_months, f.period_label = (
                PeriodType.FULL_YEAR, date(period - 1, 4, 1), date(period, 3, 31), 12, f"FY{period % 100}")
        f.value = value
        session.add(f)

    add("issue.price_band_lower", D("665"), "INR_per_share")
    add("issue.price_band_upper", D("700"), "INR_per_share")
    add("issue.type", "ofs")
    for year, rev, pat in ((2024, "4281890000", "685430000"), (2025, "4690800000", "727570000"),
                           (2026, "3626480000", "508800000")):
        add("financial.revenue_from_operations", D(rev), "INR", ReportingBasis.CONSOLIDATED, year)
        add("financial.pat", D(pat), "INR", ReportingBasis.CONSOLIDATED, year)
    session.add(ExceptionRecord(case_id=c.id, type=ExceptionType.MISSING_FIELD, severity=Severity.CRITICAL,
                                blocking=True, linked_records=[], description="issuer.industry not found",
                                created_by="test"))
    session.flush()
    return c


def _generate(session, store, case, monkeypatch, recalc=None):
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)      # LibreOffice is slow; tested apart
    if recalc is None:                                                          # recalculation tested apart too
        monkeypatch.setattr(excel_recalc, "recalculate", lambda xlsx, timeout=180: None)
    out = orchestrator.run_generate(session, store, case.id, generated_at=datetime(2026, 12, 12, tzinfo=UTC))
    session.flush()
    return out


def test_both_files_from_one_frozen_version_draft_while_critical_open(session, case, tmp_path, monkeypatch):
    from docx import Document as Docx
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage

    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    assert g.version_number == 1 and g.draft and set(g.outputs) == {"xlsx", "docx"}
    assert "LibreOffice" in g.notes[0]
    assert set(g.tests) == {f"R{i}" for i in range(1, 8)} | {                    # R1-R7 and the checklist
        "RBI_DEFAULTER", "TRACK_RECORD", "LITIGATION", "DEFAULTS", "LISTING", "CONFLICT_OF_INTEREST"}
    assert "Pass" not in g.conclusion or "Eligible" in g.conclusion                  # never a recommendation

    assert_excel_views_valid(store.get(g.outputs["xlsx"]))
    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    assert wb["Version changes"]["A3"].value.startswith("No earlier version of a document")   # no DRHP here
    cover = {ws_row[0].value: ws_row[1].value for ws_row in wb["Cover"].iter_rows(min_row=5) if ws_row[0].value}
    assert wb["Cover"]["A3"].value == "DRAFT" and cover["Manifest hash"] == g.manifest_hash
    assert all(wb[name].protection.sheet for name in wb.sheetnames)
    formulas = [c.value for row in wb["Calculations"].iter_rows(min_row=3, min_col=5, max_col=5) for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert formulas, "at least one live formula"
    for f in formulas:                                   # every reference is an input or metric cell
        assert f.startswith("=IFERROR(")
        refs = re.findall(r"[A-Za-z]+!\$[A-Z]+\$\d+", f)
        assert refs and all(r.startswith(("Inputs!$E$", "Calculations!$E$")) for r in refs), f
    growth = next(r for r in wb["Calculations"].iter_rows(min_row=3, values_only=True)
                  if r[0] == "Revenue growth yoy" and r[3] == "FY25")
    expected = D("4690800000") / D("4281890000") - 1                                # the engine's value beside it
    assert abs(D(str(growth[5])) - expected) < D("1e-12")                         # xlsx stores doubles: display precision

    doc = Docx(io.BytesIO(store.get(g.outputs["docx"])))
    assert "DRAFT" in doc.sections[0].header.paragraphs[0].text
    from docx.oxml.ns import qn                                              # the PDF uses the same font
    fonts = doc.styles["Normal"].element.rPr.find(qn("w:rFonts"))
    assert fonts.get(qn("w:ascii")) == "Calibri" and fonts.get(qn("w:asciiTheme")) is None
    assert all(r._tr.trPr is not None and r._tr.trPr.find(qn("w:cantSplit")) is not None
               for t in doc.tables for r in t.rows)                          # no row splits across a page
    texts = [p.text for p in doc.paragraphs]
    rec = texts.index("Recommendation:")
    assert texts[rec + 1].startswith("Left empty by design")
    signoff = [t for t in doc.tables if t.rows[0].cells[0].text == "Reviewer"]
    assert signoff and all(r.cells[1].text == "" for r in signoff[0].rows)          # the box is empty
    assert any("[Calculated]" in t for t in texts) and any("[AI narrative]" in t for t in texts)


def test_ic_note_follows_the_bank_template_and_keeps_facts_calculations_and_judgement_apart(session, case, tmp_path,
                                                                                            monkeypatch):
    """The desk's own IC Note layout (its headings, order and tables), then Annexure 2 with the policy's required
    contents, each with verified facts, system calculations and an empty reviewer-judgement box; the recommendation's
    decision left empty with only computed proposal parameters prefilled."""
    from docx import Document as Docx

    from app.core.storage import LocalStorage
    from app.models.ic_note_section import IcNoteSection
    from app.pipeline.s8_generate.ic_note import TEMPLATE_VERSION, load_sections

    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    doc = Docx(io.BytesIO(store.get(g.outputs["docx"])))
    texts = [p.text for p in doc.paragraphs]
    specs = load_sections()
    names = [s["name"] for s in specs]
    heads = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    want = [s["heading"] for s in specs if s.get("heading")]
    assert [h for h in heads if h in want] == want and TEMPLATE_VERSION == "bank-layout.1"
    assert heads[:4] == ["EXECUTIVE SUMMARY", "Promoter Background:", "Background", "COMPETITIVE STRENGTHS:"]
    annex2 = next(h for h in heads if h.startswith("Annexure 2"))
    assert heads.index("Annexure 1") < heads.index(annex2) < heads.index("Key risks")
    for required in ("Memo header", "Promoter background", "Board composition", "Promoter track record",
                     "Industry outlook", "Listing price and stop-loss views", "Capital market exposure",
                     "Investment policy guidelines", "Deviation", "Regulatory limits", "Sign-off", "Annexure 1"):
        assert required in names
    assert {"Verified facts", "System calculations", "Reviewer judgement", "Pages for the reviewer"} <= set(texts)
    judgement = [tb for tb in doc.tables if "To be written by the reviewer." in tb.rows[0].cells[0].text]
    assert judgement and all("[Reviewer judgement]" in tb.rows[0].cells[0].text for tb in judgement)
    memo = next(tb for tb in doc.tables if tb.rows[0].cells[0].text == "Date")
    assert [r.cells[0].text for r in memo.rows] == ["Date", "To", "From", "Subject"]
    assert memo.rows[3].cells[1].text.startswith("Approval for investment in IPO of ")
    first = lambda label: next(tb for tb in doc.tables if tb.rows[0].cells[0].text == label)  # noqa: E731
    assert [r.cells[0].text for r in first("Issuer").rows] == [
        "Issuer", "Sector / Industry / Date of Inc.", "Business", "Promoter/s", "Reg. Office & Corp Office",
        "Present Issue – Details", "EPS & P/E Ratio", "Date of Issue Opening / Closure", "Lead Manager / Book Runner",
        "Underwritten by", "Listing Proposed", "Objects of Issue"]
    assert [c.text for c in first("Limits").rows[0].cells] == ["Limits", "Narration", "Amt (In Crs)",
                                                                "Current exposure", "Available Limit",
                                                                "Application Amt"]
    assert [r.cells[0].text for r in first("Amount Reserved under QIB Investors").rows][1:4] == [
        "Present Investment proposal", "Amount to be Blocked for No of days", "Tentative Date of Listing of Shares"]
    assert [c.text for c in first("Name").rows[0].cells] == ["Name", "Limit", "Applicable limit in amount",
                                                              "Proposed Investment"]
    start, end = texts.index("Recommendation:"), texts.index("Annexure 1")
    assert texts[start + 1].startswith("Left empty by design")
    assert "Computed proposal parameters (not a recommendation)" in texts[start:end]
    sign = next(tb for tb in doc.tables if tb.rows[0].cells[0].text == "Reviewer")
    assert all(r.cells[1].text == "" for r in sign.rows)                           # the decision is the reviewer's
    assert {"Proposed By", "Checked By", "Submitted for approval.", "Approved by"} <= set(texts)
    assert any(t.startswith("No Deviation") and "no deviation recorded" in t for t in texts)
    tags = {s.section_name: s.paragraph_tags for s in session.query(IcNoteSection)}
    assert "Reviewer judgement" in tags["Industry outlook"] and "AI narrative" in tags["Competitive strengths"]
    # a section that prints a gap (a Not available line, pending bank inputs, no narrative) is tagged with it
    assert "Not available" in tags["Capital market exposure"] and "Not available" not in tags["Deviation"]
    paras = doc.paragraphs
    at = [i for i, p in enumerate(paras) if p.style.name.startswith("Heading")]
    body = {paras[i].text: [p.text for p in paras[i + 1:(at[k + 1] if k + 1 < len(at) else len(paras))]]
            for k, i in enumerate(at)}
    for s in specs:
        if s.get("heading"):
            gap = any(t.endswith("[Not available]") or t.startswith("AI narrative not") for t in body[s["heading"]])
            assert ("Not available" in tags[s["name"]]) == gap, s["name"]


def test_ipo_summary_sheet_links_each_item_to_its_record_rounded_for_display_only(session, case, tmp_path,
                                                                                monkeypatch):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage
    from app.pipeline.s8_generate import excel_working
    from app.pipeline.s8_generate.excel_working import display_formula, display_value

    assert display_value(Decimal("8520900000.4"), {"unit": "crore", "dp": 2, "rounding": "truncate"}) == \
        Decimal("852.09")
    assert display_value(Decimal("0.212527"), {"unit": "pct", "dp": 2, "rounding": "half_up"}) == Decimal("21.25")
    assert display_value(Decimal("339990"), {"unit": "lakh", "dp": 2, "rounding": "down"}) == Decimal("3.39")
    assert display_formula("Calculations!$E$9", {"unit": "crore", "dp": 2, "rounding": "truncate"}) == \
        "=TRUNC(Calculations!$E$9/10000000,2)"
    seen = {}
    real = excel_working.build_workbook

    def spy(*a, **kw):
        out = real(*a, **kw)
        seen.update(kw["expected"])
        return out

    monkeypatch.setattr(excel_working, "build_workbook", spy)
    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    assert wb.sheetnames[:4] == ["IPO working", "IPO Summary", "Cover", "Key figures"]
    ws = wb["Key figures"]
    items = {ws.cell(r, 1).value: r for r in range(3, ws.max_row + 1)}
    assert {"Issue", "Valuation", "Shareholding"} <= set(items)
    formulas = [c.value for row in ws.iter_rows(min_row=3, min_col=2, max_col=3) for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert formulas and all(re.search(r"(Calculations|Inputs)!\$[A-Z]+\$\d+", f) for f in formulas)
    summary = {k: v for k, v in seen.items() if k[0] == "Key figures"}
    assert summary and all(isinstance(v, Decimal | date) for v in summary.values())
    assert len(summary) == len(formulas)                                       # every formula is reconciled


def test_rerun_is_the_same_version_and_resolving_lifts_draft(session, case, tmp_path, monkeypatch):
    from app.core.storage import LocalStorage
    from app.models.enums import ExceptionStatus
    from app.models.exception import ExceptionRecord
    from app.models.ic_note_section import IcNoteSection
    from app.pipeline.s8_generate.ic_note import load_sections

    store = LocalStorage(tmp_path)
    first = _generate(session, store, case, monkeypatch)
    again = _generate(session, store, case, monkeypatch)
    assert (again.version_number, again.metrics_written, again.manifest_hash) == (1, 0, first.manifest_hash)
    assert session.query(IcNoteSection).count() == len(load_sections())             # once per section and version

    open_ex = session.query(ExceptionRecord).one()
    session.add(ExceptionRecord(case_id=case.id, record_id=open_ex.record_id, version=2, type=open_ex.type,
                                severity=open_ex.severity, blocking=True, linked_records=[],
                                description=open_ex.description, status=ExceptionStatus.RESOLVED,
                                rationale="entered by reviewer", resolved_by="user:reviewer", created_by="test"))
    session.flush()
    after = _generate(session, store, case, monkeypatch)
    assert after.version_number == 2 and not after.draft


def test_each_stage_of_the_run_is_timed_for_the_evaluation_report(session, case, tmp_path, monkeypatch):
    from app.core.storage import LocalStorage
    from app.pipeline import orchestrator

    g = _generate(session, LocalStorage(tmp_path), case, monkeypatch)
    assert set(g.timings) == set(orchestrator.GENERATE_STAGES)
    assert all(isinstance(t, float) and t >= 0 for t in g.timings.values())


def test_the_stage_timer_adds_up_repeated_stages_and_keeps_the_time_of_a_failed_one():
    from app.pipeline.orchestrator import timed

    timings: dict[str, float] = {}
    with timed(timings, "s2_parse"):
        pass
    first = timings["s2_parse"]
    with timed(timings, "s2_parse"):
        sum(range(10000))
    assert timings["s2_parse"] >= first
    try:
        with timed(timings, "s3_classify"):
            raise ValueError("unreadable page")
    except ValueError:
        pass
    assert "s3_classify" in timings


def test_indian_display_and_live_formula_refuses_missing_cells():
    from types import SimpleNamespace

    from app.pipeline.s6_calculate.registry import load_registry
    from app.pipeline.s8_generate.excel_working import live_formula
    from app.pipeline.s8_generate.ic_note import display

    assert display(D("2553609100"), "INR") == "₹255.36 crore"
    assert display(D("3648013"), "shares") == "36,48,013"
    assert display(D("-130370000"), "INR") == "₹-13.04 crore"
    assert display(None, "INR") == "Not available"
    spec = next(s for s in load_registry() if s.key == "pat_margin")
    m = SimpleNamespace(inputs=[{"arg": a, "record_id": f"r{i}"} for i, a in enumerate(spec.inputs)])
    cells = {f"r{i}": f"Inputs!$E${i + 3}" for i in range(len(spec.inputs))}
    assert live_formula(m, spec, cells).startswith("=IFERROR(")
    assert live_formula(m, spec, {}) is None                                          # never a formula on a guess


def test_printed_and_derived_borrowings_that_differ_raise_one_conflict(session, case):
    from app.models.enums import Availability, Confidence, ExceptionType, PeriodType, ReportingBasis, Severity
    from app.models.enums import MetricExceptionStatus as MS
    from app.models.enums import ValidationStatus
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s6_calculate.records import calculate_case

    for key, value in (("financial.total_borrowings", "500"), ("financial.current_borrowings", "300"),
                       ("financial.non_current_borrowings", "250"), ("financial.net_worth", "1000")):
        f = ExtractedField(case_id=case.id, field_name=key, unit="INR", reporting_basis=ReportingBasis.CONSOLIDATED,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=431, page_label="427",
                           period_type=PeriodType.AS_ON, period_end=date(2026, 3, 31), period_label="As at FY26")
        f.value = D(value)
        session.add(f)
    session.flush()
    out = calculate_case(session, case.id)
    de = out.results.one("debt_to_equity", basis=ReportingBasis.CONSOLIDATED)
    assert de.status == MS.CONFLICT_IN_INPUT and de.value is None                   # never silently picked
    (exc,) = out.exceptions
    assert exc.type == ExceptionType.CONFLICTING_VALUE and exc.severity == Severity.HIGH and exc.blocking
    assert exc.clear_before_final and "financial.total_borrowings 500 against metric.total_borrowings_derived 550" \
        in exc.description
    assert {link["record_type"] for link in exc.linked_records} == {"metric"}
    assert calculate_case(session, case.id).exceptions == []                        # not raised twice
    from app.api.writes import new_version
    from app.models.enums import ExceptionStatus

    session.add(new_version(exc, "user:r", status=ExceptionStatus.RESOLVED, rationale="computed used"))
    session.flush()
    assert calculate_case(session, case.id).exceptions == []      # the reviewer's resolution of this text holds


def test_a_metric_no_longer_produced_is_retired_and_never_read_as_latest(session, case):
    from sqlalchemy import select

    from app.models.calculated_metric import CalculatedMetric
    from app.models.enums import PriceBasis
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s6_calculate.records import RETIRED_NOTE, calculate_case, latest_metrics
    from app.pipeline.s8_generate.freeze import build_manifest

    def set_type(value):
        prev = session.scalars(select(ExtractedField).where(ExtractedField.case_id == case.id,
                                                            ExtractedField.field_name == "issue.type")
                               .order_by(ExtractedField.version.desc())).first()
        f = ExtractedField(record_id=prev.record_id, version=prev.version + 1, case_id=case.id,
                           field_name="issue.type", unit=None, reporting_basis=prev.reporting_basis,
                           availability=prev.availability, validation_status=prev.validation_status,
                           confidence=prev.confidence, created_by="test", page_index=5, page_label="1")
        f.value = value
        session.add(f)
        session.flush()

    def banded():
        return [m for m in latest_metrics(session, case.id)
                if m.metric == "fresh_issue_shares" and m.price_basis != PriceBasis.NONE]

    set_type("fresh")                                    # per band: fresh issue shares depend on the price
    calculate_case(session, case.id)
    first = banded()
    assert {m.price_basis for m in first} == {PriceBasis.LOWER, PriceBasis.UPPER}
    set_type("ofs")
    out = calculate_case(session, case.id)
    assert not banded() and not [m for m in out.records if m.metric == "fresh_issue_shares"
                                 and m.price_basis != PriceBasis.NONE]
    retired = [m for m in latest_metrics(session, case.id, include_retired=True) if m.note == RETIRED_NOTE]
    assert {m.record_id for m in first} <= {m.record_id for m in retired}
    assert all(m.result is None and m.version == 2 for m in retired if m.record_id in {f.record_id for f in first})
    ids = {r for r, _ in build_manifest(session, case.id)["calculated_metrics"]}
    assert not ids & {str(m.record_id) for m in retired}                          # never frozen into outputs
    assert session.scalars(select(CalculatedMetric).where(
        CalculatedMetric.record_id == first[0].record_id, CalculatedMetric.version == 1)).one()  # history kept
    set_type("fresh")                                    # produced again: the same record, next version
    calculate_case(session, case.id)
    revived = {m.record_id: m.version for m in banded()}
    assert revived == {m.record_id: 3 for m in first}
    calculate_case(session, case.id)
    assert {m.record_id: m.version for m in banded()} == revived                  # unchanged: nothing written


def test_excel_mismatch_blocks_export_once_and_a_clean_reconciliation_resolves_it(session, case, tmp_path,
                                                                                    monkeypatch):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage
    from app.models.enums import ExceptionStatus, ExceptionType
    from app.models.exception import ExceptionRecord
    from app.pipeline.s8_generate import excel_recalc

    def wrong(xlsx, timeout=180):                           # every formula cell recalculates to a wrong number
        wb = load_workbook(io.BytesIO(xlsx))
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and c.value.startswith("="):
                        c.value = 12345
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    store = LocalStorage(tmp_path)
    monkeypatch.setattr(excel_recalc, "recalculate", wrong)
    g = _generate(session, store, case, monkeypatch, recalc=False)
    assert g.outputs == {} and g.notes[0].startswith("Export blocked: Excel mismatch")
    assert not list(tmp_path.rglob("*.xlsx")) and not list(tmp_path.rglob("*.docx"))     # nothing stored
    (exc,) = [e for e in session.query(ExceptionRecord) if e.type == ExceptionType.EXCEL_MISMATCH]
    assert exc.blocking and exc.clear_before_final and "(Python " in exc.description and "Excel 12345" in exc.description
    assert exc.linked_records and exc.linked_records[0]["record_type"] == "metric"
    again = _generate(session, store, case, monkeypatch, recalc=False)
    assert again.outputs == {} and "(already open)" in again.notes[0]
    assert len([e for e in session.query(ExceptionRecord) if e.type == ExceptionType.EXCEL_MISMATCH]) == 1

    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180:
                        excel_recalc.Reconciliation(checked=len(expected)))
    clean = _generate(session, store, case, monkeypatch, recalc=False)
    assert clean.outputs and clean.notes[0].startswith("Excel reconciled")
    latest = max((e for e in session.query(ExceptionRecord) if e.record_id == exc.record_id), key=lambda e: e.version)
    assert latest.status == ExceptionStatus.RESOLVED and "formula cells match Python" in latest.rationale


@pytest.mark.skipif(__import__("app.pipeline.s8_generate.excel_recalc", fromlist=["x"]).soffice_path() is None,
                    reason="LibreOffice not installed")
def test_real_recalculation_of_a_generated_workbook_matches_the_engine(session, case, tmp_path, monkeypatch):
    from app.core.storage import LocalStorage

    g = _generate(session, LocalStorage(tmp_path), case, monkeypatch, recalc=True)
    assert g.outputs and g.notes[0].startswith("Excel reconciled:"), g.notes


def _add_peers(session, case):
    from app.models.enums import Availability, Confidence, ReportingBasis, ValidationStatus
    from app.models.extracted_field import ExtractedField

    def peer(name, pe, basis="Consolidated"):
        return {"name": name, "basis": basis, "revenue_inr_mn": "1000.00", "face_value": "2.00", "price": "100.00",
                "pe": pe, "eps_basic": "1.00", "eps_diluted": "1.00", "ronw_pct": None, "nav": "10.00",
                "price_as_on": "2026-10-07"}

    for key, value, unit in (("valuation.peers", [peer("Paras", "117.74"), peer("Data Patterns", "87.29", "Standalone"),
                                                  peer("Astra", "83.92"), peer("Zen", "73.44"), peer("BEL", "45.70"),
                                                  peer("Loss Co", None)], None),
                             ("valuation.peer_pe_average", D("81.62"), "x")):
        f = ExtractedField(case_id=case.id, field_name=key, unit=unit, reporting_basis=ReportingBasis.NOT_APPLICABLE,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=145, page_label="141")
        f.value = value
        session.add(f)
    session.flush()


def test_peers_sheet_makes_the_peer_median_a_live_formula_beside_the_printed_average(session, case, tmp_path,
                                                                                    monkeypatch):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage

    _add_peers(session, case)
    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    ws = wb["Peers"]
    rows = [r for r in ws.iter_rows(min_row=3, values_only=True) if r[0]]
    assert [r[0] for r in rows[:6]] == ["Paras", "Data Patterns", "Astra", "Zen", "BEL", "Loss Co"]
    assert rows[5][6] == "NM" and rows[1][1] == "Standalone"                   # NM is text: MEDIAN skips it
    calc = {r[0].value: r[4].value for r in wb["Calculations"].iter_rows(min_row=3)}
    assert calc["Peer median P/E"] == "=IFERROR(IFERROR(MEDIAN(Peers!$G$3:$G$8),\"NM\"),\"NM\")"
    labels = {r[0]: r for r in rows[6:]}
    assert labels["Average P/E of the rows"][6] == "=AVERAGE(G3:G8)"
    assert str(labels["Printed average P/E"][6]).startswith("=Inputs!")


@pytest.mark.skipif(__import__("app.pipeline.s8_generate.excel_recalc", fromlist=["x"]).soffice_path() is None,
                    reason="LibreOffice not installed")
def test_real_recalculation_reconciles_the_peer_cells(session, case, tmp_path, monkeypatch):
    from app.core.storage import LocalStorage

    _add_peers(session, case)
    g = _generate(session, LocalStorage(tmp_path), case, monkeypatch, recalc=True)
    assert g.outputs and g.notes[0].startswith("Excel reconciled:"), g.notes


def test_the_cases_stored_amount_tested_is_used_when_none_is_given(session, case, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage

    case.amount_tested = D("150000000")
    session.flush()
    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    rows = {r[1]: r[4] for r in wb["Inputs"].iter_rows(values_only=True) if r and len(r) > 4}
    assert D(str(rows["case.amount_tested"])) == D("150000000")


def test_strengths_passage_falls_back_to_a_capitals_strengths_heading_only_without_our_strengths(session, case,
                                                                                                  tmp_path):
    import pymupdf

    from app.core.storage import LocalStorage
    from app.models.enums import Confidentiality, DocumentType
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document
    from app.pipeline.s8_generate import narrative

    def rhp(*texts: str):
        pdf = pymupdf.open()
        for t in texts:
            pdf.new_page().insert_text((72, 72), t, fontname="helv")
        doc = ingest(session, store, pdf.tobytes(), DocumentMeta(f"rhp{len(texts)}.pdf", DocumentType.RHP,
                                                                 Confidentiality.PUBLIC),
                     uploaded_by="test", case_id=case.id).document
        for p in parse_document(session, store, doc):
            p.section = "Our business"
        session.flush()
        return [p.text for p in narrative.passages(session, store, [doc], "Strengths")]

    store = LocalStorage(tmp_path)
    # APPL Containers: "STRENGTHS" in capitals, ended by "BUSINESS STRATEGY"; running text never starts it
    got = rhp("Our strengths include our people.\nOUR LOCATIONS\nBhavnagar, Gujarat.",
              "STRENGTHS\nExperienced promoters with domain knowledge.\nBUSINESS STRATEGY\nExpand capacity.")
    assert got == ["Experienced promoters with domain knowledge."]
    # "OUR STRENGTHS" anywhere wins over an earlier capitals "STRENGTHS" (the Tonbo reading is unchanged)
    got = rhp("KEY STRENGTHS AT A GLANCE\nA summary.", "OUR STRENGTHS\nLeading maker of thermal cameras.\n"
              "OUR STRATEGIES\nGrow exports.")
    assert got == ["Leading maker of thermal cameras."]
    assert rhp("Our business has no such heading.") == []


def test_narrative_prints_guarded_sentences_with_citations_and_raises_one_exception_for_blocked(session, case,
                                                                                                tmp_path):
    import pymupdf

    from app.core.storage import LocalStorage
    from app.llm.adapter import ProviderReply
    from app.llm.providers.mock import MockProvider, record_fixture
    from app.models.enums import Confidentiality, DocumentType, ExceptionType
    from app.models.exception import ExceptionRecord
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document
    from app.pipeline.s8_generate import narrative
    from app.pipeline.s8_generate.freeze import freeze, load_frozen

    store = LocalStorage(tmp_path)
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Internal Risk Factors\n1. Our business depends on government budget "
                                         "cycles and tender timing.", fontname="helv")
    pdf.new_page().insert_text((72, 72), "OUR STRENGTHS\nWe are a leading maker of thermal cameras.\n"
                                         "OUR STRATEGIES\nGrow exports.", fontname="helv")
    doc = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="test", case_id=case.id).document
    pages = parse_document(session, store, doc)
    pages[0].section, pages[1].section = "Risk factors", "Our business"
    session.flush()
    frozen = load_frozen(session, freeze(session, case.id))

    class Scripted:
        name = "scripted"

        def __init__(self):
            self.answers = [
                {"sentences": [{"text": "The RHP describes the company as a leading maker of thermal cameras.",
                                "pages": [1]},
                               {"text": "It is the largest supplier with 34.2% share.", "pages": [1]}]},
                {"sentences": [{"text": "Revenue depends on government budget cycles and tender timing.",
                                "pages": [0]}]}]

        def model_for(self, req):
            return "scripted"

        def complete_json(self, req, system):
            assert req.confidentiality == "Public" and "OUR STRATEGIES" not in "".join(req.data_blocks)
            return ProviderReply(self.answers.pop(0), "scripted")

    out = narrative.write_sections(session, store, frozen, [doc], "Example Ltd", provider=Scripted())
    strengths, risks = out["Strengths"], out["Key risks"]
    assert [s.text for s in strengths.printed] == ["The RHP describes the company as a leading maker of thermal "
                                                   "cameras."]
    assert any("unverified number 34.2" in r for r in strengths.blocked[0].reasons)
    assert risks.printed[0].pages == [0] and not risks.blocked
    (exc,) = [e for e in session.query(ExceptionRecord) if e.type == ExceptionType.NARRATIVE_GUARD]
    assert exc.blocking and "34.2%" in exc.description

    # the same answers recorded as fixtures replay through the mock, without raising the exception again
    root = tmp_path / "fixtures"
    for section, answer in (("Strengths", Scripted().answers[0]), ("Key risks", Scripted().answers[1])):
        req = narrative.build_request(section, "Example Ltd", narrative.placeholders(frozen, [doc]),
                                      narrative.passages(session, store, [doc], section),
                                      narrative.known_dates(frozen))
        from app.llm.adapter import LLMResult
        record_fixture(req, LLMResult(answer, "groq", "gpt", req.prompt_id, req.prompt_version, "k"), root)
    again = narrative.write_sections(session, store, frozen, [doc], "Example Ltd",           # cache key has the
                                     provider=MockProvider(root))                           # provider: a miss
    assert again["Strengths"].log["provider"] == "mock" and not again["Strengths"].log["cached"]
    assert [s.text for s in again["Strengths"].printed] == [s.text for s in strengths.printed]
    assert len([e for e in session.query(ExceptionRecord) if e.type == ExceptionType.NARRATIVE_GUARD]) == 1

    # resolved by a reviewer: the same blocked text is not raised again (else the case could never be approved)
    from app.api.writes import new_version
    from app.models.enums import ExceptionStatus

    session.add(new_version(exc, "user:r", status=ExceptionStatus.RESOLVED, rationale="sentence left out"))
    session.flush()
    narrative.write_sections(session, store, frozen, [doc], "Example Ltd", provider=MockProvider(root))
    assert {e.record_id for e in session.query(ExceptionRecord)
            if e.type == ExceptionType.NARRATIVE_GUARD} == {exc.record_id}


def test_the_inputs_sheet_says_when_a_value_was_added_up(session, case, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage
    from app.models.document import Document
    from app.models.enums import (Availability, Confidentiality, DocumentType, ExtractionMethod, ReportingBasis,
                                  ValidationStatus)
    from app.models.extracted_field import ExtractedField
    from app.models.field_candidate import FieldCandidate

    rhp = Document(file_name="rhp.pdf", doc_type=DocumentType.RHP, checksum="c" * 64, storage_path="x",
                   confidentiality=Confidentiality.PUBLIC, uploaded_by="test")
    session.add(rhp)
    session.flush()
    note = "added up: no total is printed; the profit before tax less the profit after tax gives the same"
    read = FieldCandidate(case_id=case.id, field_name="financial.total_tax_expense", reporting_basis=ReportingBasis.STANDALONE,
                          raw_text="76.17 + 38.43", note=note, method=ExtractionMethod.PARSER, dedupe_key="sum",
                          source_document_id=rhp.id, created_by="test")
    read.value = D("1146000000")
    session.add(read)
    session.flush()
    session.add(ExtractedField(case_id=case.id, field_name=read.field_name, value=read.value, chosen_candidate_id=read.id,
                               reporting_basis=read.reporting_basis, availability=Availability.AVAILABLE,
                               validation_status=ValidationStatus.EXTRACTED, created_by="test"))
    session.flush()
    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    rows = list(load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))["Inputs"].iter_rows(min_row=2, values_only=True))
    at = rows[0].index("Note on the reading")
    assert [r[at] for r in rows[1:] if r[at]] == [note]


def test_pdf_text_with_control_characters_or_a_leading_equals_sign_never_fails_the_workbook(session, case,
                                                                                            tmp_path, monkeypatch):
    """A control character in an exception's text or a field's value made openpyxl fail the whole run; text that
    starts with "=" would be read as a formula; a cell holds 32,767 characters."""
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage
    from app.models.enums import Availability, ExceptionType, ReportingBasis, Severity, ValidationStatus
    from app.models.exception import ExceptionRecord
    from app.models.extracted_field import ExtractedField

    session.add(ExceptionRecord(case_id=case.id, type=ExceptionType.LOW_CONFIDENCE, severity=Severity.LOW,
                                linked_records=[], description="Read as\x07 'Tonbo\x0bImaging'",
                                rationale="x" * 40_000, created_by="test"))
    session.add(ExtractedField(case_id=case.id, field_name="issuer.cin", value="=HYPERLINK(\"x\")\x01",
                               reporting_basis=ReportingBasis.NOT_APPLICABLE, availability=Availability.AVAILABLE,
                               validation_status=ValidationStatus.EXTRACTED, created_by="test"))
    session.flush()
    store = LocalStorage(tmp_path)
    g = _generate(session, store, case, monkeypatch)
    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    texts = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    desc = next(c for c in texts if c.value.startswith("Read as"))
    assert desc.value == "Read as 'TonboImaging'"
    cut = next(c for c in texts if c.value.startswith("xxx"))
    assert len(cut.value) <= 32_767 and cut.value.endswith("(cut: longer than an Excel cell holds)")
    cin = next(c for c in wb["Inputs"]["E"] if c.value == '=HYPERLINK("x")')
    assert cin.data_type == "s"                                         # stays text, never a live formula
    assert g.outputs.get("docx")                                        # the IC Note is written too


def _cells(xlsx: bytes) -> dict:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(xlsx))
    return {(ws.title, c.coordinate): c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row
            if c.value is not None}


def test_same_case_version_gives_the_same_workbook_whatever_order_the_records_load_in(session, case, tmp_path,
                                                                                       monkeypatch):
    """A metric on another metric (D/E on derived borrowings) gets its live formula only if every row is placed
    before any formula is written; rows follow the catalogue, never the order the database returns."""
    from dataclasses import replace

    from app.core.storage import LocalStorage
    from app.models.enums import (Availability, Confidence, PeriodType, ReportingBasis, ValidationStatus)
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s8_generate import excel_working

    for key, value in (("financial.current_borrowings", "40000000"), ("financial.non_current_borrowings",
                                                                       "60000000"),
                       ("financial.net_worth", "2000000000")):
        f = ExtractedField(case_id=case.id, field_name=key, unit="INR", reporting_basis=ReportingBasis.CONSOLIDATED,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=5, page_label="1",
                           period_type=PeriodType.FULL_YEAR, period_start=date(2025, 4, 1),
                           period_end=date(2026, 3, 31), period_months=12, period_label="FY26")
        f.value = D(value)
        session.add(f)
    session.flush()

    built, original = [], excel_working.build_workbook
    monkeypatch.setattr(excel_working, "build_workbook",
                        lambda frozen, **kw: built.append((frozen, kw)) or original(frozen, **kw))
    store = LocalStorage(tmp_path)
    first = _generate(session, store, case, monkeypatch)
    again = _generate(session, store, case, monkeypatch)
    assert again.version_number == first.version_number
    a, b = (_cells(original(f, **{**kw, "expected": {}, "metric_cells": {}})) for f, kw in built)
    frozen, kw = built[0]
    reversed_ = _cells(original(replace(frozen, metrics=list(reversed(frozen.metrics))),
                                **{**kw, "expected": {}, "metric_cells": {}}))
    assert len(a) == len(b) == len(reversed_) and a == b == reversed_

    de = [v for (sheet, ref), v in a.items() if sheet == "Calculations" and ref.startswith("A") and
          v == "Debt to equity"]
    assert de
    row = next(int(ref[1:]) for (sheet, ref), v in a.items() if sheet == "Calculations" and v == "Debt to equity")
    assert str(a[("Calculations", f"E{row}")]).startswith("=") and "Calculations!" in a[("Calculations", f"E{row}")]


def test_a_locked_narrative_whose_values_change_raises_one_stale_narrative_exception(session, case, tmp_path,
                                                                                    monkeypatch):
    """A reviewer-edited section is kept as written: when a value it references changes, a Stale narrative exception
    links the changed record; nothing is refreshed silently. Re-confirming the text on the current values clears it."""
    import pymupdf

    from app.core.storage import LocalStorage
    from app.llm.adapter import ProviderReply
    from app.models.enums import Confidentiality, DocumentType, ExceptionStatus, ExceptionType, ReportingBasis
    from app.models.exception import ExceptionRecord
    from app.models.extracted_field import ExtractedField
    from app.models.ic_note_section import IcNoteSection
    from app.pipeline import orchestrator
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document

    store = LocalStorage(tmp_path)
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Internal Risk Factors\n1. Our business depends on government budget "
                                         "cycles and tender timing.", fontname="helv")
    pdf.new_page().insert_text((72, 72), "OUR STRENGTHS\nWe sell thermal cameras to defence customers.\n"
                                         "OUR STRATEGIES\nGrow exports.", fontname="helv")
    doc = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="test", case_id=case.id).document
    pages = parse_document(session, store, doc)
    pages[0].section, pages[1].section = "Risk factors", "Our business"
    def bump(rec, value):                                                # a new version from the Public RHP
        new = ExtractedField(case_id=case.id, record_id=rec.record_id, version=rec.version + 1,
                             field_name=rec.field_name, unit="INR", reporting_basis=ReportingBasis.CONSOLIDATED,
                             availability=rec.availability, validation_status=rec.validation_status,
                             confidence=rec.confidence, page_index=5, page_label="1", source_document_id=doc.id,
                             period_type=rec.period_type, period_start=rec.period_start, period_end=rec.period_end,
                             period_months=12, period_label="FY26", created_by="user:analyst")
        new.value = value
        session.add(new)
        session.flush()
        return new

    revenue = bump(next(f for f in session.query(ExtractedField) if f.field_name ==
                        "financial.revenue_from_operations" and f.period_label == "FY26"), D("3626480000"))

    class Scripted:
        name = "scripted"

        def model_for(self, req):
            return "scripted"

        def complete_json(self, req, system):
            pid = re.search(r"(P\d+) \| Revenue from operations \(Consolidated, FY26\)", req.data_blocks[0]).group(1)
            return ProviderReply({"sentences": [{"text": f"Revenue from operations was {{{{{pid}}}}} in FY26.",
                                                 "pages": [1]}]}, "scripted")

    monkeypatch.setattr("app.llm.router.get_provider", lambda name=None: Scripted())
    monkeypatch.setattr("app.pipeline.s8_generate.ic_note.to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr("app.pipeline.s8_generate.excel_recalc.recalculate", lambda xlsx, timeout=180: None)
    orchestrator.run_generate(session, store, case.id, generated_at=datetime(2026, 12, 12, tzinfo=UTC),
                              llm_provider="scripted")
    session.flush()
    strengths = next(s for s in session.query(IcNoteSection) if s.section_name == "Competitive strengths")
    used = [r for r in strengths.verified_facts if r.get("placeholder")]
    assert [(r["record_id"], r["version"]) for r in used] == [(str(revenue.record_id), revenue.version)]
    assert "₹362.65 crore" in strengths.narrative

    # the reviewer edits the section (the API stores a new version, locked, with the facts it was written on)
    session.add(IcNoteSection(case_id=case.id, case_version_id=strengths.case_version_id, record_id=strengths.record_id,
                              version=strengths.version + 1, section_name="Competitive strengths", order=strengths.order,
                              verified_facts=strengths.verified_facts, calculated_facts=strengths.calculated_facts,
                              narrative="Revenue from operations was ₹362.65 crore in FY26, per the RHP.",
                              paragraph_tags=strengths.paragraph_tags, sources=strengths.sources, locked=True,
                              created_by="user:analyst"))
    session.flush()
    bump(revenue, D("3700000000"))                                       # ... and then the figure is corrected

    def stale():
        return [e for e in session.query(ExceptionRecord) if e.type == ExceptionType.STALE_NARRATIVE]

    for _ in range(2):                                                    # raised once, not again while open
        g = orchestrator.run_generate(session, store, case.id, generated_at=datetime(2026, 12, 12, tzinfo=UTC),
                                      llm_provider="scripted")
        session.flush()
    (exc,) = stale()
    assert exc.status == ExceptionStatus.OPEN and exc.blocking and exc.clear_before_final
    assert {"record_type": "field", "record_id": str(revenue.record_id), "version": revenue.version + 1} \
        in exc.linked_records
    assert "₹362.65 crore" in exc.description and "₹370.00 crore" in exc.description
    assert any("Strengths: edited by a reviewer" in n and "stale" in n for n in g.notes)
    latest = max((s for s in session.query(IcNoteSection) if s.section_name == "Competitive strengths"),
                 key=lambda s: (s.created_at, s.version))
    assert latest.locked and latest.narrative.startswith("Revenue from operations was ₹362.65 crore")  # as written

    # the reviewer re-confirms the text on the current values: the exception is resolved, with a rationale
    session.add(IcNoteSection(case_id=case.id, case_version_id=latest.case_version_id, record_id=latest.record_id,
                              version=latest.version + 1, section_name="Competitive strengths", order=latest.order,
                              verified_facts=[{**r, "version": revenue.version + 1} if r.get("placeholder") else r
                                              for r in latest.verified_facts],
                              calculated_facts=latest.calculated_facts,
                              narrative="Revenue from operations was ₹370.00 crore in FY26, per the RHP.",
                              paragraph_tags=latest.paragraph_tags, sources=latest.sources, locked=True,
                              created_by="user:analyst"))
    session.flush()
    orchestrator.run_generate(session, store, case.id, generated_at=datetime(2026, 12, 12, tzinfo=UTC),
                              llm_provider="scripted")
    session.flush()
    closed = max((e for e in session.query(ExceptionRecord) if e.record_id == exc.record_id), key=lambda e: e.version)
    assert closed.status == ExceptionStatus.RESOLVED and "current values" in closed.rationale


def test_a_field_the_documents_do_not_print_points_to_its_derivation_not_to_not_available():
    from types import SimpleNamespace

    from docx import Document as Docx

    from app.models.enums import Availability, ValidationStatus
    from app.pipeline.s8_generate.ic_note import _field_line

    doc = Docx()
    base = dict(value=None, validation_status=ValidationStatus.EXTRACTED,
                availability=Availability.NOT_AVAILABLE_NON_CRITICAL)
    _field_line(doc, SimpleNamespace(field_name="shareholding.promoter_post_shares", **base,
                                     note="not printed; derived by promoter_post_shares_derived from a, b"), {})
    _field_line(doc, SimpleNamespace(field_name="issue.lot_size", **base, note="not found in the documents"), {})
    derived, missing = (p.text for p in doc.paragraphs)
    assert "Not printed; derived in System calculations (Promoter post shares derived)" in derived
    assert "[Calculated]" in derived and "Not available" not in derived
    assert missing.endswith("Not available  [Not available]")


def test_a_limit_table_shows_limit_current_with_its_caveat_and_available_and_says_why_a_limit_is_missing():
    from types import SimpleNamespace

    from docx import Document as Docx

    from app.models.enums import Availability, PriceBasis
    from app.pipeline.s8_generate.ic_note import _limit_table

    cr = Decimal("10000000")

    def m(name, value, note=None):
        return SimpleNamespace(metric=name, result=value, unit="INR", is_nm=False, price_basis=PriceBasis.NONE,
                               exception_status=SimpleNamespace(value="Unsupported"), note=note)

    cur = SimpleNamespace(field_name="bank.cme_portfolio_tentative", value=1500 * cr, unit="INR",
                          availability=Availability.AVAILABLE, source_document_id=None, page_label=None,
                          page_index=None)
    rows = [{"label": "Direct capital market exposure", "param": "direct_cme_pct", "limit": "bank_limit_direct_cme",
             "current": "bank.cme_portfolio_tentative", "available": "bank_available_direct_cme",
             "caveat": "portfolio tentative exposure, includes pending IPO amounts"},
            {"label": "Group borrower", "param": "group_borrower_pct", "limit": "bank_limit_group_borrower"}]
    metrics = [m("bank_limit_direct_cme", 2000 * cr), m("bank_available_direct_cme", 500 * cr),
               m("bank_limit_group_borrower", None, "no group_borrower_pct in the policy rules")]
    doc = Docx()
    used_m, used_f = _limit_table(doc, rows, metrics, [cur], {}, {"direct_cme_pct": "Policy p1"})
    (table,) = doc.tables
    first = [c.text for c in table.rows[1].cells]
    assert first[0] == "Direct capital market exposure" and first[1] == "Policy p1"
    assert "includes pending IPO amounts" in first[3] and first[2] != first[4]
    assert [c.text for c in table.rows[2].cells][2] == "Not available"
    assert any(p.text.startswith("Group borrower: Not available (no group_borrower_pct") and
               p.text.endswith("[Not available]") for p in doc.paragraphs)
    assert len(used_m) == 3 and used_f == [cur]
