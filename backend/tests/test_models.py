"""Data model (design §5): the five required records, supporting records, exact Decimals,
append-only versioning, optimistic locking and the audit hash chain."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.audit_chain import GENESIS, event_hash, verify_chain
from app.core.errors import AppendOnlyError
from app.models import (
    AuditEvent,
    CalculatedMetric,
    Case,
    CaseDocument,
    CaseVersion,
    ComplianceTest,
    Document,
    ExceptionRecord,
    ExtractedField,
    FieldCandidate,
    IcNoteSection,
    Page,
    PendingCommitment,
    PolicyRule,
    Snapshot,
    User,
)
from app.models.enums import (
    ApprovalStatus,
    Availability,
    Confidence,
    Confidentiality,
    DocumentType,
    ExceptionType,
    ExtractionMethod,
    IpoType,
    IssueType,
    MetricExceptionStatus,
    PeriodType,
    PriceBasis,
    ReportingBasis,
    Role,
    RuleStatus,
    SectionReviewStatus,
    Severity,
    ValidationStatus,
)
from app.pipeline.states import CaseState

SHA = "a" * 64


def _case(session) -> Case:
    c = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, issue_type=IssueType.OFS,
             appraisal_as_of=datetime(2026, 10, 14, tzinfo=UTC), created_by="user:analyst")
    session.add(c)
    session.flush()
    return c


def _rhp(session) -> Document:
    d = Document(file_name="rhp.pdf", doc_type=DocumentType.RHP, confidentiality=Confidentiality.PUBLIC,
                 checksum=SHA, storage_path="raw/tonbo/rhp.pdf", page_count=554, uploaded_by="user:analyst")
    session.add(d)
    session.flush()
    return d


def _revenue(case, doc, value="46908000000", version=1, record_id=None) -> ExtractedField:
    f = ExtractedField(
        case_id=case.id, field_name="financial.revenue_from_operations", unit="INR", unit_as_printed="₹ million",
        period_type=PeriodType.FULL_YEAR, period_start=date(2024, 4, 1), period_end=date(2025, 3, 31),
        period_months=12, period_label="FY25", source_document_id=doc.id, page_index=310, page_label="308",
        section="Restated financial information", bbox=[72.0, 400.5, 300.0, 412.0],
        confidence=Confidence.HIGH, validation_status=ValidationStatus.AUTO_VALIDATED,
        reporting_basis=ReportingBasis.CONSOLIDATED, availability=Availability.AVAILABLE,
        version=version, created_by="system:s5_validate",
    )
    if record_id is not None:
        f.record_id = record_id
    f.value = Decimal(value)
    return f


# --- schema -------------------------------------------------------------------------------------------------


def test_every_table_is_created(engine):
    tables = set(inspect(engine).get_table_names())
    assert {
        "users", "cases", "case_versions", "documents", "case_documents", "pages", "snapshots",
        "field_candidates", "extracted_fields", "calculated_metrics", "compliance_tests", "ic_note_sections",
        "audit_events", "exceptions", "policy_rules", "pending_commitments",
    } <= tables


@pytest.mark.parametrize(
    "model, columns",
    [
        # Problem statement §5 "Required components", mapped to column names.
        (ExtractedField, ["field_name", "value_decimal", "value_text", "value_date", "value_json", "unit",
                          "period_label", "source_document_id", "page_index", "page_label", "section", "bbox",
                          "confidence", "validation_status", "reporting_basis", "availability",
                          "chosen_candidate_id", "record_id", "version", "created_at"]),
        (CalculatedMetric, ["metric", "result", "is_nm", "formula", "excel_formula", "inputs", "period_label",
                            "unit", "exception_status", "reporting_basis", "price_basis", "calc_code_version"]),
        (ComplianceTest, ["rule_id", "rule_description", "policy_clause", "policy_version", "threshold",
                          "actual_value", "status", "status_reason", "reviewer_note", "rules_version",
                          "deviation_reference"]),
        (IcNoteSection, ["section_name", "verified_facts", "calculated_facts", "narrative", "sources",
                         "reviewer_status", "locked"]),
        (AuditEvent, ["actor", "action", "timestamp", "before_value", "after_value", "reason", "version",
                      "record_type", "record_id", "source_document_id", "page_ref", "model_id",
                      "prompt_version", "code_version", "prev_hash", "hash"]),
    ],
)
def test_required_records_have_problem_statement_components(model, columns):
    assert set(columns) <= set(model.__table__.columns.keys())


# --- exact Decimals -------------------------------------------------------------------------------------------


def test_decimal_round_trips_exactly(session):
    case, doc = _case(session), _rhp(session)
    f = _revenue(case, doc, value="8521832200.000000000000000001")
    session.add(f)
    session.commit()
    session.expire_all()
    got = session.get(ExtractedField, f.id)
    assert got.value == Decimal("8521832200.000000000000000001")
    assert isinstance(got.value, Decimal)


def test_decimal_keeps_trailing_zeros(session):
    case, doc = _case(session), _rhp(session)
    f = _revenue(case, doc, value="4690.80")
    session.add(f)
    session.commit()
    session.expire_all()
    assert str(session.get(ExtractedField, f.id).value) == "4690.80"


def test_float_is_rejected(session):
    case, doc = _case(session), _rhp(session)
    f = _revenue(case, doc)
    f.value_decimal = 0.1  # type: ignore[assignment]
    session.add(f)
    with pytest.raises(Exception) as exc:
        session.flush()
    assert "float" in str(exc.value).lower()


def test_typed_value_accessor():
    f = ExtractedField(field_name="issue.anchor_date")
    f.value = date(2026, 10, 14)
    assert f.value_kind.value == "date" and f.value == date(2026, 10, 14)
    f.value = ["JM Financial", "IIFL Capital Services"]
    assert f.value_kind.value == "json" and f.value_date is None
    f.value = "KFin Technologies"
    assert f.value_kind.value == "text"
    with pytest.raises(TypeError):
        f.value = 1.5


# --- append-only versioning -------------------------------------------------------------------------------------


def test_required_record_cannot_be_updated_in_place(session):
    case, doc = _case(session), _rhp(session)
    f = _revenue(case, doc)
    session.add(f)
    session.commit()
    f.value = Decimal("1")
    with pytest.raises(AppendOnlyError):
        session.flush()


def test_required_record_cannot_be_deleted(session):
    case, doc = _case(session), _rhp(session)
    f = _revenue(case, doc)
    session.add(f)
    session.commit()
    session.delete(f)
    with pytest.raises(AppendOnlyError):
        session.flush()


def test_correction_is_a_new_version_and_original_is_kept(session):
    case, doc = _case(session), _rhp(session)
    v1 = _revenue(case, doc)
    session.add(v1)
    session.commit()
    v2 = _revenue(case, doc, value="46910000000", version=2, record_id=v1.record_id)
    v2.validation_status = ValidationStatus.OVERRIDDEN
    session.add(v2)
    session.commit()
    rows = session.scalars(select(ExtractedField).where(ExtractedField.record_id == v1.record_id)
                           .order_by(ExtractedField.version)).all()
    assert [r.version for r in rows] == [1, 2]
    assert rows[0].value == Decimal("46908000000")


def test_two_reviewers_saving_the_same_version_second_is_refused(session):
    case, doc = _case(session), _rhp(session)
    v1 = _revenue(case, doc)
    session.add(v1)
    session.commit()
    session.add(_revenue(case, doc, value="1", version=2, record_id=v1.record_id))
    session.commit()
    session.add(_revenue(case, doc, value="2", version=2, record_id=v1.record_id))
    with pytest.raises(IntegrityError):
        session.commit()


def test_case_version_manifest_is_frozen_but_approval_can_change(session):
    case = _case(session)
    cv = CaseVersion(case_id=case.id, version_number=1, manifest={"fields": []}, manifest_hash="b" * 64,
                     created_by="system:freeze")
    session.add(cv)
    session.commit()
    cv.approval_status = ApprovalStatus.IN_REVIEW
    session.commit()
    cv.manifest = {"fields": ["tampered"]}
    with pytest.raises(AppendOnlyError):
        session.flush()


# --- supporting records -----------------------------------------------------------------------------------------


def test_document_identity_is_the_checksum(session):
    _rhp(session)
    session.add(Document(file_name="renamed.pdf", doc_type=DocumentType.RHP, confidentiality=Confidentiality.PUBLIC,
                         checksum=SHA, storage_path="x", uploaded_by="user:analyst"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_foreign_keys_are_enforced_on_sqlite(session):
    session.add(Page(document_id=uuid.uuid4(), page_index=0, printed_label="i"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_enums_are_stored_as_design_wording(session, engine):
    case = _case(session)
    session.add(ComplianceTest(case_id=case.id, rule_id="R1", rule_description="Credit rating BBB- stable or better",
                               policy_clause="Problem statement, Task 4", policy_version="UNCONFIRMED",
                               threshold={"operator": "rating_at_least", "rating": "BBB-"}, actual_value={},
                               status=RuleStatus.MANUAL_REVIEW, status_reason="No rating found",
                               reporting_basis=ReportingBasis.CONSOLIDATED, rules_version="0.1.0-draft",
                               created_by="system:s7_policy"))
    session.commit()
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select status from compliance_tests").scalar() == "Manual review"
        assert conn.exec_driver_sql("select state from cases").scalar() == CaseState.DRAFT.value


def test_full_object_graph_persists(session):
    user = User(name="Analyst One", role=Role.ANALYST, clearance=Confidentiality.INTERNAL)
    session.add(user)
    case, doc = _case(session), _rhp(session)
    session.add(CaseDocument(case_id=case.id, document_id=doc.id, linked_by="user:analyst"))
    session.add(Page(document_id=doc.id, page_index=310, printed_label="308", section="Restated financial information"))
    snap_doc = Document(file_name="nse.html", doc_type=DocumentType.APPROVED_SNAPSHOT,
                        confidentiality=Confidentiality.PUBLIC, checksum="c" * 64, storage_path="s", uploaded_by="u")
    session.add(snap_doc)
    session.flush()
    session.add(Snapshot(case_id=case.id, document_id=snap_doc.id, source_name="NSE issue information",
                         url="https://www.nseindia.com/", retrieved_at=datetime(2026, 10, 13, 18, 0, tzinfo=UTC),
                         captured_by="user:analyst"))
    cand = FieldCandidate(case_id=case.id, field_name="financial.revenue_from_operations",
                          reporting_basis=ReportingBasis.CONSOLIDATED, raw_text="4,690.80", unit_as_printed="₹ million",
                          period_type=PeriodType.FULL_YEAR, period_label="FY25", source_document_id=doc.id,
                          page_index=310, page_label="308", bbox=[1, 2, 3, 4], method=ExtractionMethod.PARSER,
                          dedupe_key="k1", created_by="system:s4_extract")
    cand.value = Decimal("46908000000")
    session.add(cand)
    session.flush()
    field = _revenue(case, doc)
    field.chosen_candidate_id = cand.id
    session.add(field)
    session.add(CalculatedMetric(case_id=case.id, metric="market_cap_post_issue", result=Decimal("8521832200"),
                                 formula="Post-issue shares x Price", excel_formula="=Inputs!B5*Inputs!B6",
                                 inputs=[{"kind": "field", "record_id": str(field.record_id), "version": 1}],
                                 unit="INR", exception_status=MetricExceptionStatus.NONE,
                                 reporting_basis=ReportingBasis.NOT_APPLICABLE, price_basis=PriceBasis.UPPER,
                                 calc_code_version="0.1.0", created_by="system:s6_calculate"))
    session.add(IcNoteSection(case_id=case.id, section_name="Executive summary", order=1, verified_facts=[],
                              calculated_facts=[], narrative="", sources=[], reviewer_status=SectionReviewStatus.DRAFT,
                              created_by="system:s8_generate"))
    session.add(ExceptionRecord(case_id=case.id, type=ExceptionType.CONFLICTING_VALUE, severity=Severity.HIGH,
                                blocking=True, linked_records=[], description="Listing exchanges disagree",
                                created_by="system:s5_validate"))
    session.add(PolicyRule(rules_version="0.1.0-draft", policy_version="UNCONFIRMED", rule_id="R2",
                           description="Post-issue market cap >= INR 2,000 crore", clause="Problem statement, Task 4",
                           input_ref="metric.market_cap_post_issue", operator="gte",
                           threshold={"value": "20000000000", "unit": "INR"}, price_band="both",
                           on_missing="manual_review"))
    session.add(PendingCommitment(issuer="Other IPO Ltd", industry="Defence", amount=Decimal("250000000"),
                                  as_of=datetime(2026, 10, 13, tzinfo=UTC), simulated=True))
    session.commit()
    assert session.scalar(select(FieldCandidate.value_decimal)) == Decimal("46908000000")
    assert session.get(Case, case.id).state == CaseState.DRAFT


def test_timestamps_come_back_timezone_aware_utc(session):
    case = _case(session)
    session.commit()
    session.expire_all()
    got = session.get(Case, case.id)
    assert got.appraisal_as_of == datetime(2026, 10, 14, tzinfo=UTC)
    assert got.created_at.tzinfo is not None


def test_naive_datetime_is_rejected(session):
    session.add(Case(issuer_name="X", ipo_type=IpoType.SME, appraisal_as_of=datetime(2026, 10, 14), created_by="u"))
    with pytest.raises(Exception) as exc:
        session.flush()
    assert "timezone" in str(exc.value).lower()


# --- audit hash chain on stored rows ----------------------------------------------------------------------------


def _append_event(session, prev_hash: str, **kw) -> AuditEvent:
    ev = AuditEvent(prev_hash=prev_hash, timestamp=datetime.now(UTC), **kw)
    ev.hash = event_hash(ev.hash_payload(), prev_hash)
    session.add(ev)
    session.flush()
    return ev


def _chain_rows(session):
    rows = session.scalars(select(AuditEvent).order_by(AuditEvent.seq)).all()
    return [{"payload": r.hash_payload(), "prev_hash": r.prev_hash, "hash": r.hash} for r in rows]


def test_audit_chain_verifies_after_reload_and_detects_tampering(session, engine):
    case = _case(session)
    e1 = _append_event(session, GENESIS, case_id=case.id, actor="user:analyst", action="case.create",
                       record_type="case", record_id=case.id, version=1, after_value={"issuer": "Tonbo"})
    _append_event(session, e1.hash, case_id=case.id, actor="user:reviewer", action="field.correct",
                  record_type="extracted_field", record_id=uuid.uuid4(), version=2,
                  before_value={"value": Decimal("46908000000")}, after_value={"value": Decimal("46910000000")},
                  reason="Typo in parser read; RHP p.308 shows 4,691.00")
    session.commit()
    session.expire_all()
    assert verify_chain(_chain_rows(session)) == (True, None)

    with engine.begin() as conn:  # a DBA edits a row directly, bypassing the ORM guard
        conn.exec_driver_sql("update audit_events set reason = 'nothing to see' where seq = 2")
    session.expire_all()
    assert verify_chain(_chain_rows(session)) == (False, 1)


def test_audit_event_cannot_be_edited_through_the_orm(session):
    case = _case(session)
    ev = _append_event(session, GENESIS, case_id=case.id, actor="system", action="x", record_type="case",
                       record_id=case.id, version=1)
    session.commit()
    ev.reason = "changed"
    with pytest.raises(AppendOnlyError):
        session.flush()
