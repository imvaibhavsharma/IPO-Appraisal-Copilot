"""
Policy checks: the case's compliance tests with the conclusion, the amount tested, and a recorded deviation.

- GET /cases/{id}/policy-checks: the latest Compliance Test Record of each rule, the amount tested, and the
  conclusion from pipeline/s7_policy/conclusion.conclude (never decided here).
- PUT /cases/{id}/amount-tested (Analyst, with a reason): sets Case.amount_tested (the analyst's assumption for
  headroom; not a recommendation), audits it, re-runs stages 6-7 (calculate_case with the amount, evaluate_case)
  and returns the re-evaluated policy checks.
- POST /cases/{id}/policy-version/confirm (Reviewer, not the case's maker; version label, optional date, reason):
  records the reviewer's confirmation of the policy version (s7_policy/confirmation.py) for the case's exact rule
  set, audited; it lifts the unconfirmed-policy cap on the conclusion and nothing else.
- POST /cases/{id}/policy-checks/{rule_id}/deviation (IC member, with a note): records the deviation reference
  and who approved it on a new version of a Fail test. The status stays Fail; the conclusion shows "Eligible only
  under approved deviation". evaluate_case carries the deviation into later versions.

- `limits`: the IC Note's limits tables with headroom at the amount tested (limits_view.py), read from the latest
  records; bank figures above the user's clearance are hidden. The conclusion is drawn from the stored rule tests.

Not here yet (question to the pipeline owner, 13 Dec 2026):
- POST .../override (Reviewer): evaluate_case would replace an overridden status on the next run (nothing marks a
  status as set by a reviewer), so it waits for that.

Inputs:   HTTP requests, DB session
Outputs:  PolicyChecks; ComplianceTest
Tests:    tests/test_api_writes.py (amount tested re-evaluates, deviation keeps Fail and changes the conclusion)
Design:   docs/design.md §8 (rules, conclusion), §10.1
Status:   in progress (see docs/file-ownership.md)
"""

from decimal import InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api import deps, writes
from app.api.case_view import AMOUNT_NOTE, CaseReader, amount_tested, conclusion_of, rules_for
from app.api.errors import not_found, validation_error
from app.api.limits_view import limit_rows
from app.api.record_views import RecordContext, compliance_test
from app.api.serializers import CaseContext, actor_display, dec, latest_versions, users_by_id
from app.core.audit_chain import append_event
from app.core.decimal_ctx import D
from app.models.case import Case
from app.models.compliance_test import ComplianceTest
from app.models.enums import Role, RuleStatus
from app.models.user import User
from app.pipeline.s8_generate.stamping import SIMULATED

router = APIRouter()
Analyst = Annotated[User, Depends(deps.require_role(Role.ANALYST))]
IcMember = Annotated[User, Depends(deps.require_role(Role.IC_MEMBER))]
Reviewer = Annotated[User, Depends(deps.require_role(Role.REVIEWER))]
SIMULATED_LABEL = SIMULATED


def _test_json(t: ComplianceTest, rc: RecordContext, users: dict, ruleset: Any) -> dict:
    rules = {r.id: r for r in ruleset.rules}
    out = compliance_test(t, rc, rules.get(t.rule_id))
    if t.deviation_approved_by:
        out["deviation_approved_by"] = actor_display(t.deviation_approved_by, users)[0]
    return out


def policy_checks(db: Session, case: Case, user: User) -> dict:
    from app.pipeline.s7_policy.confirmation import confirmation, is_confirmed

    rules = rules_for(case)
    users = users_by_id(db)
    ctx = CaseContext(db, case.id)
    rc = RecordContext(ctx, user)
    tests = sorted(latest_versions(db, ComplianceTest, case.id), key=lambda t: t.rule_id)
    items = [_test_json(t, rc, users, rules) for t in tests]
    simulated = any(i["simulated"] for i in items)
    c = conclusion_of(db, case)
    return {"case_id": str(case.id), "rules_version": rules.rules_version, "policy_version": rules.policy_version,
            "policy_confirmed": is_confirmed(db, case.id, rules),
            "policy_confirmation": _confirmation_json(confirmation(db, case.id, rules), users),
            "simulated": simulated,
            "simulated_label": SIMULATED_LABEL if simulated else None,
            "amount_tested": amount_tested(db, case, users), "rules": items,
            "limits": limit_rows(db, case, ctx, user, rules),
            "conclusion": {"text": c.text, "failing": list(c.failing), "failing_clauses": list(c.failing_clauses),
                           "deviations": list(c.deviations), "manual_review": list(c.manual_review),
                           "conditions": list(c.conditions), "reasons": list(c.reasons)}}


def _confirmation_json(c: dict | None, users: dict) -> dict | None:
    if c is None:
        return None
    return {"version_label": c.get("version_label"), "effective_date": c.get("effective_date"),
            "confirmed_by": actor_display(c["confirmed_by"], users)[0], "reason": c.get("reason"),
            "rules_version": c.get("rules_version"), "policy_version": c.get("policy_version"),
            "fingerprint": c.get("fingerprint"), "seq": c.get("seq"), "applies": c["applies"]}


@router.get("/cases/{case_id}/policy-checks")
def get_policy_checks(case: CaseReader, db: deps.DB, user: deps.CurrentUser) -> dict:
    return policy_checks(db, case, user)


class AmountTested(BaseModel):
    amount: str
    reason: str | None = None


@router.put("/cases/{case_id}/amount-tested")
def set_amount_tested(case_id: str, body: AmountTested, user: Analyst, db: deps.DB) -> dict:
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    reason = deps.require_reason(body.reason)
    try:
        amount = D(body.amount.strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        raise validation_error(f"Not an amount in INR: {body.amount!r}", field="amount") from None
    if not amount.is_finite() or amount <= 0:
        raise validation_error("The amount tested is a positive amount in INR", field="amount")
    before = case.amount_tested
    case.amount_tested = amount
    actor = deps.actor_of(user)
    append_event(db, actor=actor, action="case.amount_tested", record_type="case", record_id=case.id,
                 case_id=case.id, reason=reason, before_value={"amount_tested": dec(before)},
                 after_value={"amount_tested": dec(amount),
                              "note": AMOUNT_NOTE})
    writes.rerun_downstream(db, case, actor)
    db.commit()
    return policy_checks(db, case, user)


class PolicyVersion(BaseModel):
    version_label: str | None = None
    effective_date: str | None = None
    reason: str | None = None


@router.post("/cases/{case_id}/policy-version/confirm")
def confirm_policy_version(case_id: str, body: PolicyVersion, user: Reviewer, db: deps.DB) -> dict:
    from datetime import date

    from app.pipeline.s7_policy.confirmation import ACTION, fingerprint

    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    reason = deps.require_reason(body.reason)
    label = deps.require_reason(body.version_label, "version_label")
    if body.effective_date:
        try:
            date.fromisoformat(body.effective_date)
        except ValueError:
            raise validation_error("effective_date is an ISO date (YYYY-MM-DD)", field="effective_date") from None
    deps.ensure_not_maker(user, case.created_by, "this case")
    rules = rules_for(case)
    append_event(db, actor=deps.actor_of(user), action=ACTION, record_type="case", record_id=case.id,
                 case_id=case.id, reason=reason,
                 before_value={"policy_version": rules.policy_version},
                 after_value={"version_label": label, "effective_date": body.effective_date,
                              "rules_version": rules.rules_version, "policy_version": rules.policy_version,
                              "fingerprint": fingerprint(rules)})
    db.commit()
    return policy_checks(db, case, user)


class Deviation(BaseModel):
    base_version: int
    deviation_reference: str | None = None
    reviewer_note: str | None = None


@router.post("/cases/{case_id}/policy-checks/{rule_id}/deviation")
def record_deviation(case_id: str, rule_id: str, body: Deviation, user: IcMember, db: deps.DB) -> dict:
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    t = next((x for x in latest_versions(db, ComplianceTest, case.id) if x.rule_id == rule_id), None)
    if t is None:
        raise not_found("Policy check", rule_id)
    deps.check_base_version(t.version, body.base_version)
    note = deps.require_reason(body.reviewer_note, "reviewer_note")
    ref = deps.require_reason(body.deviation_reference, "deviation_reference")
    if t.status != RuleStatus.FAIL:
        raise validation_error(f"A deviation is recorded against a Fail; {rule_id} is {t.status.value}",
                               field="rule_id", status=t.status.value)
    deps.ensure_not_maker(user, case.created_by, "this case")
    actor = deps.actor_of(user)
    row = writes.new_version(t, actor, deviation_reference=ref, deviation_approved_by=actor, reviewer_note=note)
    db.add(row)
    db.flush()
    append_event(db, actor=actor, action="policy.deviation_recorded", record_type="compliance_test",
                 record_id=t.record_id, version=row.version, case_id=case.id, reason=note,
                 before_value={"deviation_reference": t.deviation_reference},
                 after_value={"rule_id": rule_id, "status": row.status.value, "deviation_reference": ref})
    db.commit()
    return _test_json(row, RecordContext(CaseContext(db, case.id), user), users_by_id(db), rules_for(case))
