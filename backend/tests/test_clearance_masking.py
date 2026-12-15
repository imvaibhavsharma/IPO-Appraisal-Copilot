"""The bank's figures are hidden on every screen from a user whose clearance does not cover their document, as on
the Fields page: metrics, rule tests, IC Note sections and exceptions (RecordContext.hidden, the audit trail's rule).
Synthetic figures; the case is the one of tests/test_limits_view.py."""

from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_support import users  # noqa: F401
from tests.test_limits_view import CR, case  # noqa: F401

MASKED = "Restricted (Confidential)"


def _views(engine, case, user):  # noqa: F811
    from app.api.record_views import (RecordContext, calculated_metric, compliance_test, exception_record,
                                      ic_note_section)
    from app.api.serializers import CaseContext
    from app.models.calculated_metric import CalculatedMetric
    from app.models.enums import (ExceptionStatus, ExceptionType, ReportingBasis, RuleStatus, SectionReviewStatus,
                                  Severity)
    from app.models.extracted_field import ExtractedField

    with Session(engine) as s:
        rc = RecordContext(CaseContext(s, case.id), user)
        limit = s.scalars(select(CalculatedMetric).where(CalculatedMetric.metric == "bank_limit_direct_cme")).one()
        held = s.scalars(select(ExtractedField).where(ExtractedField.field_name == "bank.cme_portfolio_tentative")).one()
        test = SimpleNamespace(
            record_id=limit.record_id, version=1, rule_id="R6", rule_description="Industry limit", policy_clause="x",
            policy_version="p", rules_version="r", threshold={"operator": "lte", "value": "5"},
            actual_value={"value": str(100 * CR)}, status=RuleStatus.CONDITIONAL, status_reason="within the limit",
            reviewer_note=None, reporting_basis=ReportingBasis.NOT_APPLICABLE, deviation_reference=None,
            deviation_approved_by=None, created_at=None,
            inputs_used=[{"key": "bank_limit_direct_cme", "kind": "metric", "price_basis": "None",
                          "value": str(100 * CR)}])
        section = SimpleNamespace(
            record_id=held.record_id, version=1, order=1, section_name="Capital market exposure", narrative=None,
            reviewer_status=SectionReviewStatus.DRAFT, locked=False, approved_by=None, approved_at=None,
            approved_record_versions=None,
            verified_facts=[{"record_id": str(held.record_id), "version": 1}],
            calculated_facts=[{"record_id": str(limit.record_id), "version": 1}])
        exc = SimpleNamespace(
            record_id=limit.record_id, version=1, type=ExceptionType.CONFLICTING_VALUE, severity=Severity.MEDIUM,
            blocking=False, clear_before_final=False, status=ExceptionStatus.OPEN, resolution=None,
            description=f"the bank's figures differ: {100 * CR} and {70 * CR}", rationale=None, resolved_by=None,
            resolved_at=None, created_at=None,
            linked_records=[{"record_type": "field", "record_id": str(held.record_id), "version": 1}])
        untraced = SimpleNamespace(**{**vars(exc), "description": "issuer.industry not found", "linked_records": []})
        return {"metric": calculated_metric(limit, rc), "test": compliance_test(test, rc, None),
                "section": ic_note_section(section, rc, str), "exception": exception_record(exc, rc, str),
                "untraced": exception_record(untraced, rc, str)}


def test_an_internal_user_sees_statuses_and_never_the_bank_figures(engine, case, users):  # noqa: F811
    v = _views(engine, case, users.analyst)
    assert (v["metric"]["result"], v["metric"]["display_value"]) == (None, MASKED)
    assert v["test"]["status"] == "Conditional" and v["test"]["actual_value"] == {"value": MASKED}
    assert v["test"]["inputs_used"][0]["value"] is None
    assert [f["display_value"] for f in v["section"]["verified_facts"] + v["section"]["calculated_facts"]] == [MASKED] * 2
    assert v["exception"]["description"] == MASKED and v["exception"]["severity"] == "Medium"
    assert v["untraced"]["description"] == "issuer.industry not found"       # nothing of the bank's in it
    assert str(100 * CR) not in repr(v) and str(70 * CR) not in repr(v)


def test_a_cleared_user_sees_the_figures(engine, case, users):  # noqa: F811
    v = _views(engine, case, users.reviewer)
    assert Decimal(v["metric"]["result"]) == 100 * CR
    assert v["test"]["actual_value"] == {"value": str(100 * CR)}
    assert MASKED not in repr(v)
