"""Availability (s5_validate/availability.py): rule-based Not applicable, critical and non-critical missing fields,
Pending placeholders, and the Missing field exceptions they raise. OFS-only issue → fresh issue fields Not applicable."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models.enums import Availability, ReportingBasis, ValidationStatus
from app.pipeline.s4_extract.period_basis import BasisStatement
from app.pipeline.s5_validate.availability import (
    FieldDef,
    Placeholder,
    evaluate_rule,
    load_catalogue,
    parse_rule,
    plan,
)
from app.pipeline.s5_validate.normalise import fiscal_year, parse_period

D = Decimal
C, S, NA = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE, ReportingBasis.NOT_APPLICABLE
FY24, FY25, FY26 = fiscal_year(2024), fiscal_year(2025), fiscal_year(2026)
FIELDS = [FieldDef("issue.type", True), FieldDef("issue.fresh_issue_amount", True, na_rule="issue.type == ofs"),
          FieldDef("issue.fresh_issue_expenses", False, na_rule="issue.type == ofs"),
          FieldDef("issue.lot_size", True), FieldDef("issue.brlms", False),
          FieldDef("financial.pat", True, per_basis=True, per_period=True),
          FieldDef("financial.ebitda", True, per_basis=True, per_period=True),
          FieldDef("financial.exceptional_items", False, per_basis=True, per_period=True, optional=True),
          FieldDef("financial.total_equity", False, per_basis=True, per_period=True, stock=True),
          FieldDef("financial.revenue_growth_issuer_reported", False, per_period=True, expected=False)]


def rec(field, value, basis=NA, period=None, availability=Availability.AVAILABLE,
        status=ValidationStatus.EXTRACTED):
    return SimpleNamespace(field_name=field, value=value, reporting_basis=basis, availability=availability,
                           validation_status=status, period_type=period.type if period else None,
                           period_start=period.start if period else None, period_end=period.end if period else None,
                           period_months=period.months if period else None, period_label=period.label if period else None)


def by(p, basis=NA, label=None):
    return {m.field_name: m for m in p.marks if m.basis == basis and (m.period.label if m.period else None) == label}


@pytest.mark.parametrize("text, field, op, values", [
    ("issue.type == ofs", "issue.type", "==", ("ofs",)),
    ("issue.type != fresh", "issue.type", "!=", ("fresh",)),
    ("issue.type in [ofs, both]", "issue.type", "in", ("ofs", "both")),
    ("anchor.total_amount == 0", "anchor.total_amount", "==", ("0",)),
])
def test_rules_use_a_fixed_operator_set(text, field, op, values):
    r = parse_rule(text)
    assert (r.field, r.op, r.values) == (field, op, values)


@pytest.mark.parametrize("text", ["__import__('os').system('x')", "issue.type > 3", "issue.type == ofs; drop",
                                  "issue.type in ofs", "len(issue.type) == 3", "issue.type == (ofs)"])
def test_anything_else_is_refused_never_evaluated(text):
    with pytest.raises(ValueError):
        parse_rule(text)


def test_rule_values_compare_as_text_or_decimal_and_unresolved_inputs_cannot_decide():
    assert evaluate_rule(parse_rule("issue.type == ofs"), {"issue.type": "OFS"})[0] is True
    assert evaluate_rule(parse_rule("issue.type != ofs"), {"issue.type": "both"})[0] is True
    assert evaluate_rule(parse_rule("anchor.total_amount == 0"), {"anchor.total_amount": D("0.00")})[0] is True
    decided, reason = evaluate_rule(parse_rule("issue.type == ofs"), {})
    assert decided is None and "issue.type is not resolved" in reason


def test_catalogue_rules_parse_and_reported_only_fields_are_not_expected():
    cat = {f.key: f for f in load_catalogue()}
    assert cat["issue.fresh_issue_amount"].na_rule == "issue.type == ofs"
    assert not cat["financial.revenue_growth_issuer_reported"].expected
    assert cat["financial.total_equity"].stock and not cat["financial.pat"].stock


def test_ofs_only_issue_makes_fresh_issue_fields_not_applicable_without_exceptions():
    p = plan([rec("issue.type", "ofs"), rec("issue.lot_size", D("21"))], FIELDS)
    marks = by(p)
    for key in ("issue.fresh_issue_amount", "issue.fresh_issue_expenses"):
        m = marks[key]
        assert m.availability == Availability.NOT_APPLICABLE and not m.exception
        assert m.note == "Not applicable by rule: issue.type == ofs"
    assert marks["issue.brlms"].availability == Availability.NOT_AVAILABLE_NON_CRITICAL and marks["issue.brlms"].exception
    assert "issue.type" not in marks and "issue.lot_size" not in marks


def test_fresh_issue_or_an_unresolved_type_leaves_the_fields_missing_never_not_applicable():
    both = by(plan([rec("issue.type", "both")], FIELDS))
    assert both["issue.fresh_issue_amount"].availability == Availability.NOT_AVAILABLE_CRITICAL
    assert both["issue.fresh_issue_expenses"].availability == Availability.NOT_AVAILABLE_NON_CRITICAL
    conflict = by(plan([rec("issue.type", None, status=ValidationStatus.CONFLICT)], FIELDS))
    m = conflict["issue.fresh_issue_amount"]
    assert m.availability == Availability.NOT_AVAILABLE_CRITICAL and "issue.type is not resolved" in m.note
    assert "issue.type" not in conflict                          # a Conflict record is not a missing field


def test_placeholders_are_pending_with_their_citation():
    ph = Placeholder("issue.lot_size", "printed as [●] in the RHP; fixed in the price band advertisement",
                     "doc-1", 3, "iii", "Cover page", [1.0, 2.0, 3.0, 4.0])
    m = by(plan([rec("issue.type", "ofs")], FIELDS, placeholders=[ph]))["issue.lot_size"]
    assert m.availability == Availability.PENDING and m.source["page_index"] == 3 and m.exception


def test_financial_gaps_by_basis_and_period_with_the_standalone_only_year_not_applicable():
    q1 = parse_period("three months period ended June 30, 2026")
    records = [rec("issue.type", "ofs"),
               rec("financial.pat", D("685430000"), S, FY24), rec("financial.pat", D("727570000"), C, FY25),
               rec("financial.pat", D("508800000"), C, FY26), rec("financial.pat", D("-177370000"), C, q1),
               rec("financial.ebitda", D("1"), C, FY26)]
    stmt = BasisStatement(date(2024, 3, 31), S, 342, "Fiscal 2024 is presented on a standalone basis")
    p = plan(records, FIELDS, basis_statements=[stmt], basis_document_id="rhp-id")
    na = by(p, C, "FY24")["financial.pat"]
    assert na.availability == Availability.NOT_APPLICABLE and not na.exception
    assert "standalone basis only" in na.note and na.source == {"document_id": "rhp-id", "page_index": 342,
                                                                "page_label": None, "section": None, "bbox": None}
    ebitda = by(p, C, "FY25")["financial.ebitda"]
    assert ebitda.availability == Availability.NOT_AVAILABLE_CRITICAL and ebitda.critical and ebitda.exception
    assert by(p, S, "FY24")["financial.ebitda"].availability == Availability.NOT_AVAILABLE_NON_CRITICAL   # not primary
    standalone_fy25 = by(p, S, "FY25")["financial.pat"]
    assert standalone_fy25.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not standalone_fy25.exception
    assert "no standalone figures for FY25" in standalone_fy25.note
    gaps = {(b, per.label): keys for b, per, keys in p.period_gaps}
    assert set(gaps) == {(S, "FY25"), (S, "FY26"), (S, q1.label)}                # one exception per period
    optional = by(p, C, "FY25")["financial.exceptional_items"]
    assert optional.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not optional.exception
    assert "financial.revenue_growth_issuer_reported" not in {m.field_name for m in p.marks}


# --- persistence ----------------------------------------------------------------------------------------------
def test_mark_availability_writes_once_raises_missing_and_closes_it_when_the_value_arrives(session, tmp_path):
    import uuid

    import pymupdf
    from sqlalchemy import select

    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.document import CaseDocument
    from app.models.enums import Confidentiality, DocumentType, ExceptionStatus, ExceptionType, IpoType, Severity
    from app.models.exception import ExceptionRecord
    from app.models.extracted_field import ExtractedField
    from app.models.field_candidate import FieldCandidate
    from app.models.enums import ExtractionMethod
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.availability import mark_availability
    from app.pipeline.s5_validate.resolver import latest_fields, resolve_case

    store = LocalStorage(tmp_path / "storage")
    case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="user:analyst")
    session.add(case)
    session.flush()
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "RHP", fontname="helv")
    doc = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    session.add(CaseDocument(case_id=case.id, document_id=doc.id, linked_by="analyst"))

    def candidate(field, value):
        fc = FieldCandidate(case_id=case.id, field_name=field, reporting_basis=NA, raw_text=str(value),
                            method=ExtractionMethod.TEXT, dedupe_key=uuid.uuid4().hex, source_document_id=doc.id,
                            page_index=0, bbox=[1.0, 1.0, 2.0, 2.0])
        fc.value = value
        session.add(fc)
        session.flush()

    candidate("issue.type", "ofs")
    resolve_case(session, case.id)
    cat = FIELDS[:5]
    out = mark_availability(session, case.id, catalogue=cat)
    by_field = {r.field_name: r for r in latest_fields(session, case.id)}
    assert by_field["issue.fresh_issue_amount"].availability == Availability.NOT_APPLICABLE
    assert by_field["issue.fresh_issue_amount"].validation_status == ValidationStatus.AUTO_VALIDATED
    lot = by_field["issue.lot_size"]
    assert lot.availability == Availability.NOT_AVAILABLE_CRITICAL and lot.value is None
    sev = {e.description.split(":")[0]: e for e in out.exceptions}
    assert set(sev) == {"issue.lot_size", "issue.brlms"}                       # none for Not applicable
    assert sev["issue.lot_size"].severity == Severity.CRITICAL and sev["issue.lot_size"].blocking
    assert sev["issue.brlms"].severity == Severity.LOW and not sev["issue.brlms"].blocking

    again = mark_availability(session, case.id, catalogue=cat)                  # nothing new
    assert again.written == [] and again.exceptions == [] and again.unchanged == 4

    candidate("issue.lot_size", D("21"))                                        # the value arrives
    resolve_case(session, case.id)
    lot2 = next(r for r in latest_fields(session, case.id) if r.field_name == "issue.lot_size")
    assert lot2.record_id == lot.record_id and lot2.version == 2 and lot2.value == D("21")
    third = mark_availability(session, case.id, catalogue=cat)
    (closed,) = third.closed
    assert closed.status == ExceptionStatus.RESOLVED and closed.resolved_by == "system:s5_validate"
    assert closed.record_id == sev["issue.lot_size"].record_id and closed.version == 2
    assert "issue.lot_size version 2" in closed.rationale
    open_missing = [e for e in session.scalars(select(ExceptionRecord)) if e.type == ExceptionType.MISSING_FIELD]
    assert len(open_missing) == 3                                               # v1 kept beside its v2
    assert len(session.scalars(select(ExtractedField).where(
        ExtractedField.field_name == "issue.lot_size")).all()) == 2             # the missing version is kept


# --- derived fields (catalogue derived: {metric, from, when}) --------------------------------------------------
DERIVED = [FieldDef("financial.pat", True, per_basis=True, per_period=True),
           FieldDef("financial.pat_attributable_to_owners", True, per_basis=True, per_period=True,
                    derived=("pat_attributable_derived", ("financial.pat",), "issuer.subsidiaries_wholly_owned == yes")),
           FieldDef("financial.total_borrowings", True, per_basis=True, per_period=True, stock=True,
                    derived=("total_borrowings_derived",
                             ("financial.current_borrowings", "financial.non_current_borrowings"), None)),
           FieldDef("financial.current_borrowings", False, per_basis=True, per_period=True, stock=True),
           FieldDef("financial.non_current_borrowings", False, per_basis=True, per_period=True, stock=True)]


def test_a_derivable_field_is_not_printed_non_critical_and_otherwise_stays_missing():
    records = [rec("financial.pat", D("10"), C, FY25), rec("financial.pat", D("12"), C, FY26),
               rec("financial.current_borrowings", D("30"), C, FY26),
               rec("financial.non_current_borrowings", D("0"), C, FY26)]          # a printed dash is nil
    p = plan(records, DERIVED)
    tb26, tb25 = by(p, C, "FY26")["financial.total_borrowings"], by(p, C, "FY25")["financial.total_borrowings"]
    assert tb26.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not tb26.exception
    assert tb26.note == ("not printed for FY26; derived by total_borrowings_derived from financial.current_borrowings, "
                         "financial.non_current_borrowings")
    assert tb25.availability == Availability.NOT_AVAILABLE_CRITICAL and tb25.exception        # components missing
    pat = by(p, C, "FY26")["financial.pat_attributable_to_owners"]
    assert pat.availability == Availability.NOT_AVAILABLE_CRITICAL                            # no NCI-nil evidence
    p2 = plan(records + [rec("issuer.subsidiaries_wholly_owned", "yes")], DERIVED)
    pat2 = by(p2, C, "FY26")["financial.pat_attributable_to_owners"]
    assert pat2.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not pat2.exception
    assert "derived by pat_attributable_derived" in pat2.note and "== yes" in pat2.note


def test_catalogue_derived_entries_name_registered_metrics_with_catalogued_inputs():
    from app.pipeline.s6_calculate.registry import load_registry

    reg, cat = load_registry(), load_catalogue()
    keys = {f.key for f in cat}
    derived = {f.key: f.derived for f in cat if f.derived}
    assert set(derived) == {"financial.pat_attributable_to_owners", "financial.total_borrowings",
                            "financial.trade_payables", "issue.fresh_issue_amount", "issue.ofs_shares",
                            "issue.employee_reservation_shares", "issue.qib_portion_shares", "issue.promoter_ofs_shares",
                            "shareholding.promoter_post_shares"}

    def reads(metric):                                    # the fields a metric uses, its input metrics' included
        spec = reg[metric]
        return {k for k in spec.input_keys if not k.startswith("metric.")}.union(*(reads(d) for d in spec.metric_deps))

    for field, (metric, entries, when) in derived.items():
        inputs = {k for e in entries for k in e.split("|")}
        assert metric in reg.keys() and inputs <= keys and inputs <= reads(metric)
        assert any(field in g and f"metric.{metric}" in g for s in reg for g in s.input_groups)   # used as alternative
        if when:
            assert parse_rule(when).field in keys


def test_the_form_of_the_offer_that_is_not_printed_is_no_gap():
    """The offer document states the fresh issue in shares and reserves nothing: the amount follows from the price,
    the other form of the offer for sale is optional, and the QIB portion can be derived."""
    cat = {f.key: f for f in load_catalogue() if f.key.startswith("issue.")}
    base = [rec("issue.type", "both"), rec("issue.fresh_issue_shares", D("1000")), rec("issue.ofs_shares", D("500")),
            rec("issue.reservations", "none"), rec("issue.nib_pct", D("0.15")), rec("issue.retail_pct", D("0.35"))]
    marks = by(plan(base, list(cat.values())))
    for key, note in (("issue.fresh_issue_amount", "derived by fresh_issue_amount_derived from issue.fresh_issue_shares"),
                      ("issue.ofs_amount", "(optional)"),
                      ("issue.qib_portion_shares", "derived by qib_portion_max from issue.ofs_shares, issue.fresh_issue_shares, "
                                                   "issue.nib_pct, issue.retail_pct")):
        assert marks[key].availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not marks[key].exception
        assert note in marks[key].note
    for key in ("issue.employee_reservation_shares", "issue.shareholder_reservation_amount", "issue.employee_discount"):
        assert marks[key].availability == Availability.NOT_APPLICABLE
    # neither form printed: the amount is missing, and so is the QIB portion
    marks = by(plan([r for r in base if r.field_name != "issue.fresh_issue_shares"], list(cat.values())))
    assert marks["issue.fresh_issue_amount"].availability == Availability.NOT_AVAILABLE_CRITICAL
    assert marks["issue.fresh_issue_amount"].exception and marks["issue.qib_portion_shares"].exception
    assert not marks["issue.fresh_issue_shares"].exception


def test_qib_portion_is_derived_for_an_offer_for_sale_with_a_printed_employee_reservation():
    cat = [FieldDef("issue.qib_portion_shares", True,
                    derived=("qib_portion_max", ("issue.ofs_shares", "issue.employee_reservation_shares"),
                             "issue.type == ofs")),
           FieldDef("issue.ofs_shares", True), FieldDef("issue.employee_reservation_shares", False),
           FieldDef("issue.type", True)]
    base = [rec("issue.ofs_shares", D("12174046")), rec("issue.type", "ofs")]
    assert by(plan(base, cat))["issue.qib_portion_shares"].availability == Availability.NOT_AVAILABLE_CRITICAL
    p = plan(base + [rec("issue.employee_reservation_shares", D("14000"))], cat)
    qib = by(p)["issue.qib_portion_shares"]
    assert qib.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not qib.exception
    assert "derived by qib_portion_max" in qib.note
