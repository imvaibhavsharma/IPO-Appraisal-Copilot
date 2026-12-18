"""Exposure summary and commitment ledger (s4_extract/exposure.py): cited bank fields, point-in-time, Simulated data,
XLSX edge cases (design §16.3), and the simulated Defence demo (₹18 cr used, ₹10 cr pending)."""

import io
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.pipeline.s4_extract.exposure import bank_fields, read_exposure, store_candidates

D = Decimal
SIM = Path(__file__).resolve().parents[2] / "data" / "simulated"
IST = timezone(timedelta(hours=5, minutes=30))
AS_OF = datetime(2026, 10, 14, 9, 0, tzinfo=IST)
TONBO = "Tonbo Imaging India Limited"
# Bank-wide figures in the simulated summary: read for every issuer, so they never say anything about one issuer.
BANK_WIDE = {"bank.net_worth", "bank.paid_up_capital_reserves", "bank.capital_funds", "bank.cme_portfolio_tentative",
             "bank.cme_reported", "bank.cme_reported_pct_net_worth", "bank.cme_mainboard_ipo", "bank.cme_sme_ipo",
             "bank.portfolio_holdings"}


@pytest.fixture
def files():
    return (read_exposure((SIM / "exposure_summary.csv").read_bytes(), "exposure_summary.csv"),
            read_exposure((SIM / "pending_commitments.csv").read_bytes(), "pending_commitments.csv"))


def by_field(found):
    return {c.field_name: c for c in found.candidates}


def test_simulated_files_are_read_as_a_dated_summary_and_a_ledger(files):
    summary, ledger = files
    assert (summary.kind, summary.as_on, summary.simulated, summary.issues) == ("summary", date(2026, 9, 30), True, [])
    assert (ledger.kind, ledger.simulated, len(ledger.commitments)) == ("ledger", True, 3)
    assert all(isinstance(r.utilisation, Decimal | None) for r in summary.rows)


def test_defence_demo_fields_are_cited_to_their_cells_and_released_never_counts(files):
    found = bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group=None, as_of=AS_OF)
    f = by_field(found)
    holding = f["bank.existing_holding_shares"]
    assert holding.value == 0 and holding.cells[0].ref == "E7" and "Simulated data" in holding.section
    util = f["bank.industry_utilisation"]
    assert util.value == D("180000000") and util.cells[0].ref == "E8"                       # ₹18 cr used
    pending = f["bank.industry_pending_commitments"]
    assert pending.value == D("100000000") and pending.raw_text == "SIM-PC-001 100000000 (approved)"   # ₹10 cr
    assert D("500000000") - util.value - pending.value == D("220000000")                  # ₹22 cr headroom
    assert "bank.group_utilisation" not in f and any("group is not resolved" in i for i in found.issues)
    banking = by_field(bank_fields(*files, issuer=TONBO, industry="Banking and Financial Services", group=None,
                                   as_of=AS_OF))
    assert banking["bank.industry_pending_commitments"].value == 0                          # SIM-PC-003 released
    assert banking["bank.industry_pending_commitments"].raw_text == "none counting"


def test_portfolio_holdings_are_listed_by_group_each_cited_and_add_up_to_the_group_totals(files):
    f = by_field(bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group=None, as_of=AS_OF))
    held = f["bank.portfolio_holdings"]
    assert {x["group"] for x in held.value} == {"Existing equity", "Main Board IPO"}
    assert all(set(x) == {"group", "name", "amount"} and D(x["amount"]) > 0 for x in held.value)
    assert len(held.cells) == len(held.value) and held.rule == "exposure.portfolio"
    ipo = sum(D(x["amount"]) for x in held.value if x["group"] == "Main Board IPO")
    assert ipo == f["bank.cme_mainboard_ipo"].value                       # the holdings add up to the group total
    total = sum(D(x["amount"]) for x in held.value)
    assert total == f["bank.cme_portfolio_tentative"].value - f["bank.cme_sme_ipo"].value


def test_group_commitments_and_later_commitments_are_point_in_time(files):
    early = AS_OF.replace(day=12, hour=12)                                                  # before SIM-PC-002
    f = by_field(bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group="Northbridge Group",
                             as_of=early))
    assert f["bank.group_utilisation"].value == D("220000000")
    assert f["bank.group_pending_commitments"].value == 0
    assert f["bank.industry_pending_commitments"].value == 0                                # SIM-PC-001 is later
    later = by_field(bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group="Northbridge Group",
                                 as_of=AS_OF))
    assert later["bank.group_pending_commitments"].value == D("80000000")


def test_missing_industry_or_rows_are_reported_never_zero(files):
    found = bank_fields(*files, issuer=TONBO, industry=None, group=None, as_of=AS_OF)
    assert set(by_field(found)) - BANK_WIDE == {"bank.existing_holding_shares", "bank.group_rows"}
    assert BANK_WIDE <= set(by_field(found))                     # read even with no industry or group
    assert any("industry is not resolved" in i and "R6" in i for i in found.issues)
    other = bank_fields(*files, issuer="Another Issuer Limited", industry="Space", group=None, as_of=AS_OF)
    assert by_field(other).keys() - BANK_WIDE == {"bank.industry_pending_commitments", "bank.group_rows"}
    assert any("no holding_shares row" in i for i in other.issues)
    assert any("no industry row named 'Space'" in i for i in other.issues)
    no_ledger = bank_fields(files[0], None, issuer=TONBO, industry="Defence and Aerospace", group=None, as_of=AS_OF)
    assert "bank.industry_pending_commitments" not in by_field(no_ledger)


def test_a_summary_dated_after_the_appraisal_as_of_is_excluded(files):
    found = bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group=None,
                        as_of=datetime(2026, 9, 1, tzinfo=UTC))
    assert found.candidates == [] and "point-in-time" in found.issues[0]


def test_unknown_columns_and_bad_rows_are_refused():
    assert read_exposure(b"a,b\n1,2\n", "x.csv").kind == "unknown"
    bad = read_exposure(b"as_on_date,category,name,limit_inr,utilisation_inr,clause,notes\n"
                        b"2026-09-30,industry,Steel,,12x,C,\n2026-09-30,industry,Cement,,5,C,\n", "x.csv")
    assert [r.name for r in bad.rows] == ["Cement"] and "row 2" in bad.issues[0]
    mixed = read_exposure(b"as_on_date,category,name,limit_inr,utilisation_inr,clause,notes\n"
                          b"2026-09-30,industry,Steel,,1,C,\n2026-08-31,industry,Cement,,5,C,\n", "x.csv")
    assert mixed.rows == [] and mixed.as_on is None and "more than one as-on date" in mixed.issues[0]


def test_xlsx_hidden_sheet_merged_cells_formula_without_cache_and_date_serials():
    from openpyxl import Workbook

    wb = Workbook()
    old = wb.active
    old.title, old.sheet_state = "Old", "hidden"
    old.append(["as_on_date", "category", "name", "limit_inr", "utilisation_inr", "clause", "notes"])
    ws = wb.create_sheet("CME")
    ws.append(["as_on_date", "category", "name", "limit_inr", "utilisation_inr", "clause", "notes"])
    serial = (date(2026, 9, 30) - date(1899, 12, 30)).days
    ws.append([serial, "industry", "Defence and Aerospace", None, 180000000, "SIM-3.6", None])
    ws.append([serial, None, "Pharmaceuticals", None, "=1+1", "SIM-3.6", None])
    ws.merge_cells("B2:B3")                                                    # category merged over two rows
    buf = io.BytesIO()
    wb.save(buf)
    exp = read_exposure(buf.getvalue(), "cme.xlsx")
    assert exp.as_on == date(2026, 9, 30) and [r.category for r in exp.rows] == ["industry", "industry"]
    assert exp.rows[0].utilisation == D("180000000") and exp.rows[0].utilisation_cell.ref == "E2"
    assert exp.rows[0].utilisation_cell.sheet == "CME" and exp.rows[0].utilisation_cell.sheet_index == 1
    assert exp.rows[1].utilisation is None                                     # formula with no cached value
    assert any("hidden" in i for i in exp.issues) and any("CME!E3" in i and "no cached value" in i
                                                        for i in exp.issues)


def test_store_cites_cells_once_and_refuses_simulated_data_not_marked_simulated(session, tmp_path, files):
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, ExtractionMethod, IpoType
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path)
    case = Case(issuer_name=TONBO, ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
    session.add(case)
    session.flush()

    def doc(name, simulated):
        meta = DocumentMeta(name, DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL, simulated=simulated)
        return ingest(session, store, (SIM / name).read_bytes(), meta, uploaded_by="test").document

    found = bank_fields(*files, issuer=TONBO, industry="Defence and Aerospace", group=None, as_of=AS_OF)
    summary, ledger = doc("exposure_summary.csv", True), doc("pending_commitments.csv", False)
    added = store_candidates(session, case.id, summary, found, ledger_document=ledger)
    assert {c.field_name for c in added} - BANK_WIDE == {"bank.existing_holding_shares", "bank.industry_utilisation",
                                             "bank.group_rows"}
    util = next(c for c in added if c.field_name == "bank.industry_utilisation")
    assert (util.method, util.page_index, util.page_label, util.value) == (ExtractionMethod.PARSER, 0, "E8",
                                                                          D("180000000"))
    assert util.section.startswith("Exposure summary as on 30-Sep-2026 (Simulated data)")
    assert util.source_document_id == summary.id and util.bbox is None
    assert store_candidates(session, case.id, summary, found, ledger_document=ledger) == []   # stored once
    assert util.table_header_path == ["exposure.industry", "exposure_summary.csv!E8", "industry: Defence and Aerospace"]


def test_a_new_industry_pick_reads_its_own_row_and_leaves_the_old_one_out(session, tmp_path, files):
    """R6 both ways on the simulated data: Defence ₹18 cr + ₹10 cr pending; Electronics ₹31 cr + ₹8 cr. The figures
    read for the first pick stay stored but never compete with the new pick's (no false Conflict)."""
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import (
        Availability,
        Confidence,
        Confidentiality,
        DocumentType,
        IpoType,
        ReportingBasis,
        ValidationStatus,
    )
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import latest_fields, resolve_case

    store = LocalStorage(tmp_path)
    case = Case(issuer_name=TONBO, ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
    session.add(case)
    session.flush()
    docs = [ingest(session, store, (SIM / n).read_bytes(), DocumentMeta(n, DocumentType.EXPOSURE_SUMMARY,
                                                                         Confidentiality.CONFIDENTIAL, simulated=True),
                   uploaded_by="test").document for n in ("exposure_summary.csv", "pending_commitments.csv")]
    pick = None
    for industry in ("Defence and Aerospace", "Electronics and Electrical Equipment"):
        rec = ExtractedField(case_id=case.id, field_name="bank.industry_category",
                             reporting_basis=ReportingBasis.NOT_APPLICABLE, availability=Availability.AVAILABLE,
                             validation_status=ValidationStatus.REVIEWER_CONFIRMED, confidence=Confidence.HIGH,
                             created_by="user:test")
        if pick is not None:
            rec.record_id, rec.version = pick.record_id, pick.version + 1
        rec.value = industry
        session.add(rec)
        session.flush()
        pick = rec
        found = bank_fields(*files, issuer=TONBO, industry=None, group=None, as_of=AS_OF, industry_category=industry)
        store_candidates(session, case.id, docs[0], found, ledger_document=docs[1])
        resolve_case(session, case.id)
        got = {f.field_name: f for f in latest_fields(session, case.id)}
        util, pending = got["bank.industry_utilisation"], got["bank.industry_pending_commitments"]
        assert util.validation_status != ValidationStatus.CONFLICT and pending.validation_status != \
            ValidationStatus.CONFLICT
        if industry.startswith("Defence"):
            assert (util.value, pending.value) == (D("180000000"), D("100000000"))      # + ₹15 cr = ₹43 cr: Pass
        else:
            assert (util.value, pending.value) == (D("310000000"), D("80000000"))       # + ₹15 cr = ₹54 cr: Fail
            assert [x["kind"] for x in util.left_out] == ["other_scope"]


def test_ambiguous_industry_with_nil_exposure_in_every_candidate_is_resolved_with_a_note():
    """Decision 14 Dec 2026: candidate industries with no existing holding and no pending commitment give R6 the
    same inputs, so the ambiguity is resolved automatically, cited to every candidate row; otherwise Manual review."""
    from app.pipeline.s4_extract.industry_map import AMBIGUOUS, EQUIVALENT, IndustryMap, MapRow

    def summary(defence="0", electronics="0"):
        rows = ["as_on_date,category,name,limit_inr,utilisation_inr,clause,notes",
                f"2026-09-30,holding_shares,{TONBO},,0,X,Simulated data",
                f"2026-09-30,industry,Defence and Aerospace,,{defence},X,Simulated data",
                f"2026-09-30,industry,Electronics and Electrical Equipment,,{electronics},X,Simulated data"]
        return read_exposure("\n".join(rows).encode(), "exposure_summary.csv")

    def ledger(industry="Pharmaceuticals"):
        rows = ["commitment_ref,issuer,group,industry,amount_inr,status,as_of,notes",
                f"T-1,Other Limited,,{industry},1000,approved,2026-10-01T10:00:00+05:30,Simulated data"]
        return read_exposure("\n".join(rows).encode(), "pending_commitments.csv")

    table = IndustryMap("T-1", True, (MapRow("defence", "Defence and Aerospace", 1),
                                      MapRow("electronics", "Electronics and Electrical Equipment", 2)))
    kw = {"issuer": TONBO, "industry": "defence electronics", "group": None, "as_of": AS_OF, "industry_map": table}
    found = bank_fields(summary(), ledger(), **kw)
    f = by_field(found)
    assert found.industry_mapping.status == EQUIVALENT and "same outcome" in found.industry_mapping.reason
    util = f["bank.industry_utilisation"]
    assert util.value == 0 and len(util.cells) == 2 and "resolved automatically" in util.raw_text
    assert f["bank.industry_pending_commitments"].value == 0
    cat = f["bank.industry_category"]                  # the equivalent categories are shown, cited to both rows
    assert cat.value == "Defence and Aerospace or Electronics and Electrical Equipment"
    assert len(cat.cells) == 2 and "same outcome" in cat.raw_text
    assert not any("bank.industry_utilisation" in i for i in found.issues)

    again = bank_fields(summary(), ledger(), **kw, industry_category=cat.value)   # an earlier run's value: map again
    assert again.industry_mapping is not None and again.industry_mapping.status == EQUIVALENT
    assert by_field(again)["bank.industry_utilisation"].value == 0
    assert not any("not one of the bank's industry rows" in i for i in again.issues)
    picked = bank_fields(summary(), ledger(), **kw, industry_category="Space")       # a pick with no row: reported
    assert any("'Space' is not one of the bank's industry rows" in i for i in picked.issues)

    for files in ((summary(electronics="5"), ledger()), (summary(), ledger("Defence and Aerospace")),
                  (summary(), None)):
        other = bank_fields(*files, **kw)
        assert other.industry_mapping.status == AMBIGUOUS
        assert "bank.industry_utilisation" not in by_field(other)


BANK_ROWS = (b"as_on_date,category,name,limit_inr,utilisation_inr,clause,notes\n"
             b"2026-09-30,holding_shares,Tonbo Imaging India Limited,,0,C,\n"
             b"2026-09-30,bank_figure,Net worth,,90000000000,C,bank working (synthetic)\n"
             b"2026-09-30,bank_figure,Paid-up capital and reserves,,100000000000,C,\n"
             b"2026-09-30,bank_figure,Capital funds,,120000000000,C,\n"
             b"2026-09-30,cme,Portfolio tentative exposure,,15000000000,C,includes pending IPO amounts\n"
             b"2026-09-30,cme,Reported exposure,,6000000000,C,CME deck as on 30 Sep\n"
             b"2026-09-30,cme,Reported exposure % of net worth,,0.065,C,CME deck\n"
             b"2026-09-30,cme,Main-board IPO exposure,,12000000000,C,\n"
             b"2026-09-30,cme,SME IPO exposure,,0,C,\n"
             b"2026-09-30,cme,Something else,,1,C,\n")


def test_bank_figures_and_cme_rows_become_cited_bank_fields_and_unknown_names_are_reported():
    summary = read_exposure(BANK_ROWS, "exposure_summary.csv")
    found = bank_fields(summary, None, issuer=TONBO, industry=None, group=None, as_of=AS_OF)
    got = by_field(found)
    assert got["bank.net_worth"].value == D("90000000000") and got["bank.net_worth"].cells[0].ref == "E3"
    assert got["bank.cme_portfolio_tentative"].value == D("15000000000")
    assert got["bank.cme_reported_pct_net_worth"].value == D("0.065")
    assert got["bank.cme_reported_pct_net_worth"].base_unit == "ratio"
    assert {"bank.paid_up_capital_reserves", "bank.capital_funds", "bank.cme_reported", "bank.cme_mainboard_ipo",
            "bank.cme_sme_ipo"} <= set(got)
    assert any("cme row 'Something else'" in i and "not a known bank figure" in i for i in found.issues)


def test_the_number_of_group_rows_is_a_cited_bank_field_and_no_group_rows_makes_group_fields_not_applicable(files):
    """Decision 15 Dec 2026: when the bank's exposure summary records no group exposure at all, the group fields
    are Not applicable by rule (fields.yaml na_rule on bank.group_rows), never zero and never left Not available."""
    from app.pipeline.s5_validate.availability import evaluate_rule, load_catalogue, parse_rule

    assert by_field(bank_fields(*files, issuer=TONBO, industry=None, group=None, as_of=AS_OF))[
        "bank.group_rows"].value == 2                  # the simulated summary has two group rows
    none = by_field(bank_fields(read_exposure(BANK_ROWS, "exposure_summary.csv"), None, issuer=TONBO,
                                industry=None, group=None, as_of=AS_OF))["bank.group_rows"]
    assert none.value == 0 and "no group rows" in none.raw_text
    rules = {f.key: f.na_rule for f in load_catalogue()}
    for key in ("bank.group_utilisation", "bank.group_pending_commitments"):
        assert evaluate_rule(parse_rule(rules[key]), {"bank.group_rows": D(0)})[0] is True
        assert evaluate_rule(parse_rule(rules[key]), {"bank.group_rows": D(2)})[0] is False


def test_the_case_pins_the_exposure_summary_it_read_once_and_audited(session, tmp_path):
    """pinned.exposure_document_id on the case: the summary the bank fields were read from (audited when it changes)."""
    from sqlalchemy import select

    from app.core.storage import LocalStorage
    from app.models.audit_event import AuditEvent
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline import orchestrator
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path)
    case = Case(issuer_name=TONBO, ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
    session.add(case)
    session.flush()
    docs = [ingest(session, store, (SIM / name).read_bytes(),
                   DocumentMeta(name, DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL, simulated=True),
                   uploaded_by="test").document for name in ("exposure_summary.csv", "pending_commitments.csv")]
    for _ in range(2):
        orchestrator._read_bank_files(session, store, case.id, docs, [])
    assert case.exposure_document_id == docs[0].id
    events = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "case.exposure_pinned")))
    assert len(events) == 1 and events[0].after_value == {"exposure_document_id": str(docs[0].id),
                                                           "file_name": "exposure_summary.csv"}


def test_an_undated_summary_takes_the_date_printed_in_it_once_and_audited(session, tmp_path):
    """The limits check needs the exposure figure's date. A summary uploaded without one takes its single as_on_date
    (audited, once)."""
    from datetime import date

    from sqlalchemy import select

    from app.core.storage import LocalStorage
    from app.models.audit_event import AuditEvent
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline import orchestrator
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path)

    def run(document_date):
        case = Case(issuer_name=TONBO, ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
        session.add(case)
        session.flush()
        meta = DocumentMeta("exposure_summary.csv", DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL,
                            simulated=True, document_date=document_date)
        doc = ingest(session, store, (SIM / "exposure_summary.csv").read_bytes(), meta, uploaded_by="test").document
        issues: list[str] = []
        for _ in range(2):
            orchestrator._read_bank_files(session, store, case.id, [doc], issues)
        return doc, issues

    doc, issues = run(None)
    assert doc.document_date == date(2026, 9, 30)
    events = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "document.date_read")))
    assert len(events) == 1 and events[0].before_value == {"document_date": None}
    assert events[0].after_value == {"document_date": "2026-09-30", "from": "as_on_date column"}
    assert not any("declared date" in i for i in issues)


def test_a_declared_summary_date_is_kept_and_a_different_printed_date_is_reported(session, tmp_path):
    from datetime import date

    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline import orchestrator
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path)
    case = Case(issuer_name=TONBO, ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
    session.add(case)
    session.flush()
    meta = DocumentMeta("exposure_summary.csv", DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL,
                        simulated=True, document_date=date(2026, 10, 1))
    doc = ingest(session, store, (SIM / "exposure_summary.csv").read_bytes(), meta, uploaded_by="test").document
    issues: list[str] = []
    orchestrator._read_bank_files(session, store, case.id, [doc], issues)
    assert doc.document_date == date(2026, 10, 1)
    assert any("declared date 2026-10-01" in i and "2026-09-30" in i for i in issues)
