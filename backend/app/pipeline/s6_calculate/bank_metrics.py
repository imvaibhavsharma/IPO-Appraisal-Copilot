"""
Bank holding after allotment, stop-loss trigger, headroom per limit; the application and allotment model of the
bank's IPO working (decision 14 Dec 2026).
- The amount tested is the reviewer's application amount (an input with a reason, never a recommendation).
  Allotment scenarios divide it by an assumed oversubscription (25x, 50x, 75x, 100x: catalogue constants, as the
  bank's working); the lowest scenario (25x) is the expected allotment R5 and R6 test. Share counts are rounded down
  to whole lots only where the working does (the maximum application and the expected allotment).
- The holding limit (R5's threshold) and the stop-loss factor (R7's) come from the policy rules YAML.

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

SCENARIOS = ("25x", "50x", "75x", "100x")


def lots_down(shares: Decimal, lot_size: Decimal) -> Decimal:
    """Whole lots only, rounded down: ROUNDDOWN(shares / lot, 0) x lot."""
    return (div(shares, lot_size) // 1) * lot_size


# --- the bank's own limits (decision 15 Dec 2026): percentage from the policy overlay x the bank figure ---------
@metric("bank_limit_direct_cme")
def bank_limit_direct_cme(base: Decimal, direct_cme_pct: Decimal) -> Decimal:
    return base * direct_cme_pct


@metric("bank_limit_total_cme")
def bank_limit_total_cme(base: Decimal, total_cme_pct: Decimal) -> Decimal:
    return base * total_cme_pct


@metric("bank_limit_single_ipo")
def bank_limit_single_ipo(base: Decimal, single_ipo_pct: Decimal) -> Decimal:
    return base * single_ipo_pct


@metric("bank_limit_mainboard_ipo")
def bank_limit_mainboard_ipo(base: Decimal, mainboard_ipo_pct: Decimal) -> Decimal:
    return base * mainboard_ipo_pct


@metric("bank_limit_sme_ipo")
def bank_limit_sme_ipo(base: Decimal, sme_ipo_pct: Decimal) -> Decimal:
    return base * sme_ipo_pct


@metric("bank_limit_single_borrower")
def bank_limit_single_borrower(base: Decimal, single_borrower_pct: Decimal) -> Decimal:
    return base * single_borrower_pct


@metric("bank_limit_group_borrower")
def bank_limit_group_borrower(base: Decimal, group_borrower_pct: Decimal) -> Decimal:
    return base * group_borrower_pct


@metric("bank_available_direct_cme", "bank_available_total_cme", "bank_available_mainboard_ipo",
        "bank_available_sme_ipo")
def bank_available(limit: Decimal, current: Decimal) -> Decimal:
    """Limit less the current exposure the bank states for it (negative: the limit is exceeded)."""
    return limit - current


@metric("bank_net_worth_implied")
def bank_net_worth_implied(exposure: Decimal, pct_of_net_worth: Decimal) -> Decimal:
    """The net worth the CME deck implies: its exposure over its own utilisation (% of net worth)."""
    return div(exposure, pct_of_net_worth)


@metric("bank_holding_post_allotment")
def bank_holding_post_allotment(existing_shares: Decimal, allotted_shares: Decimal,
                                post_issue_shares: Decimal) -> Decimal:
    """R5: existing holding plus the expected allotment (lowest scenario, whole lots) over post-issue shares."""
    return div(existing_shares + allotted_shares, post_issue_shares)


@metric("stop_loss_trigger_price")
def stop_loss_trigger_price(price: Decimal, stop_loss_factor: Decimal) -> Decimal:
    return price * stop_loss_factor


@metric("stop_loss_per_share")
def stop_loss_per_share(price: Decimal, stop_loss_factor: Decimal) -> Decimal:
    """The loss per share at which the stop-loss triggers: price x (1 - factor); 5% of ₹700 is ₹35."""
    return price * (1 - stop_loss_factor)


@metric("application_shares")
def application_shares(amount_tested: Decimal, price: Decimal) -> Decimal:
    return div(amount_tested, price)


@metric("application_pct_post_issue")
def application_pct_post_issue(shares: Decimal, post_issue_shares: Decimal) -> Decimal:
    return div(shares, post_issue_shares)


@metric("max_application_shares_lot")
def max_application_shares_lot(amount_tested: Decimal, price: Decimal, lot_size: Decimal) -> Decimal:
    """The most shares the application buys in whole lots (the proposal's prefilled parameter, not a decision)."""
    return lots_down(div(amount_tested, price), lot_size)


@metric(*(f"allotment_amount_{s}" for s in SCENARIOS))
def allotment_amount(amount_tested: Decimal, times: str) -> Decimal:
    return div(amount_tested, D(times))


@metric(*(f"allotment_shares_{s}" for s in SCENARIOS))
def allotment_shares(amount: Decimal, price: Decimal) -> Decimal:
    return div(amount, price)


@metric(*(f"allotment_pct_post_{s}" for s in SCENARIOS))
def allotment_pct_post(shares: Decimal, post_issue_shares: Decimal) -> Decimal:
    return div(shares, post_issue_shares)


@metric("allotment_shares_lot_25x")
def allotment_shares_lot(shares: Decimal, lot_size: Decimal) -> Decimal:
    return lots_down(shares, lot_size)


@metric("allotment_fv_25x")
def allotment_fv(shares: Decimal, face_value: Decimal) -> Decimal:
    return shares * face_value


@metric("max_holding_shares")
def max_holding_shares(post_issue_shares: Decimal, holding_limit: Decimal) -> Decimal:
    """The most shares the holding limit (R5's threshold, 1%) allows, rounded down to whole shares."""
    return (post_issue_shares * holding_limit) // 1


@metric("max_holding_fv_amount")
def max_holding_fv_amount(shares: Decimal, face_value: Decimal) -> Decimal:
    return shares * face_value


@metric("statutory_cap_issuer_fv")
def statutory_cap_issuer_fv(share_capital: Decimal, cap: str) -> Decimal:
    """30% of the issuer's post-issue paid-up capital: the statutory shareholding cap, at face value."""
    return share_capital * D(cap)


@metric("industry_group_exposure_after")
def industry_group_exposure_after(industry_utilisation: Decimal, industry_pending: Decimal, allotment: Decimal,
                                  group_utilisation: Decimal | None = None,
                                  group_pending: Decimal | None = None) -> tuple[Decimal, str]:
    """R6 "in terms of allotment": existing allotments and pending commitments plus the expected allotment."""
    industry = industry_utilisation + industry_pending + allotment
    if group_utilisation is None:
        return industry, "industry (issuer has no group exposure)"
    group = group_utilisation + (group_pending or Decimal(0)) + allotment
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


def params_from_ruleset(rules: Any) -> dict[str, Decimal]:
    """As params_from_policy, from a loaded RuleSet (the committed rules merged with the bank's overlay and the
    case's board type: an SME holding limit reaches the metrics too)."""
    out = params_from_policy({"rules": [{"input": r.input, "threshold": dict(r.threshold)} for r in rules.rules]})
    return {**out, **{name: value for name, value, _ in getattr(rules, "bank_limits", ())}}


def params_from_policy(rules: Mapping[str, Any]) -> dict[str, Decimal]:
    """Calculation parameters taken from the policy rules YAML: the stop-loss factor is R7's threshold, the holding
    limit R5's."""
    wanted = {"metric.stop_loss_trigger_price": "stop_loss_factor", "metric.bank_holding_post_allotment": "holding_limit"}
    out = {wanted[r["input"]]: D(r["threshold"]["value"]) for r in rules.get("rules", []) if r.get("input") in wanted}
    if missing := set(wanted.values()) - set(out):
        raise ValueError(f"policy rules give no {sorted(missing)}")
    return out
