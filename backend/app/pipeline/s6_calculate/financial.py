"""
Financial metrics: growth, CAGR, margins, ROE, ROCE, D/E, coverage, days, cash conversion.

Pure Decimal functions on unrounded values of one reporting basis and one period (the engine enforces both and
raises MixedBasisError on a mix). Definitions are provisional until aligned with the bank's sample IPO Working.

Inputs:   resolved fields (one basis)
Outputs:  Calculated Metric Records (through engine.compute)
Tests:    negative denominator → NM; mixed basis → MixedBasisError (tests/test_calculations.py)
Design:   docs/design.md §7.1
Status:   done (see docs/file-ownership.md)
"""

from decimal import Decimal

from app.models.enums import MetricExceptionStatus
from app.pipeline.s6_calculate.registry import NotMeaningful, div, metric


@metric("revenue_growth_yoy")
def revenue_growth_yoy(current: Decimal, prior: Decimal) -> Decimal:
    return div(current, prior) - 1


@metric("revenue_cagr")
def revenue_cagr(last: Decimal, first: Decimal, years: Decimal) -> Decimal:
    if years <= 0:
        raise NotMeaningful(MetricExceptionStatus.NON_COMPARABLE_PERIOD, "needs two different full years")
    ratio = div(last, first)
    if ratio <= 0:
        raise NotMeaningful(MetricExceptionStatus.NEGATIVE_DENOMINATOR, "end value is not positive")
    return ratio ** (Decimal(1) / years) - 1


@metric("ebitda_margin")
def ebitda_margin(revenue: Decimal, ebitda: Decimal) -> Decimal:
    return div(ebitda, revenue)


@metric("pat_margin")
def pat_margin(total_income: Decimal, pat: Decimal) -> Decimal:
    """PAT / Total income, as the RHP's KPI table and the bank's working define it (decision 14 Dec 2026)."""
    return div(pat, total_income)


@metric("roe")
def roe(printed: Decimal) -> tuple[Decimal, str]:
    """As printed in the RHP's KPI table (PAT / average total equity there); decision 14 Dec 2026."""
    return printed, "as printed in the RHP (KPI table)"


@metric("roe_computed")
def roe_computed(pat: Decimal, net_worth: Decimal) -> Decimal:
    """Supplementary: PAT attributable / closing net worth (design §7); not the RHP's definition."""
    return div(pat, net_worth)


@metric("ebit")
def ebit(pbt: Decimal, finance_cost: Decimal) -> Decimal:
    return pbt + finance_cost


@metric("roce")
def roce(printed: Decimal) -> tuple[Decimal, str]:
    """As printed in the RHP's KPI table (EBIT / capital employed as the RHP reconciles it); decision 14 Dec 2026."""
    return printed, "as printed in the RHP (KPI table)"


@metric("roce_computed")
def roce_computed(ebit: Decimal, net_worth: Decimal, borrowings: Decimal) -> Decimal:
    """Supplementary: EBIT / (net worth + borrowings) (design §7); not the RHP's capital employed."""
    return div(ebit, net_worth + borrowings)


@metric("debt_to_equity")
def debt_to_equity(borrowings: Decimal, net_worth: Decimal) -> Decimal:
    return div(borrowings, net_worth)


@metric("interest_coverage")
def interest_coverage(ebit: Decimal, finance_cost: Decimal) -> Decimal:
    if finance_cost == 0:
        raise NotMeaningful(MetricExceptionStatus.DIVISION_BY_ZERO, "No finance cost")
    return div(ebit, finance_cost)


@metric("receivable_days")
def receivable_days(revenue: Decimal, receivables: Decimal, days: int) -> Decimal:
    return div(receivables, revenue) * days


@metric("inventory_days")
def inventory_days(revenue: Decimal, inventories: Decimal, days: int) -> Decimal:
    return div(inventories, revenue) * days


@metric("payable_days")
def payable_days(revenue: Decimal, payables: Decimal, days: int) -> Decimal:
    return div(payables, revenue) * days


@metric("cash_conversion")
def cash_conversion(ebitda: Decimal, cfo: Decimal) -> Decimal:
    return div(cfo, ebitda)


@metric("other_income_share")
def other_income_share(pbt: Decimal, other_income: Decimal) -> Decimal:
    return div(other_income, pbt)


@metric("total_borrowings_derived")
def total_borrowings_derived(current: Decimal, non_current: Decimal) -> Decimal:
    """Total borrowings where the RHP prints only its components (derived: sum of printed components)."""
    return current + non_current


@metric("trade_payables_derived")
def trade_payables_derived(msme: Decimal, others: Decimal) -> Decimal:
    """Trade payables where the balance sheet prints only Schedule III's two lines (derived: sum of printed lines)."""
    return msme + others


@metric("pat_attributable_derived")
def pat_attributable_derived(pat: Decimal, wholly_owned: str | None = None, total_equity: Decimal | None = None,
                             share_capital: Decimal | None = None, other_equity: Decimal | None = None) -> Decimal:
    """PAT attributable to owners equals PAT when non-controlling interests are nil, never assumed: the RHP states
    that every subsidiary is wholly owned (issuer.subsidiaries_wholly_owned == "yes"), or the balance sheet at the
    period's end shows it, its total equity being the share capital and the other equity alone."""
    if str(wholly_owned).strip().casefold() == "yes":
        return pat
    if None in (total_equity, share_capital, other_equity) or share_capital + other_equity != total_equity:
        raise NotMeaningful(MetricExceptionStatus.UNSUPPORTED, "non-controlling interests not shown as nil")
    return pat
