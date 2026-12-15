"""Version diff (pipeline/s1_ingest/version_diff.py): the DRHP's superseded readings and a replaced document's,
compared with each field's resolved value by the resolver's own agreement rule, each side cited; reads only."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pymupdf

from app.models.enums import ExtractionMethod, ReportingBasis
from app.pipeline.s5_validate.normalise import fiscal_year
from tests.api_support import users  # noqa: F401  (fixture)

D = Decimal
NA, C = ReportingBasis.NOT_APPLICABLE, ReportingBasis.CONSOLIDATED


def _case(session, tmp_path, types):
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.document import CaseDocument
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path / "storage")
    case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="user:analyst",
                appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(case)
    session.flush()
    docs = {}
    for name, t in types:
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), f"{name} document", fontname="helv")
        doc = ingest(session, store, pdf.tobytes(), DocumentMeta(f"{name}.pdf", DocumentType(t),
                                                                 Confidentiality.PUBLIC),
                     uploaded_by="analyst").document
        session.add(CaseDocument(case_id=case.id, document_id=doc.id, linked_by="analyst"))
        docs[name] = doc
    session.flush()
    return case, docs


def _fc(session, case, doc, field, value, raw, *, page=0, label=None, basis=NA, period=None):
    from app.models.field_candidate import FieldCandidate

    fc = FieldCandidate(case_id=case.id, field_name=field, reporting_basis=basis, raw_text=raw,
                        method=ExtractionMethod.TEXT, dedupe_key=uuid.uuid4().hex, source_document_id=doc.id,
                        page_index=page, page_label=label, section="Cover page", bbox=[1.0, 2.0, 3.0, 4.0])
    if period is not None:
        fc.period_type, fc.period_start, fc.period_end = period.type, period.start, period.end
        fc.period_months, fc.period_label = period.months, period.label
    fc.value = value
    session.add(fc)
    session.flush()
    return fc


def _rows(session):
    from app.models.audit_event import AuditEvent
    from app.models.exception import ExceptionRecord
    from app.models.extracted_field import ExtractedField

    return tuple(session.query(m).count() for m in (ExtractedField, ExceptionRecord, AuditEvent))


def test_tonbo_drhp_offer_shares_are_listed_as_changed_with_both_citations_and_nothing_is_written(session, tmp_path):
    from app.pipeline.s1_ingest.version_diff import CHANGED, IN_CONFLICT, ONLY_EARLIER, case_diff
    from app.pipeline.s5_validate.resolver import resolve_case

    case, docs = _case(session, tmp_path, [("rhp", "rhp"), ("drhp", "drhp"), ("ad", "price_band_ad_en")])
    rhp, drhp, ad = docs["rhp"], docs["drhp"], docs["ad"]
    _fc(session, case, drhp, "issue.ofs_shares", D("18085246"), "18,085,246", page=0)
    rhp_ofs = _fc(session, case, rhp, "issue.ofs_shares", D("12174046"), "12,174,046", page=1)
    _fc(session, case, drhp, "shareholding.pre_issue_shares", D("57282100"), "57,282,100", page=110)
    _fc(session, case, rhp, "shareholding.pre_issue_shares", D("57282100"), "5,72,82,100", page=112)
    fy23 = fiscal_year(2023)
    _fc(session, case, drhp, "financial.revenue_from_operations", D("3100000000"), "3,100.00", basis=C, period=fy23,
        page=300, label="296")
    _fc(session, case, drhp, "issue.listing_exchanges", ["BSE", "NSE"], None)
    rhp_listing = _fc(session, case, rhp, "issue.listing_exchanges", ["BSE", "NSE"], None, page=2)
    _fc(session, case, ad, "issue.listing_exchanges", ["NSE"], None)
    resolve_case(session, case.id)
    before = _rows(session)

    diff = case_diff(session, case.id)
    assert _rows(session) == before                                   # reads only: no record, exception or event
    assert diff.counts() == {CHANGED: 1, IN_CONFLICT: 1, ONLY_EARLIER: 1, "unchanged": 1}
    assert diff.documents == [("drhp.pdf", "superseded_by_rhp")]
    changed, conflict, only = diff.changes                            # changed first, then conflict, then earlier
    assert (changed.field_name, changed.status, changed.kind) == ("issue.ofs_shares", CHANGED, "superseded_by_rhp")
    assert (changed.earlier.raw_text, changed.later.raw_text) == ("18,085,246", "12,174,046")
    assert changed.earlier.file_name == "drhp.pdf" and changed.later.candidate_id == str(rhp_ofs.id)
    assert "drhp.pdf" in changed.earlier.cite and "rhp.pdf" in changed.later.cite
    assert changed.difference == D("-5911200")
    assert changed.relative_change == D("-5911200") / D("18085246")
    assert conflict.field_name == "issue.listing_exchanges" and conflict.later.candidate_id == str(rhp_listing.id)
    assert (only.field_name, only.reporting_basis, only.period_label) == ("financial.revenue_from_operations",
                                                                          "Consolidated", "FY23")
    assert only.later is None and only.difference is None and only.earlier.page_label == "296"


def test_a_figure_within_the_printed_precision_is_unchanged_and_a_case_without_a_drhp_has_no_diff(session, tmp_path):
    from app.pipeline.s1_ingest.version_diff import case_diff
    from app.pipeline.s5_validate.resolver import resolve_case

    case, docs = _case(session, tmp_path, [("rhp", "rhp"), ("drhp", "drhp")])
    fy25 = fiscal_year(2025)
    _fc(session, case, docs["drhp"], "financial.revenue_from_operations", D("4690800000"), "4,690.80", basis=C,
        period=fy25)
    _fc(session, case, docs["rhp"], "financial.revenue_from_operations", D("4690803000"), "4,690.803", basis=C,
        period=fy25)
    resolve_case(session, case.id)
    diff = case_diff(session, case.id)
    assert diff.changes == [] and diff.unchanged == 1

    alone, _ = _case(session, tmp_path, [("rhp2", "rhp")])
    assert case_diff(session, alone.id).counts()["unchanged"] == 0 and case_diff(session, alone.id).changes == []


def test_a_declared_replacement_lists_the_revised_price_band_as_replaced(session, tmp_path):
    from app.pipeline.s1_ingest.version_diff import CHANGED, case_diff
    from app.pipeline.s5_validate.resolver import resolve_case

    case, docs = _case(session, tmp_path, [("ad_old", "price_band_ad_en"), ("ad_new", "price_band_ad_en")])
    docs["ad_new"].replaces_id = docs["ad_old"].id                      # declared by the analyst, never inferred
    _fc(session, case, docs["ad_old"], "issue.price_band_upper", D("700"), "700")
    _fc(session, case, docs["ad_new"], "issue.price_band_upper", D("710"), "710")
    resolve_case(session, case.id)
    (change,) = case_diff(session, case.id).changes
    assert (change.kind, change.status, change.earlier.value, change.later.value) == ("replaced", CHANGED, D("700"),
                                                                                       D("710"))


def test_an_earlier_period_printed_as_a_date_is_matched_on_its_end_date_and_the_wording_is_shown(session, tmp_path):
    """The Tonbo DRHP heads its FY25 profit and loss columns "As at March 31, 2025": the readings are compared with
    the RHP's FY25 on the same field, basis and period end, never listed as missing from the RHP."""
    from app.pipeline.s1_ingest.version_diff import CHANGED, case_diff
    from app.models.enums import PeriodType
    from app.pipeline.s5_validate.normalise import Period
    from app.pipeline.s5_validate.resolver import resolve_case

    case, docs = _case(session, tmp_path, [("rhp", "rhp"), ("drhp", "drhp")])
    fy25 = fiscal_year(2025)
    as_at = Period(PeriodType.AS_ON, None, fy25.end, None, "As at 31-Mar-2025")
    _fc(session, case, docs["drhp"], "financial.revenue_from_operations", D("4690800000"), "4,690.80", basis=C,
        period=as_at)
    _fc(session, case, docs["rhp"], "financial.revenue_from_operations", D("4690800000"), "4,690.80", basis=C,
        period=fy25)
    _fc(session, case, docs["drhp"], "financial.pat", D("727000000"), "727.00", basis=C, period=as_at)
    _fc(session, case, docs["rhp"], "financial.pat", D("727570000"), "727.57", basis=C, period=fy25)
    resolve_case(session, case.id)

    diff = case_diff(session, case.id)
    assert diff.unchanged == 1                                         # revenue: same figure, other wording
    (pat,) = diff.changes
    assert (pat.field_name, pat.status, pat.period_label) == ("financial.pat", CHANGED, "FY25")
    assert pat.note == "period printed as 'As at 31-Mar-2025' in the earlier version and 'FY25' in the later"
    assert pat.difference == D("570000") and pat.record_id is not None


def _stamp():
    from app.pipeline.s8_generate.stamping import Stamp

    return Stamp("case-1", "Tonbo Imaging India Limited", 1, "a" * 64, "t1", datetime(2026, 12, 15, tzinfo=UTC),
                 False, (), False)


def test_the_ipo_working_lists_each_change_with_both_citations_and_says_when_there_is_none(session, tmp_path):
    from openpyxl import Workbook

    from app.pipeline.s1_ingest.version_diff import VersionDiff, case_diff
    from app.pipeline.s5_validate.resolver import resolve_case
    from app.pipeline.s8_generate.excel_working import version_changes_sheet

    case, docs = _case(session, tmp_path, [("rhp", "rhp"), ("drhp", "drhp")])
    _fc(session, case, docs["drhp"], "issue.ofs_shares", D("18085246"), "18,085,246", page=0)
    _fc(session, case, docs["rhp"], "issue.ofs_shares", D("12174046"), "12,174,046", page=4, label="ii")
    _fc(session, case, docs["drhp"], "shareholding.pre_issue_shares", D("57282100"), "57,282,100")
    _fc(session, case, docs["rhp"], "shareholding.pre_issue_shares", D("57282100"), "57,282,100")
    resolve_case(session, case.id)

    wb = Workbook()
    ws = version_changes_sheet(wb, case_diff(session, case.id), _stamp())
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True)]
    header, change = rows[0], rows[1]
    row = dict(zip(header, change, strict=False))
    assert row["Status"] == "changed" and row["Field"] == "Offer for sale shares" and row["Key"] == "issue.ofs_shares"
    assert (row["Earlier (as printed)"], row["Later (as printed)"]) == ("18,085,246", "12,174,046")
    assert row["Earlier document"] == "drhp.pdf" and row["Later document"] == "rhp.pdf"
    assert (row["Later PDF page index"], row["Later printed page"]) == (4, "ii")
    assert row["Difference"] == D("-5911200") and row["Change"] == D("-5911200") / D("18085246")
    assert any("1 reading(s) unchanged" in str(r[0]) for r in rows[2:] if r[0])
    assert ws.protection.sheet

    empty = version_changes_sheet(Workbook(), VersionDiff(), _stamp())
    assert empty.cell(3, 1).value == "No earlier version of a document in this case: nothing superseded"


def test_the_api_lists_changes_with_citations_and_masks_a_side_above_the_users_clearance(engine, tmp_path,
                                                                                         users):  # noqa: F811
    from sqlalchemy.orm import Session

    from app.api import fields
    from app.core.storage import LocalStorage
    from app.models.document import CaseDocument
    from app.models.enums import Confidentiality, DocumentType
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import resolve_case
    from tests.api_support import API_PREFIX, as_user, make_client, pdf_bytes, seed_case

    storage = LocalStorage(tmp_path / "storage")
    seeded = seed_case(engine, storage, users.analyst)
    with Session(engine, expire_on_commit=False) as s:
        drhp = ingest(s, storage, pdf_bytes("drhp"), DocumentMeta("drhp.pdf", DocumentType.DRHP,
                                                                  Confidentiality.INTERNAL),
                      uploaded_by="user:analyst").document
        s.add(CaseDocument(case_id=seeded.case.id, document_id=drhp.id, linked_by="analyst"))
        case = s.get(type(seeded.case), seeded.case.id)
        _fc(s, case, drhp, "issue.ofs_shares", D("18085246"), "18,085,246")
        _fc(s, case, seeded.docs["rhp"], "issue.ofs_shares", D("12174046"), "12,174,046", page=1, label="2")
        resolve_case(s, case.id)
        s.commit()

    client = make_client(engine, storage, fields.router)
    url = f"{API_PREFIX}/cases/{seeded.case.id}/version-diff"
    body = client.get(url, headers=as_user(users.analyst)).json()
    assert body["counts"] == {"changed": 1, "later_in_conflict": 0, "only_in_earlier": 0, "unchanged": 0}
    assert body["documents"] == [{"file_name": "drhp.pdf", "kind": "superseded_by_rhp",
                                  "reason": "DRHP superseded by the RHP"}]
    (item,) = body["items"]
    assert (item["field_name"], item["label"], item["status"]) == ("issue.ofs_shares", "Offer for sale shares",
                                                                   "changed")
    assert item["earlier"]["raw_text"] == "18,085,246" and item["earlier"]["source"]["file_name"] == "drhp.pdf"
    assert item["later"]["value"] == "12174046" and item["later"]["source"]["page_label"] == "2"
    assert item["difference"] == "-5911200" and item["record_id"]

    masked = client.get(url, headers=as_user(users.public_analyst)).json()["items"][0]   # Public clearance
    assert masked["earlier"]["value"] is None and masked["earlier"]["raw_text"] is None
    assert masked["earlier"]["display_value"] == "Restricted (Confidential)"
    assert masked["later"]["raw_text"] == "12,174,046"                                    # the RHP is Public
    assert masked["difference"] is None and masked["relative_change"] is None
