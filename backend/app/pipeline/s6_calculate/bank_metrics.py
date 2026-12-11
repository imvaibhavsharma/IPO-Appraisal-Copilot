"""
Bank holding after allotment, stop-loss trigger, headroom per limit.

The amount tested is the analyst's assumption for testing headroom, never a recommendation. The stop-loss factor
comes from the policy rules YAML (params_from_policy), never from code. Pending commitments count until released;
an allotted commitment counts only when allotted after the exposure snapshot date (before that it is already in the
utilisation); commitments recorded after the appraisal as-of time are excluded (point-in-time).

Inputs:   exposure snapshot, commitments, amount tested
Outputs:  Calculated Metric Records (through engine.compute); headroom for s7_policy/limits.py
Tests:    headroom subtracts pending commitments (tests/test_calculations.py)
Design:   docs/design.md §7.2, §8.1
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.core.decimal_ctx import D
from app.models.enums import CommitmentStatus
from app.pipeline.s6_calculate.registry import div, metric


@metric("bank_holding_post_allotment")
def bank_holding_post_allotment(existing_shares: Decimal, amount_tested: Decimal, price: Decimal,
                                post_issue_shares: Decimal) -> Decimal:
    return div(existing_shares + div(amount_tested, price), post_issue_shares)


@metric("stop_loss_trigger_price")
def stop_loss_trigger_price(price: Decimal, stop_loss_factor: Decimal) -> Decimal:
    return price * stop_loss_factor


@metric("industry_group_exposure_after")
def industry_group_exposure_after(industry_utilisation: Decimal, industry_pending: Decimal, amount_tested: Decimal,
                                  group_utilisation: Decimal | None = None,
                                  group_pending: Decimal | None = None) -> tuple[Decimal, str]:
    industry = industry_utilisation + industry_pending + amount_tested
    if group_utilisation is None:
        return industry, "industry (issuer has no group exposure)"
    group = group_utilisation + (group_pending or Decimal(0)) + amount_tested
    return (group, "group is binding") if group > industry else (industry, "industry is binding")


def headroom(limit: Decimal, utilisation: Decimal, pending: Decimal, amount_tested: Decimal) -> Decimal:
    """Limit - utilisation as on the snapshot date - pending commitments - amount tested. Negative means a breach."""
    return limit - utilisation - pending - amount_tested


def _counts(c: Any, snapshot_as_on: date, as_of: datetime) -> bool:
    status = CommitmentStatus(c.status)
    if status == CommitmentStatus.RELEASED or c.as_of > as_of:
        return False
    return not (status == CommitmentStatus.ALLOTTED and c.as_of.date() <= snapshot_as_on)


def pending_commitments_total(commitments: Iterable[Any], *, snapshot_as_on: date, as_of: datetime,
                              industry: str | None = None, group: str | None = None,
                              issuer: str | None = None) -> Decimal:
    """Sum of counting commitments for one of industry, group or issuer (case-insensitive name match), or for all
    of them when none is given (annual and capital market exposure limits)."""
    dims = {"industry": industry, "group_name": group, "issuer": issuer}
    chosen = [(attr, v.strip().casefold()) for attr, v in dims.items() if v is not None]
    if len(chosen) > 1:
        raise ValueError("give at most one of industry, group or issuer")

    def selected(c: Any) -> bool:
        return not chosen or (getattr(c, chosen[0][0]) or "").strip().casefold() == chosen[0][1]

    return sum((D(c.amount) for c in commitments if selected(c) and _counts(c, snapshot_as_on, as_of)), Decimal(0))


def params_from_policy(rules: Mapping[str, Any]) -> dict[str, Decimal]:
    """Calculation parameters taken from the policy rules YAML: the stop-loss factor is R7's threshold."""
    for rule in rules.get("rules", []):
        if rule.get("input") == "metric.stop_loss_trigger_price":
            return {"stop_loss_factor": D(rule["threshold"]["value"])}
    raise ValueError("policy rules have no stop-loss rule")
