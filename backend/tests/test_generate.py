"""Generate stage: calculate, policy, freeze, IPO Working and IC Note from one frozen version (s8_generate)."""

import io
import re
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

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
    assert set(g.tests) == {f"R{i}" for i in range(1, 8)}
    assert "Pass" not in g.conclusion or "Eligible" in g.conclusion                  # never a recommendation

    wb = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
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
    texts = [p.text for p in doc.paragraphs]
    rec = next(i for i, t in enumerate(texts) if t.endswith("Recommendation"))
    assert texts[rec + 1].startswith("Left empty by design")
    signoff = [t for t in doc.tables if t.rows[0].cells[0].text == "Reviewer"]
    assert signoff and all(r.cells[1].text == "" for r in signoff[0].rows)          # the box is empty
    assert any("[Calculated]" in t for t in texts) and any("[AI narrative]" in t for t in texts)


def test_rerun_is_the_same_version_and_resolving_lifts_draft(session, case, tmp_path, monkeypatch):
    from app.core.storage import LocalStorage
    from app.models.enums import ExceptionStatus
    from app.models.exception import ExceptionRecord
    from app.models.ic_note_section import IcNoteSection

    store = LocalStorage(tmp_path)
    first = _generate(session, store, case, monkeypatch)
    again = _generate(session, store, case, monkeypatch)
    assert (again.version_number, again.metrics_written, again.manifest_hash) == (1, 0, first.manifest_hash)
    assert session.query(IcNoteSection).count() == 10                               # once per section and version

    open_ex = session.query(ExceptionRecord).one()
    session.add(ExceptionRecord(case_id=case.id, record_id=open_ex.record_id, version=2, type=open_ex.type,
                                severity=open_ex.severity, blocking=True, linked_records=[],
                                description=open_ex.description, status=ExceptionStatus.RESOLVED,
                                rationale="entered by reviewer", resolved_by="user:reviewer", created_by="test"))
    session.flush()
    after = _generate(session, store, case, monkeypatch)
    assert after.version_number == 2 and not after.draft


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
    assert exc.blocking and exc.clear_before_final and "Calculations!E" in exc.description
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
