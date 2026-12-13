"""
Issue and valuation metrics at both price-band ends: shares, market cap, P/E, EV/EBITDA, P/B, free float.

Pure Decimal functions; the engine runs the price-dependent ones once per band. For an offer for sale only (Tonbo)
the fresh issue amount is Not applicable, counted as zero by the catalogue's na_as_zero rule, so share counts are
not price-dependent.

Inputs:   resolved fields, price band
Outputs:  Calculated Metric Records per price basis (through engine.compute)
Tests:    Tonbo market cap at ₹665 and ₹700 (tests/test_calculations.py)
Design:   docs/design.md §7.2
Status:   done (see docs/file-ownership.md)
"""

from decimal import ROUND_FLOOR, Decimal
from typing import Any

from app.core.decimal_ctx import D
from app.models.enums import MetricExceptionStatus
from app.pipeline.s6_calculate.registry import NotMeaningful, div, metric


@metric("fresh_issue_shares")
def fresh_issue_shares(fresh_amount: Decimal, price: Decimal | None = None) -> Decimal:
    if fresh_amount == 0:
        return Decimal(0)
    if price is None:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "price needed for a fresh issue")
    return div(fresh_amount, price)


@metric("qib_portion_max")
def qib_portion_max(offer: Decimal, employee: Decimal, kind: str, share: str) -> Decimal:
    """The most the QIB portion can be: share (50%) of the Net Offer (offer less the employee reservation), rounded
    down. Offer for sale only: a fresh issue's share count depends on the price."""
    if str(kind).strip().casefold() != "ofs":
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "QIB portion derived only for an offer for sale")
    return ((offer - employee) * D(share)).to_integral_value(rounding=ROUND_FLOOR)


@metric("promoter_pre_pct_computed")
def promoter_pre_pct_computed(held: Decimal, total: Decimal, printed: Decimal, tolerance: str) -> tuple[Decimal, str]:
    """Promoter and promoter group pre-offer shares / pre-offer shares, a cross-check of the printed percentage
    (which stays the value). The printed total sums rounded row percentages, so it may differ by up to tolerance;
    beyond it the two are in conflict and a reviewer picks (never silently)."""
    from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT

    pct = div(held, total)
    if abs(pct - printed) > D(tolerance):
        raise NotMeaningful(MetricExceptionStatus.CONFLICT_IN_INPUT,
                            f"{DERIVED_CONFLICT}: shareholding.promoter_pre_pct {printed} against computed "
                            f"{pct.quantize(D('0.0001'))} (shares), beyond rounding of summed percentages")
    return pct, "cross-check of the printed value (kept): within rounding of summed percentages"


@metric("post_issue_shares")
def post_issue_shares(pre_issue_shares: Decimal, fresh_shares: Decimal) -> Decimal:
    return pre_issue_shares + fresh_shares


@metric("issue_size")
def issue_size(fresh_amount: Decimal, ofs_shares: Decimal, price: Decimal) -> Decimal:
    return fresh_amount + ofs_shares * price


@metric("market_cap_post_issue")
def market_cap_post_issue(post_issue_shares: Decimal, price: Decimal) -> Decimal:
    return post_issue_shares * price


@metric("post_issue_net_worth")
def post_issue_net_worth(net_worth: Decimal, fresh_amount: Decimal, fresh_expenses: Decimal) -> Decimal:
    return net_worth + fresh_amount - fresh_expenses


@metric("pe")
def pe(eps: Decimal, price: Decimal) -> Decimal:
    return div(price, eps)


@metric("ev_ebitda")
def ev_ebitda(ebitda: Decimal, market_cap: Decimal, borrowings: Decimal, cash: Decimal,
              fresh_amount: Decimal) -> Decimal:
    return div(market_cap + borrowings - cash - fresh_amount, ebitda)


@metric("pb")
def pb(post_net_worth: Decimal, market_cap: Decimal) -> Decimal:
    return div(market_cap, post_net_worth)


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _peer_median(peers: list[dict[str, Any]]) -> tuple[Decimal, str]:
    """Median P/E of the peers with a meaningful one; the note lists those excluded as NM and names a peer reported
    on a basis other than the rest (a standalone peer among consolidated ones)."""
    usable, excluded = [], []
    for peer in peers:
        value = peer.get("pe")
        value = None if value is None else D(value)
        (usable if value is not None and value > 0 else excluded).append((peer.get("name", "?"), value))
    if not usable:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "no peer with a meaningful P/E")
    note = f"Peer median P/E over {len(usable)} peers"
    if excluded:
        note += "; excluded as NM: " + ", ".join(str(name) for name, _ in excluded)
    standalone = [str(p.get("name", "?")) for p in peers if str(p.get("basis", "")).casefold() == "standalone"]
    if standalone and len(standalone) < len(peers):
        note += "; reported on a standalone basis (the others consolidated): " + ", ".join(standalone)
    return _median([v for _, v in usable]), note


@metric("peer_median_pe")
def peer_median_pe(peers: list[dict[str, Any]]) -> tuple[Decimal, str]:
    return _peer_median(peers)


@metric("pe_premium_to_peer_median")
def pe_premium_to_peer_median(pe: Decimal, peers: list[dict[str, Any]]) -> tuple[Decimal, str]:
    median, note = _peer_median(peers)
    return div(pe, median) - 1, note


@metric("free_float_post_issue")
def free_float_post_issue(promoter_shares: Decimal, post_issue_shares: Decimal) -> Decimal:
    return 1 - div(promoter_shares, post_issue_shares)
