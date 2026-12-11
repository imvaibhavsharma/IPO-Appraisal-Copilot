"""
Issuer, annual, industry/group and CME limits with headroom and binding limit.

Each limit shows limit, utilisation as on the exposure snapshot date, pending commitments (from the ledger, see
bank_metrics.pending_commitments_total), amount tested, headroom and clause. Headroom below zero is Fail; otherwise
every row is Conditional because exposure data is dated. A snapshot older than the configured age, or dated after
the appraisal as-of time, or a missing limit or utilisation gives Manual review. The smallest headroom is named as
the binding limit. The amount tested is an assumption, not a recommendation.

Inputs:   exposure snapshot, commitments, amount tested
Outputs:  limit rows (always Conditional unless breached or uncertain)
Tests:    stale exposure → Manual review (tests/test_policy.py)
Design:   docs/design.md §8.1
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from app.config import settings
from app.models.enums import RuleStatus
from app.pipeline.s6_calculate.bank_metrics import headroom


@dataclass(frozen=True)
class LimitInput:
    name: str                               # "Issuer limit", "Annual limit", "Industry limit", ...
    clause: str
    limit: Decimal | None
    utilisation: Decimal | None             # as on the exposure snapshot date
    pending: Decimal = Decimal(0)           # pending commitments not yet in the snapshot


@dataclass(frozen=True)
class LimitRow:
    name: str
    clause: str
    limit: Decimal | None
    utilisation: Decimal | None
    pending: Decimal
    amount_tested: Decimal
    headroom: Decimal | None
    status: RuleStatus
    status_reason: str
    snapshot_as_on: date
    binding: bool = False
    deviation_reference: str | None = None
    deviation_approved_by: str | None = None

    @property
    def rule_id(self) -> str:
        return f"LIMIT: {self.name}"

    @property
    def policy_clause(self) -> str:
        return self.clause


def evaluate_limits(limits: Iterable[LimitInput], amount_tested: Decimal, *, snapshot_as_on: date,
                    as_of: datetime | date, max_age_days: int | None = None) -> list[LimitRow]:
    as_of_date = as_of.date() if isinstance(as_of, datetime) else as_of
    max_age = settings.exposure_max_age_days if max_age_days is None else max_age_days
    if snapshot_as_on > as_of_date:
        snapshot_problem = f"exposure snapshot dated {snapshot_as_on} is after the appraisal as-of time"
    elif (as_of_date - snapshot_as_on).days > max_age:
        snapshot_problem = f"exposure snapshot dated {snapshot_as_on} is older than {max_age} days"
    else:
        snapshot_problem = None

    rows = []
    for lim in limits:
        if lim.limit is None or lim.utilisation is None:
            room, status, reason = None, RuleStatus.MANUAL_REVIEW, "limit or utilisation missing from the exposure data"
        else:
            room = headroom(lim.limit, lim.utilisation, lim.pending, amount_tested)
            if snapshot_problem:
                status, reason = RuleStatus.MANUAL_REVIEW, snapshot_problem
            elif room < 0:
                status, reason = RuleStatus.FAIL, "headroom is negative at the amount tested"
            else:
                status, reason = RuleStatus.CONDITIONAL, f"exposure data as on {snapshot_as_on}; headroom is indicative"
        rows.append(LimitRow(lim.name, lim.clause, lim.limit, lim.utilisation, lim.pending, amount_tested, room,
                             status, reason, snapshot_as_on))

    known = [r for r in rows if r.headroom is not None]
    if known:
        tightest = min(known, key=lambda r: r.headroom)
        rows = [replace(r, binding=r is tightest) for r in rows]
    return rows
