"""
Overall eligibility statement from rule statuses and deviations. Never a recommendation.

Order (design §8.2): any Fail without an approved deviation → Not eligible under policy; any Fail, all with approved
deviations → Eligible only under approved deviation; any Manual review, an unconfirmed policy version or a redacted
clause → Manual review required; otherwise Eligible subject to conditions. There is no plain "Eligible": with no
Conditional item (R7 is always one) the result is Manual review required. A deviation counts only when it has both
a reference and an approver. Limit rows count like rules.

Inputs:   Compliance Test Records (RuleResult, LimitRow), deviations, policy confirmation
Outputs:  one of four conclusion strings, with the items behind it
Tests:    best case is 'Eligible subject to conditions' (tests/test_policy.py)
Design:   docs/design.md §8.2
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.models.enums import RuleStatus

NOT_ELIGIBLE = "Not eligible under policy"
UNDER_DEVIATION = "Eligible only under approved deviation"
MANUAL_REVIEW = "Manual review required"
ELIGIBLE_WITH_CONDITIONS = "Eligible subject to conditions"
CONCLUSIONS = (NOT_ELIGIBLE, UNDER_DEVIATION, MANUAL_REVIEW, ELIGIBLE_WITH_CONDITIONS)


@dataclass(frozen=True)
class Conclusion:
    text: str
    failing: tuple[str, ...] = ()           # rule IDs failing without an approved deviation
    failing_clauses: tuple[str, ...] = ()
    deviations: tuple[str, ...] = ()        # deviation references behind "Eligible only under approved deviation"
    manual_review: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()        # Conditional items, listed with "Eligible subject to conditions"
    reasons: tuple[str, ...] = ()


def _approved(test: Any) -> bool:
    return bool(getattr(test, "deviation_reference", None)) and bool(getattr(test, "deviation_approved_by", None))


def conclude(tests: Iterable[Any], *, policy_confirmed: bool, redacted_clause: bool = False) -> Conclusion:
    tests = list(tests)
    status = {t.rule_id: RuleStatus(t.status) for t in tests}
    fails = [t for t in tests if status[t.rule_id] == RuleStatus.FAIL]
    open_fails = [t for t in fails if not _approved(t)]
    manual = tuple(t.rule_id for t in tests if status[t.rule_id] == RuleStatus.MANUAL_REVIEW)
    conditions = tuple(t.rule_id for t in tests if status[t.rule_id] == RuleStatus.CONDITIONAL)

    if open_fails:
        return Conclusion(NOT_ELIGIBLE, failing=tuple(t.rule_id for t in open_fails),
                          failing_clauses=tuple(t.policy_clause for t in open_fails), manual_review=manual,
                          conditions=conditions)
    if fails:
        return Conclusion(UNDER_DEVIATION, deviations=tuple(t.deviation_reference for t in fails),
                          manual_review=manual, conditions=conditions)
    reasons = []
    if manual:
        reasons.append("rules at Manual review: " + ", ".join(manual))
    if not policy_confirmed:
        reasons.append("policy version unconfirmed")
    if redacted_clause:
        reasons.append("a policy clause is redacted")
    if not tests:
        reasons.append("no rule has been evaluated")
    elif not conditions:
        reasons.append("no Conditional item: the R7 monitoring condition is missing")
    if reasons:
        return Conclusion(MANUAL_REVIEW, manual_review=manual, conditions=conditions, reasons=tuple(reasons))
    return Conclusion(ELIGIBLE_WITH_CONDITIONS, conditions=conditions)
