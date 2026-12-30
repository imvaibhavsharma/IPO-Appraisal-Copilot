"""Resolver (s5_validate/resolver.py): source hierarchy and conflict cases from design §9.1. Never silently picks;
dependents of a conflict are Unsupported (Conflict in input)."""

import uuid
from dataclasses import replace
from datetime import date, datetime, UTC
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
import yaml

from app.models.enums import Confidence, ExtractionMethod, ReportingBasis, ValidationBasis, ValidationStatus
from app.pipeline.s5_validate.normalise import fiscal_year
from app.pipeline.s5_validate.resolver import (
    Cand,
    HierarchyError,
    agree,
    load_hierarchy,
    resolve,
    resolve_group,
)

D = Decimal
C, NA = ReportingBasis.CONSOLIDATED, ReportingBasis.NOT_APPLICABLE
TEXT, PARSER, VISION = ExtractionMethod.TEXT, ExtractionMethod.PARSER, ExtractionMethod.VISION
H = load_hierarchy()
FY25 = fiscal_year(2025)
_n = count()
DOCS = {t: uuid.uuid4() for t in ("rhp", "drhp", "price_band_ad_en", "price_band_ad_hi", "approved_snapshot",
                                  "previous_note", "official_filing", "rhp_addendum", "anchor_filing")}


def cand(field, value, doc="rhp", raw=None, method=TEXT, page=0, basis=NA, period=None, doc_date=None, doc_id=None):
    return Cand(next(_n), field, basis, period, value, raw, method, doc, doc_id or DOCS[doc], f"{doc}.pdf",
                doc_date, page, None, "Cover page")


def test_hierarchy_ranks_per_field_with_overrides_prefixes_and_families():
    assert H.rank("issuer.cin", "rhp") == 1 and H.rank("issuer.cin", "approved_snapshot") == 5
    assert H.rank("issuer.cin", "drhp") == 1 and H.rank("issuer.cin", "rhp_addendum") == 1        # RHP family
    assert H.rank("issue.face_value", "price_band_ad_en") == 2                                     # an issuer filing
    assert H.rank("issue.price_band_lower", "rhp_addendum") == 1                                   # explicit key
    assert H.rank("issue.price_band_upper", "price_band_ad_en") == 2
    assert H.rank("issue.lot_size", "price_band_ad_hi") == 3
    assert H.rank("anchor.total_amount", "anchor_filing") == 1 and H.rank("anchor.total_amount", "rhp") == 3
    assert H.rank("issuer.cin", "exposure_summary") == 4                                           # with the policy
    assert H.rank("issue.price_band_lower", "rhp") == 5                                            # not in its list
    assert H.order("issue.price_band") == H.default_order                                          # no prefix match
    with pytest.raises(HierarchyError):
        H.rank("issuer.cin", "price_band_ad_jansatta")


def test_hierarchy_refuses_unknown_or_uncovered_document_types(tmp_path):
    text = (Path(__file__).resolve().parents[1] / "app/catalogue/source_hierarchy.yaml").read_text(encoding="utf-8")
    bad = tmp_path / "unknown.yaml"
    bad.write_text(text.replace("price_band_ad_hi: official_filing", "price_band_ad_jansatta: official_filing"),
                   encoding="utf-8")
    with pytest.raises(HierarchyError, match="price_band_ad_jansatta"):
        load_hierarchy(bad)
    gap = tmp_path / "uncovered.yaml"
    gap.write_text(text.replace("  rating_rationale: official_filing\n", ""), encoding="utf-8")
    with pytest.raises(HierarchyError, match="rating_rationale"):
        load_hierarchy(gap)
    assert H.relative_gap == D("0.005")


@pytest.mark.parametrize("a, b, same", [
    ((D("4690800000"), "4,690.80"), (D("4690800000"), "4,690.8"), True),
    ((D("4690800000"), "4,690.80"), (D("4690804000"), "4,690,804,000"), True),      # within ±₹5,000
    ((D("4690800000"), "4,690.80"), (D("4690900000"), "4,690.90"), False),
    ((D("8521800000"), "852.18"), (D("8521832200"), "8,521,832,200"), True),         # ₹852.18 crore is ±₹50,000
    (("TONBO IMAGING INDIA LIMITED", None), ("Tonbo Imaging India Ltd.", None), True),
    ((["BSE", "NSE"], None), (["NSE", "BSE"], None), True),
    ((["BSE", "NSE"], None), (["BSE"], None), False),
    ((date(2026, 10, 14), None), (date(2026, 10, 15), None), False),
    ((D("21"), "21"), ("21", None), False),                                          # a number never equals text
])
def test_agreement_is_within_printed_precision_else_exact(a, b, same):
    unit = D("1000000") if a[1] == "4,690.80" else D("10000000") if a[1] == "852.18" else None
    x = cand("f", a[0], raw=a[1])
    y = cand("f", b[0], raw=b[1])
    if unit:
        assert x.value / unit == D(a[1].replace(",", ""))      # the fixture really is in ₹ million / crore
    assert agree(x, y) is same


def test_agreeing_sources_resolve_to_the_top_ranked_and_log_why():
    snap = cand("issuer.cin", "U26700KA2003PLC033043", doc="approved_snapshot")
    rhp = cand("issuer.cin", "U26700KA2003PLC033043", page=0)
    r = resolve_group([snap, rhp], H)
    assert r.chosen is rhp and not r.conflict and r.status == ValidationStatus.AUTO_VALIDATED
    assert r.basis_of_validation == ValidationBasis.TWO_DOCUMENTS and r.confidence == Confidence.MEDIUM_HIGH
    assert "2 readings agree (two documents)" in r.note
    one = resolve_group([cand("issue.registrar", "KFin Technologies Limited")], H)
    assert one.status == ValidationStatus.EXTRACTED and one.confidence == Confidence.MEDIUM and one.note is None
    assert one.basis_of_validation is None
    pat = [cand("financial.pat", D("727570000"), raw="727.57", method=PARSER, basis=C, period=FY25, page=93),
           cand("financial.pat", D("727570000"), raw="727.57", method=PARSER, basis=C, period=FY25, page=333)]
    pages = resolve_group(pat, H)                     # summary and full statements: one document, consistency only
    assert pages.basis_of_validation == ValidationBasis.TWO_PAGES and pages.chosen is pat[0]
    assert pages.status == ValidationStatus.EXTRACTED and pages.confidence == Confidence.MEDIUM
    two = resolve_group([*pat, cand("financial.pat", D("727570000"), raw="727.57", method=VISION, basis=C,
                                    period=FY25, page=93)], H)
    assert two.status == ValidationStatus.AUTO_VALIDATED and two.confidence == Confidence.HIGH
    assert two.basis_of_validation == ValidationBasis.TWO_METHODS


def test_the_same_reading_twice_on_one_page_is_one_reading():
    """A page that prints a figure in two tables, read by one method, says it once: no second source, no second page."""
    twice = [cand("financial.pat", D("727570000"), raw="727.57", method=PARSER, basis=C, period=FY25, page=93)
             for _ in range(2)]
    r = resolve_group(twice, H)
    assert r.chosen is twice[0] and not r.conflict and r.basis_of_validation is None
    assert r.status == ValidationStatus.EXTRACTED and r.confidence == Confidence.MEDIUM


def test_never_silently_picks_even_when_one_source_outranks_the_other():
    rhp = cand("issue.listing_exchanges", ["BSE", "NSE"], page=1)
    snap = cand("issue.listing_exchanges", ["BSE"], doc="approved_snapshot")
    r = resolve_group([rhp, snap], H)
    assert r.conflict and r.chosen is None and r.status == ValidationStatus.CONFLICT and r.confidence == Confidence.LOW
    assert r.suggested is rhp and r.relative_gap is None and r.material(False, H.relative_gap)   # lists: material
    assert "rank 1: BSE, NSE (rhp.pdf, PDF page index 1, Cover page)" in r.note and "rank 5: BSE" in r.note


def test_english_and_hindi_ads_are_compared():
    en = cand("issue.price_band_upper", D("700.00"), doc="price_band_ad_en", raw="`700.00")
    hi = cand("issue.price_band_upper", D("770.00"), doc="price_band_ad_hi", raw="₹770.00")
    assert resolve_group([en, hi], H).conflict
    hi_ok = cand("issue.price_band_upper", D("700"), doc="price_band_ad_hi", raw="₹700")
    assert resolve_group([en, hi_ok], H).chosen is en


def test_superseded_post_as_of_and_previous_notes_are_left_out_with_the_reason():
    rhp = cand("issue.ofs_shares", D("12174046"), raw="12,174,046")
    drhp = cand("issue.ofs_shares", D("18085246"), doc="drhp", raw="18,085,246")
    r = resolve_group([drhp, rhp], H, case_doc_types=frozenset({"rhp", "drhp"}))
    assert r.chosen is rhp and not r.conflict and "the RHP replaces the DRHP" in r.note
    assert [(c, kind) for c, kind, _ in r.left_out] == [(drhp, "superseded_by_rhp")]   # kept for the changes view
    assert resolve_group([drhp], H, case_doc_types=frozenset({"drhp"})).chosen is drhp     # no RHP yet: DRHP used
    old_id = uuid.uuid4()
    old = cand("issue.lot_size", D("20"), doc="price_band_ad_en", raw="20", doc_id=old_id)
    new = cand("issue.lot_size", D("21"), doc="price_band_ad_en", raw="21")
    r = resolve_group([old, new], H, replaced=frozenset({old_id}))
    assert r.chosen is new and "superseded" in r.note
    late = cand("issue.lot_size", D("22"), doc="approved_snapshot", raw="22", doc_date=date(2026, 10, 22))
    r = resolve_group([new, late], H, as_of=date(2026, 10, 14))
    assert r.chosen is new and "after the appraisal as-of" in r.note
    note = cand("issue.lot_size", D("25"), doc="previous_note", raw="25")
    assert resolve_group([new, note], H).chosen is new
    r = resolve_group([note], H)
    assert r.chosen is None and not r.live and "never a source" in r.note


def test_a_bank_figure_read_for_another_industry_is_left_out_not_a_conflict():
    defence = replace(cand("bank.industry_utilisation", D("180000000"), doc="approved_snapshot", raw="180000000"),
                      scope=("industry", "Defence and Aerospace"))
    electronics = replace(cand("bank.industry_utilisation", D("310000000"), doc="approved_snapshot",
                               raw="310000000"), scope=("industry", "Electronics and Electrical Equipment"))
    r = resolve_group([defence, electronics], H, scopes={"industry": "electronics and  electrical equipment"})
    assert r.chosen is electronics and not r.conflict
    assert [(c, kind) for c, kind, _ in r.left_out] == [(defence, "other_scope")]
    assert "read for industry 'Defence and Aerospace'" in r.left_out[0][2]
    assert resolve_group([defence, electronics], H).conflict                 # no current category: never a pick
    other = resolve_group([defence, electronics], H, scopes={"group": "Northbridge Group"})
    assert other.conflict                                                     # another dimension leaves none out


def test_groups_are_per_field_basis_and_period():
    res = resolve([cand("financial.pat", D("727570000"), raw="727.57", method=PARSER, basis=C, period=FY25),
                   cand("financial.pat", D("508800000"), raw="508.80", method=PARSER, basis=C,
                        period=fiscal_year(2026)),
                   cand("issuer.cin", "U26700KA2003PLC033043")], H)
    assert len(res) == 3 and not any(r.conflict for r in res)


def test_table_rows_agree_only_when_every_printed_column_does():
    row = {"name": "SBI INFRASTRUCTURE FUND", "category": "Mutual fund", "shares": "249690", "price": "700.00",
           "amount": "174783000.00", "page_index": 0, "bbox": [74.4, 440.7, 532.4, 450.7]}
    text = cand("anchor.allocations", [row], doc="anchor_filing")
    moved = cand("anchor.allocations", [{**row, "page_index": 3, "bbox": [1, 2, 3, 4]}], doc="anchor_filing",
                 method=ExtractionMethod.OCR)
    misread = cand("anchor.allocations", [{**row, "name": "SBIINFRASTRUCTURE FUND"}], doc="anchor_filing",
                   method=ExtractionMethod.OCR)
    other_shares = cand("anchor.allocations", [{**row, "shares": "249609"}], doc="anchor_filing")
    no_category = cand("anchor.allocations", [{**row, "category": None}], doc="anchor_filing")
    assert agree(text, moved)                                   # a row printed elsewhere is the same row
    assert not agree(text, misread) and not agree(text, other_shares) and not agree(text, no_category)


ANCHOR_DAY = date(2026, 10, 14)
ROWS = [{"name": "SBI INFRASTRUCTURE FUND", "category": "Mutual fund", "shares": "249690", "price": "700.00",
         "amount": "174783000.00", "page_index": 0, "bbox": [74.4, 440.7, 532.4, 450.7]},
        {"name": "HDFC LIFE INSURANCE COMPANY LIMITED", "category": "Life insurance", "shares": "71484",
         "price": "700.00", "amount": "50038800.00", "page_index": 1, "bbox": [74.4, 120.0, 532.4, 130.0]}]
SCAN_ID, TEXT_ID = uuid.uuid4(), uuid.uuid4()


def anchor_pair(scan_rows, *, scan_date=ANCHOR_DAY, text_date=ANCHOR_DAY, scan_method=ExtractionMethod.OCR):
    text = cand("anchor.allocations", ROWS, doc="anchor_filing", doc_date=text_date, doc_id=TEXT_ID)
    scan = cand("anchor.allocations", scan_rows, doc="anchor_filing", method=scan_method, doc_date=scan_date,
                doc_id=SCAN_ID)
    return text, scan


def test_a_scan_of_the_same_anchor_letter_yields_to_its_text_copy_and_name_misreads_are_info():
    misread = [{**ROWS[0], "name": "SBIINFRASTRUCTURE FUND", "page_index": 2},
               {**ROWS[1], "name": "HDFC LIFF INSURANCE", "category": None, "bbox": [1, 2, 3, 4]}]
    text, scan = anchor_pair(misread)
    r = resolve_group([scan, text], H)
    assert r.chosen is text and not r.conflict and r.status != ValidationStatus.CONFLICT
    assert r.info and r.info.startswith("Info:") and "text-layer copy is used" in r.info
    assert "SBIINFRASTRUCTURE FUND" in r.info and "HDFC LIFF INSURANCE" in r.info     # every OCR name difference
    assert r.info in r.note


@pytest.mark.parametrize("change", [{"shares": "249609"}, {"amount": "174783001.00"}, {"price": "665.00"}])
def test_a_figure_difference_between_scan_and_text_is_still_a_conflict(change):
    text, scan = anchor_pair([{**ROWS[0], **change}, ROWS[1]])
    r = resolve_group([scan, text], H)
    assert r.conflict and r.chosen is None and r.info is None


def test_the_text_copy_wins_only_for_the_same_document_scan_and_text():
    names = [{**ROWS[0], "name": "SBI INFRA FUND"}, ROWS[1]]
    assert resolve_group(list(anchor_pair(names, scan_date=date(2026, 10, 15))), H).conflict    # another date
    assert resolve_group(list(anchor_pair(names, scan_date=None, text_date=None)), H).conflict  # no date printed
    assert resolve_group(list(anchor_pair(names, scan_method=ExtractionMethod.TEXT)), H).conflict  # two text copies
    assert resolve_group(list(anchor_pair(names[:1])), H).conflict                            # a row missing


def test_ratings_agree_on_agency_grade_outlook_and_term():
    gold = yaml.safe_load((Path(__file__).resolve().parents[2] / "data/gold/tonbo_gold.yaml")
                          .read_text(encoding="utf-8"))["fields"]["issuer.credit_rating"]["expected"]
    other = [{**gold[0], "agency": "CRISIL Ratings Limited", "as_on": None}, gold[1]]
    assert agree(cand("issuer.credit_rating", gold), cand("issuer.credit_rating", other))
    short_name = [{**e, "agency": "CRISIL"} for e in gold]                     # one agency, two forms of its name
    assert agree(cand("issuer.credit_rating", gold), cand("issuer.credit_rating", short_name))
    another = [{**e, "agency": "CARE Ratings Limited"} for e in gold]
    assert not agree(cand("issuer.credit_rating", gold), cand("issuer.credit_rating", another))
    worse = [{**gold[0], "grade": "BBB", "text": "BBB/Stable"}, gold[1]]
    assert not agree(cand("issuer.credit_rating", gold), cand("issuer.credit_rating", worse))


def test_an_outlook_only_one_reading_prints_is_no_disagreement_and_the_fuller_reading_is_used():
    """Priority Jewels: "CARE BBB" in one passage, "CARE BBB; Stable" in two others."""
    def rated(outlook, page):
        return cand("issuer.credit_rating", [{"agency": "CARE", "grade": "BBB", "outlook": outlook, "term": "long"}], page=page)

    bare, stable = rated(None, 26), rated("Stable", 96)
    assert agree(bare, stable) and agree(stable, bare) and not agree(stable, rated("Negative", 304))
    r = resolve_group([bare, stable], H)
    assert r.chosen is stable and not r.conflict


# --- persistence ----------------------------------------------------------------------------------------------
def _setup(session, tmp_path, types=("rhp", "approved_snapshot")):
    import pymupdf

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
    for t in types:
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), f"{t} document", fontname="helv")
        doc = ingest(session, store, pdf.tobytes(), DocumentMeta(f"{t}.pdf", DocumentType(t),
                                                                          Confidentiality.PUBLIC),
                     uploaded_by="analyst").document
        session.add(CaseDocument(case_id=case.id, document_id=doc.id, linked_by="analyst"))
        docs[t] = doc
    session.flush()
    return case, docs


def _fc(session, case, doc, field, value, raw, *, method=TEXT, page=0, basis=NA, period=None):
    from app.models.field_candidate import FieldCandidate

    fc = FieldCandidate(case_id=case.id, field_name=field, reporting_basis=basis, raw_text=raw, method=method,
                        dedupe_key=uuid.uuid4().hex, source_document_id=doc.id, page_index=page, page_label=None,
                        section="Cover page", bbox=[1.0, 2.0, 3.0, 4.0], base_unit="shares" if raw else None)
    if period is not None:
        fc.period_type, fc.period_start, fc.period_end = period.type, period.start, period.end
        fc.period_months, fc.period_label = period.months, period.label
    fc.value = value
    session.add(fc)
    session.flush()
    return fc


def test_resolve_case_writes_records_a_blocking_conflict_and_is_idempotent(session, tmp_path):
    from sqlalchemy import select

    from app.models.audit_event import AuditEvent
    from app.models.enums import Availability, ExceptionType, Severity
    from app.models.exception import ExceptionRecord
    from app.pipeline.s5_validate.resolver import latest_fields, resolve_case

    case, docs = _setup(session, tmp_path)
    rhp, snap = docs["rhp"], docs["approved_snapshot"]
    chosen = _fc(session, case, rhp, "shareholding.pre_issue_shares", D("57282100"), "57,282,100", page=110)
    _fc(session, case, snap, "shareholding.pre_issue_shares", D("57282100"), "5,72,82,100")
    rhp_listing = _fc(session, case, rhp, "issue.listing_exchanges", ["BSE", "NSE"], None, page=1)
    _fc(session, case, snap, "issue.listing_exchanges", ["BSE"], None)

    out = resolve_case(session, case.id)
    assert len(out.written) == 2 and out.conflicts == 1 and len(out.exceptions) == 1
    by = {r.field_name: r for r in latest_fields(session, case.id)}
    shares = by["shareholding.pre_issue_shares"]
    assert shares.value == D("57282100") and shares.chosen_candidate_id == chosen.id and shares.page_index == 110
    assert shares.validation_status == ValidationStatus.AUTO_VALIDATED and shares.availability == Availability.AVAILABLE
    listing = by["issue.listing_exchanges"]
    assert listing.value is None and listing.chosen_candidate_id is None and listing.page_index is None
    assert listing.validation_status == ValidationStatus.CONFLICT and listing.confidence == Confidence.LOW
    assert listing.suggested_candidate_id == rhp_listing.id
    assert shares.validation_basis == ValidationBasis.TWO_DOCUMENTS and shares.confidence == Confidence.MEDIUM_HIGH
    (exc,) = session.scalars(select(ExceptionRecord)).all()
    assert exc.type == ExceptionType.CONFLICTING_VALUE and exc.severity == Severity.HIGH and exc.blocking
    assert exc.clear_before_final and "not measurable" in exc.description
    assert exc.linked_records[0] == {"record_type": "field", "record_id": str(listing.record_id), "version": 1}
    assert len(exc.linked_records) == 3 and "approved_snapshot.pdf" in exc.description
    actions = [e.action for e in session.scalars(select(AuditEvent))]
    assert actions.count("field.resolved") == 1 and actions.count("field.conflict") == 1
    assert "exception.raised" in actions

    again = resolve_case(session, case.id)                   # same candidates: nothing new
    assert again.written == [] and again.exceptions == [] and again.unchanged == 2

    _fc(session, case, snap, "shareholding.pre_issue_shares", D("57282000"), "57,282,000")   # a new disagreement
    third = resolve_case(session, case.id)
    (rec,) = third.written
    assert rec.record_id == shares.record_id and rec.version == 2 and rec.validation_status == ValidationStatus.CONFLICT
    assert shares.version == 1 and shares.value == D("57282100")                              # original kept
    critical_small = third.exceptions[0]                       # 0.0002% apart, but the field is critical
    assert critical_small.severity == Severity.HIGH and critical_small.blocking


def test_conflict_severity_follows_materiality_and_superseded_candidates_stay(session, tmp_path):
    from sqlalchemy import select

    from app.models.enums import Severity
    from app.models.exception import ExceptionRecord
    from app.models.field_candidate import FieldCandidate
    from app.pipeline.s5_validate.resolver import latest_fields, resolve_case

    case, docs = _setup(session, tmp_path, ("rhp", "approved_snapshot", "drhp"))
    rhp, snap, drhp = docs["rhp"], docs["approved_snapshot"], docs["drhp"]
    _fc(session, case, rhp, "issue.fresh_issue_expenses", D("100000000"), "100,000,000")          # not critical
    _fc(session, case, snap, "issue.fresh_issue_expenses", D("100200000"), "100,200,000")         # 0.2% apart
    _fc(session, case, rhp, "issue.ofs_shares", D("12174046"), "12,174,046")
    old = _fc(session, case, drhp, "issue.ofs_shares", D("18085246"), "18,085,246")
    _fc(session, case, rhp, "bank.group_utilisation", D("500000000"), "500,000,000")             # not critical
    _fc(session, case, snap, "bank.group_utilisation", D("505000000"), "505,000,000")            # 1% apart
    resolve_case(session, case.id)
    by_desc = {e.description.split(":")[0]: e for e in session.scalars(select(ExceptionRecord))}
    exc, wide = by_desc["issue.fresh_issue_expenses"], by_desc["bank.group_utilisation"]
    assert exc.severity == Severity.MEDIUM and not exc.blocking and exc.clear_before_final
    assert wide.severity == Severity.HIGH and wide.blocking and "1.00%" in wide.description
    assert "0.20%" in exc.description and "not critical" in exc.description
    ofs = next(r for r in latest_fields(session, case.id) if r.field_name == "issue.ofs_shares")
    assert ofs.value == D("12174046") and not ofs.validation_basis
    assert ofs.left_out == [{"candidate_id": str(old.id), "kind": "superseded_by_rhp",
                             "reason": "superseded: the RHP replaces the DRHP"}]
    assert session.get(FieldCandidate, old.id) is not None                       # kept for the DRHP-to-RHP view
    _fc(session, case, snap, "issue.fresh_issue_expenses", D("101000000"), "101,000,000")         # now 1% apart
    out = resolve_case(session, case.id)
    assert out.exceptions == []                     # the open conflict on the record stays the one to resolve


def test_reviewer_decisions_are_never_replaced_by_the_system(session, tmp_path):
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s5_validate.resolver import latest_fields, resolve_case

    case, docs = _setup(session, tmp_path)
    _fc(session, case, docs["rhp"], "issue.listing_exchanges", ["BSE", "NSE"], None, page=1)
    _fc(session, case, docs["approved_snapshot"], "issue.listing_exchanges", ["BSE"], None)
    resolve_case(session, case.id)
    (conflict,) = latest_fields(session, case.id)
    picked = ExtractedField(case_id=case.id, field_name=conflict.field_name, reporting_basis=NA,
                            availability=conflict.availability, validation_status=ValidationStatus.REVIEWER_CONFIRMED,
                            confidence=Confidence.HIGH, record_id=conflict.record_id, version=2,
                            created_by="user:reviewer")
    picked.value = ["BSE", "NSE"]
    session.add(picked)
    session.flush()
    out = resolve_case(session, case.id)
    assert out.written == [] and out.kept_reviewer == 1
    assert latest_fields(session, case.id)[0].validation_status == ValidationStatus.REVIEWER_CONFIRMED


def test_dependents_of_a_conflict_are_unsupported_never_computed_from_a_picked_value(session, tmp_path):
    from app.models.enums import MetricExceptionStatus as MS
    from app.models.enums import PriceBasis
    from app.pipeline.s6_calculate.bank_metrics import params_from_policy
    from app.pipeline.s6_calculate.engine import Value, compute
    from app.pipeline.s5_validate.resolver import field_values, latest_fields, resolve_case

    case, docs = _setup(session, tmp_path)
    _fc(session, case, docs["rhp"], "shareholding.pre_issue_shares", D("57282100"), "57,282,100", page=110)
    _fc(session, case, docs["approved_snapshot"], "shareholding.pre_issue_shares", D("57000000"), "57,000,000")
    resolve_case(session, case.id)
    values = field_values(latest_fields(session, case.id))
    assert values[0].conflict and values[0].value is None and values[0].ref[1] == 1
    catalogue = Path(__file__).resolve().parents[1] / "app" / "catalogue"
    params = params_from_policy(yaml.safe_load((catalogue / "policy_rules.yaml").read_text(encoding="utf-8")))
    res = compute([*values, Value("issue.type", "ofs"), Value("issue.fresh_issue_amount", None, not_applicable=True),
                   Value("issue.ofs_shares", D("12174046")), Value("issue.price_band_lower", D("665")),
                   Value("issue.price_band_upper", D("700"))], params=params)
    for price in (PriceBasis.LOWER, PriceBasis.UPPER):
        cap = res.one("market_cap_post_issue", price=price)
        assert cap.value is None and cap.status == MS.CONFLICT_IN_INPUT


@pytest.mark.parametrize("a, b, same", [
    (["Babulal D Mehta"], ["Babulal D. Mehta"], True), (["Manish Mimani (HUF)"], ["Manish Mimani HUF"], True),
    (["Babulal D Mehta"], ["Babulal K Mehta"], False),
])
def test_names_agree_whatever_stops_and_brackets_they_are_printed_with(a, b, same):
    r = resolve_group([cand("issuer.promoters", a, page=0), cand("issuer.promoters", b, page=6)], H)
    assert r.conflict is not same
