"""
Issue and valuation metrics at both price-band ends: shares, market cap, P/E, EV/EBITDA, P/B, free float.

Pure Decimal functions; the engine runs the price-dependent ones once per band. For an offer for sale only (Tonbo)
the fresh issue amount is Not applicable, counted as zero by the catalogue's na_as_zero rule, so share counts are
not price-dependent. An offer document states each part of the offer as a number of shares or as an amount in
rupees: the other form follows from the price, at each band, and is never used where the document prints it.

Inputs:   resolved fields, price band
Outputs:  Calculated Metric Records per price basis (through engine.compute)
Tests:    Tonbo market cap at ₹665 and ₹700 (tests/test_calculations.py)
Design:   docs/design.md §7.2
Status:   done (see docs/file-ownership.md)
"""

from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from app.core.decimal_ctx import D
from app.models.enums import MetricExceptionStatus
from app.pipeline.s6_calculate.registry import NotMeaningful, div, metric


def _price(price: Decimal | None) -> Decimal:
    if price is None:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "price needed for a fresh issue")
    return price


def _only_if_not_printed(printed: Decimal | None, what: str) -> None:
    if printed is not None:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, f"not derived: the offer document prints {what}")


@metric("fresh_issue_shares")
def fresh_issue_shares(fresh_amount: Decimal | None = None, price: Decimal | None = None,
                       printed: Decimal | None = None) -> Decimal:
    """The fresh issue's number of shares as printed, else its amount / price."""
    if printed is not None:
        return printed
    if fresh_amount is None:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED,
                            "missing input issue.fresh_issue_amount or issue.fresh_issue_shares")
    return Decimal(0) if fresh_amount == 0 else div(fresh_amount, _price(price))


@metric("fresh_issue_amount_derived")
def fresh_issue_amount_derived(fresh_shares: Decimal, price: Decimal | None = None,
                               printed: Decimal | None = None) -> Decimal:
    """Fresh issue shares x price, for an offer document that states the fresh issue only as a number of shares."""
    _only_if_not_printed(printed, "the fresh issue amount")
    return fresh_shares * _price(price)


@metric("ofs_shares_derived", "promoter_ofs_shares_derived", "shareholder_reservation_shares_derived")
def shares_of_amount(amount: Decimal, price: Decimal, printed: Decimal | None = None) -> Decimal:
    """Amount / price, for a part of the offer stated only as an amount ("aggregating up to ₹12,000 million")."""
    _only_if_not_printed(printed, "the number of shares")
    return div(amount, price)


@metric("employee_reservation_shares_derived")
def employee_reservation_shares_derived(amount: Decimal, price: Decimal, discount: Decimal | None = None,
                                        printed: Decimal | None = None) -> Decimal:
    """Amount / the price employees pay (net of the employee discount, where one is printed)."""
    _only_if_not_printed(printed, "the number of shares")
    return div(amount, price - (discount or Decimal(0)))


@metric("qib_portion_max")
def qib_portion_max(ofs: Decimal, fresh: Decimal, employee: Decimal, shareholder: Decimal, retail_pct: Decimal,
                    nib_pct: Decimal) -> Decimal:
    """The QIB portion: the Net Offer (the whole offer less the shares reserved for employees and shareholders) less
    the retail and non-institutional portions, each rounded up (the bank's working)."""
    net = _net_offer(ofs, fresh, employee, shareholder)
    return net - _at_least(net, retail_pct) - _at_least(net, nib_pct)


def _net_offer(ofs: Decimal, fresh: Decimal, employee: Decimal, shareholder: Decimal) -> Decimal:
    """The offer less the shares reserved. Reservations as large as the offer are a misread input, never a portion."""
    net = ofs + fresh - employee - shareholder
    if net <= 0:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "the shares reserved are not less than the whole offer: "
                                                               "check the offer and the reservations")
    return net


def _at_least(net: Decimal, pct: Decimal) -> Decimal:
    """A "not less than" portion in whole shares: rounded up."""
    return (net * pct).to_integral_value(rounding=ROUND_CEILING)


@metric("retail_portion_shares", "nib_portion_shares")
def minimum_portion_shares(ofs: Decimal, fresh: Decimal, employee: Decimal, shareholder: Decimal,
                           pct: Decimal) -> Decimal:
    return _at_least(_net_offer(ofs, fresh, employee, shareholder), pct)


@metric("nib1_shares")
def nib1_shares(nib: Decimal) -> Decimal:
    return (nib / 3).to_integral_value(rounding=ROUND_FLOOR)


@metric("nib2_shares")
def nib2_shares(nib: Decimal) -> Decimal:
    return nib - (nib / 3).to_integral_value(rounding=ROUND_FLOOR)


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
    return pct, "cross-check of the printed value: within rounding of summed percentages"


@metric("post_issue_shares")
def post_issue_shares(pre_issue_shares: Decimal, fresh_shares: Decimal) -> Decimal:
    return pre_issue_shares + fresh_shares


@metric("issue_size")
def issue_size(fresh_amount: Decimal, ofs_shares: Decimal, price: Decimal, employee_shares: Decimal | None = None,
               discount: Decimal | None = None, ofs_amount: Decimal | None = None) -> tuple[Decimal, str]:
    """Fresh issue + OFS shares x price (the OFS amount itself where the document states one), net of the employee
    discount on the employee reservation (decision 14 Dec 2026: as the price band ad and the bank's working). With
    no discount or reservation printed, the gross size, and the note says so (never a guessed discount)."""
    gross = fresh_amount + (ofs_amount if ofs_amount is not None else ofs_shares * price)
    if employee_shares is None or discount is None:
        return gross, "no employee discount printed: gross offer size"
    return gross - employee_shares * discount, "net of the employee discount on the employee reservation"


@metric("employee_discount_amount")
def employee_discount_amount(employee_shares: Decimal, discount: Decimal) -> Decimal:
    return employee_shares * discount


@metric("market_cap_post_issue")
def market_cap_post_issue(post_issue_shares: Decimal, price: Decimal) -> Decimal:
    return post_issue_shares * price


@metric("post_issue_net_worth")
def post_issue_net_worth(net_worth: Decimal, fresh_amount: Decimal,
                         fresh_expenses: Decimal | None = None) -> tuple[Decimal, str | None]:
    """Net worth + fresh issue - its expenses. An RHP prints the expenses as [●]: without them the note says so."""
    if fresh_expenses is None:
        return net_worth + fresh_amount, "before the fresh issue expenses, which are not printed"
    return net_worth + fresh_amount - fresh_expenses, None


@metric("eps_annualised")
def eps_annualised(pat: Decimal, shares: Decimal) -> Decimal:
    """Latest full-year PAT (12 months, so annualised as is) / post-issue shares: the bank's method (decision
    14 Dec 2026). The RHP's diluted EPS stays a cited field; the printed P/E is its cross-check (pe_printed_check)."""
    return div(pat, shares)


@metric("pe")
def pe(eps: Decimal, price: Decimal) -> Decimal:
    return div(price, eps)


@metric("pe_printed_check")
def pe_printed_check(pe: Decimal, price: Decimal, lower: Decimal, printed_lower: Decimal, printed_upper: Decimal,
                     tolerance: str) -> tuple[Decimal, str]:
    """The printed P/E at this band (price band ad, on diluted EPS) against the computed one (bank method). Within
    the printed rounding (half a unit of the last printed decimal) the printed value is the result; beyond it the
    two are in conflict: a reviewer picks, with a reason (never silently)."""
    from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT

    printed, band = (printed_lower, "lower") if price == lower else (printed_upper, "upper")
    if abs(pe - printed) > D(tolerance):
        raise NotMeaningful(MetricExceptionStatus.CONFLICT_IN_INPUT,
                            f"{DERIVED_CONFLICT}: P/E at the {band} band: computed {pe.quantize(D('0.01'))} (bank "
                            f"method: full-year PAT / post-issue shares) against printed {printed} (price band ad, "
                            f"diluted EPS)")
    return printed, f"printed P/E at the {band} band agrees with the computed one within rounding"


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
def free_float_post_issue(ofs_shares: Decimal, fresh_shares: Decimal, post_issue_shares: Decimal) -> Decimal:
    """Shares offered (OFS + fresh) / post-issue shares: only offered shares are free of promoter holding and
    lock-in (the policy's free-float definition; decision 14 Dec 2026)."""
    return div(ofs_shares + fresh_shares, post_issue_shares)


@metric("public_holding_post_issue")
def public_holding_post_issue(promoter_shares: Decimal, post_issue_shares: Decimal) -> Decimal:
    """Supplementary: 1 - promoter and promoter group shares / post-issue shares."""
    return 1 - div(promoter_shares, post_issue_shares)


@metric("public_holding_pre_issue")
def public_holding_pre_issue(promoter_shares: Decimal, pre_issue_shares: Decimal) -> Decimal:
    return 1 - div(promoter_shares, pre_issue_shares)


@metric("promoter_pre_pct")
def promoter_pre_pct(held: Decimal, total: Decimal) -> Decimal:
    """Computed from the share counts (decision 14 Dec 2026); the printed % is a cross-check."""
    return div(held, total)


@metric("promoter_post_shares_derived")
def promoter_post_shares_derived(pre: Decimal, offered: Decimal) -> tuple[Decimal, str]:
    """Promoter and promoter group shares after the offer: the RHP's pre-offer holding less the shares they offer
    for sale (a fresh issue adds no promoter shares, so without an offer for sale the holding stays). Assumes the
    offer for sale is fully subscribed, as the ad's post-offer rows do; the printed rows, where read, win and are
    checked against it."""
    if offered > pre:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED,
                            "promoters offer more shares than they hold before the offer")
    return pre - offered, "derived: RHP pre-offer holding less the shares offered for sale (full subscription)"


@metric("promoter_post_pct")
def promoter_post_pct(held: Decimal, post_issue_shares: Decimal) -> Decimal:
    return div(held, post_issue_shares)


@metric("share_capital_pre_issue")
def share_capital_pre_issue(shares: Decimal, face_value: Decimal) -> Decimal:
    return shares * face_value


@metric("share_capital_post_issue")
def share_capital_post_issue(shares: Decimal, face_value: Decimal) -> Decimal:
    return shares * face_value


@metric("full_book_size")
def full_book_size(issue_size: Decimal, employee_shares: Decimal, shareholder_shares: Decimal, price: Decimal,
                   qib_pct: Decimal, anchor_share_of_qib: str, discount: Decimal | None = None) -> tuple[Decimal, str]:
    """The bank working's full book: the net offer (issue size less the employee and shareholder portions at their
    price) less the anchor portion, taken as its maximum (anchor share x QIB share of the net offer)."""
    net = issue_size - employee_shares * (price - (discount or Decimal(0))) - shareholder_shares * price
    return net * (1 - qib_pct * D(anchor_share_of_qib)), "anchor portion at its maximum (60% of the QIB portion)"


@metric("days_money_blocked")
def days_money_blocked(refund_date: Any, bid_close: Any) -> Decimal:
    """Calendar days from the bid/offer closing date to the initiation of refunds (unblocking), as the working."""
    days = (date.fromisoformat(str(refund_date)) - date.fromisoformat(str(bid_close))).days
    if days < 0:
        raise NotMeaningful(MetricExceptionStatus.CONFLICT_IN_INPUT, "refund date before the bid/offer closing date")
    return Decimal(days)


GMP_CAVEAT = "unofficial grey market indication entered by the reviewer, with its source and time; not relied upon"


@metric("gmp_premium_pct")
def gmp_premium_pct(gmp: Decimal, price: Decimal) -> tuple[Decimal, str]:
    """The grey market premium as a share of the price: an unofficial indication, never relied upon."""
    return div(gmp, price), GMP_CAVEAT
