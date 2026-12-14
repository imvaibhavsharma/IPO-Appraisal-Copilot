"""
Seven accounting consistency checks per reporting basis and period (design §7.3). They catch extraction errors;
they never fix a value.

  1 balance_sheet         total assets = total equity + total liabilities
  2 income_to_pbt         total income - total expenses -/+ exceptional items + share of associates = PBT
                          The exceptional line's direction follows the statement's own label (exceptional_direction):
                          "Exceptional items", "... expense", "... loss", "(gain)/loss" are Schedule III's line VI
                          and deducted (PBT VII = V - VI), so a charge printed 7.76 is deducted and a gain printed
                          (7.76) adds back; "Exceptional income", "... gain", "income/(expense)" print a gain as
                          positive and are added. A label naming both sides gives Not checked (a reviewer reads it).
                          The label is the chosen candidate's printed row label (the caller passes labels); without
                          one the line is deducted as Schedule III prints it. Share of associates keeps its sign.
  3 pbt_to_pat            PBT - total tax expense = PAT
  4 eps                   PAT attributable to owners / weighted average basic shares ≈ reported basic EPS
  5 cash_roll_forward     opening cash + net cash flow + exchange differences = closing cash
  6 segment_revenue       segment revenues add up to revenue from operations (Not applicable without segments)
  7 summary_vs_statement  the same item read from the summary table and the restated statement agrees

Tolerance is half the source table's rounding unit for every item in the equation (design §7.3: "scaled by the
number of items summed"); EPS adds half its own printed unit. Optional lines (exceptional items, share of
associates, exchange differences) that are absent are taken as nil and the reason says so. A check runs for a
basis and period only where at least one of its inputs exists; a missing or conflicting required input gives Not
checked (the Missing field or Conflict exception covers it). Inputs are matched on the same basis only, never
borrowed from the other basis. A Fail becomes an Accounting check failed exception (High, blocking until resolved
or accepted) linking every field involved, whose confidence the confidence stage lowers.

The input fields are in catalogue/fields.yaml (accounting check inputs, critical: false). A check whose inputs
have not been extracted yet is Not checked.

Inputs:   resolved financial fields as engine Values (basis, period, record ref); rounding unit in INR; optional
          (summary table, restated statement) pairs for check 7; printed row labels by record ID
Outputs:  AccountingResult per check, basis and period; accounting_exceptions() gives Exception record content
Tests:    tests/test_accounting_checks.py: planted mismatch raises exception, never auto-fixes
Design:   docs/design.md §7.3, §9.2
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.errors import MixedBasisError
from app.models.enums import ExceptionType, ReportingBasis, Severity
from app.pipeline.s5_validate.normalise import Period
from app.pipeline.s5_validate.sanity_checks import CheckStatus, indian_grouping
from app.pipeline.s6_calculate.engine import Value

F = "financial."
SEGMENT_PREFIX = F + "segment_revenue."
ZERO = Decimal(0)


@dataclass(frozen=True)
class AccountingResult:
    check_id: str
    number: int                                                 # 1-7, as in design §7.3
    description: str
    basis: ReportingBasis
    period: str                                                 # period label, e.g. FY26 or "As at 31-Mar-2026"
    status: CheckStatus
    reason: str
    fields: tuple[str, ...]                                     # field keys involved
    refs: tuple[tuple[str, int], ...] = ()                      # (record_id, version) of those fields
    observed: dict[str, str] = field(default_factory=dict)

    def exception(self) -> dict[str, Any] | None:
        """Exception record content (design §9.2) for a failed check; None otherwise."""
        if self.status != CheckStatus.FAIL:
            return None
        return {
            "type": ExceptionType.ACCOUNTING_CHECK_FAILED,
            "severity": Severity.HIGH,
            "blocking": True,
            "linked_records": [{"record_type": "field", "record_id": rid, "version": ver} for rid, ver in self.refs],
            "description": f"Accounting check {self.number} failed ({self.description}; {self.basis.value} basis, "
                           f"{self.period}): {self.reason}. Confidence is lowered on the fields involved; no value "
                           f"was changed.",
        }


def _usable(v: Value | None) -> bool:
    return v is not None and isinstance(v.value, Decimal) and not v.conflict and not v.not_applicable


def _rupees(x: Decimal) -> str:
    return f"₹{indian_grouping(x)}"


@dataclass(frozen=True)
class _Spec:
    check_id: str
    number: int
    description: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()


_SPECS = (
    _Spec("balance_sheet", 1, "total assets = total equity + total liabilities",
          (F + "total_assets", F + "total_equity", F + "total_liabilities")),
    _Spec("income_to_pbt", 2, "total income - total expenses - exceptional items + share of associates = PBT",
          (F + "total_income", F + "total_expenses", F + "pbt"), (F + "exceptional_items", F + "share_of_associates")),
    _Spec("pbt_to_pat", 3, "PBT - total tax expense = PAT", (F + "pbt", F + "total_tax_expense", F + "pat")),
    _Spec("eps", 4, "PAT attributable to owners / weighted average shares ≈ basic EPS",
          (F + "pat_attributable_to_owners", F + "weighted_average_shares_basic", F + "basic_eps")),
    _Spec("cash_roll_forward", 5, "opening cash + net cash flow + exchange differences = closing cash",
          (F + "cash_opening", F + "net_cash_flow", F + "cash_closing"), (F + "cash_fx_difference",)),
    _Spec("segment_revenue", 6, "segment revenues add up to revenue from operations", (F + "revenue_from_operations",)),
)

_DIRECTED = F + "exceptional_items"             # its direction follows its printed label
_GAIN_WORDS = re.compile(r"\b(?:income|gains?)\b")
_CHARGE_WORDS = re.compile(r"\b(?:expenses?|loss(?:es)?|charges?)\b")


def exceptional_direction(label: str | None) -> int | None:
    """+1: a positive figure is a gain and adds to PBT; -1: a positive figure is a charge and is deducted (Schedule
    III line VI, and the default without a label); None: the label names both sides and does not say which is
    positive. A bracketed word names the negative side ("income/(expense)": positive is income) and is ignored."""
    if label is None:
        return -1
    text = re.sub(r"\([^)]*\)", " ", label.lower())
    gain, charge = bool(_GAIN_WORDS.search(text)), bool(_CHARGE_WORDS.search(text))
    if gain and charge:
        return None
    return 1 if gain else -1
_OPTIONAL_NAMES = {F + "exceptional_items": "exceptional items", F + "share_of_associates": "share of associates",
                   F + "cash_fx_difference": "exchange differences"}


class _Group:
    """The values of one basis and period, by key. Several segment values share the segment prefix."""

    def __init__(self, values: list[Value]):
        self.by_key = {v.key: v for v in values}

    def segments(self) -> list[Value]:
        return [v for k, v in sorted(self.by_key.items()) if k.startswith(SEGMENT_PREFIX)]


def _compare(lhs: Decimal, rhs: Decimal, tolerance: Decimal, lhs_name: str, rhs_name: str,
             fmt: Callable[[Decimal], str] = _rupees) -> tuple[CheckStatus, str, dict[str, str]]:
    diff = abs(lhs - rhs)
    observed = {"computed": str(lhs), "reported": str(rhs), "difference": str(diff), "tolerance": str(tolerance)}
    if diff > tolerance:
        return (CheckStatus.FAIL, f"{lhs_name} {fmt(lhs)} differs from {rhs_name} {fmt(rhs)} by {fmt(diff)}, more "
                f"than the rounding tolerance {fmt(tolerance)}", observed)
    return CheckStatus.PASS, f"{lhs_name} {fmt(lhs)} agrees with {rhs_name} {fmt(rhs)} within rounding", observed


def _evaluate(spec: _Spec, g: _Group, half_unit: Decimal, eps_half_unit: Decimal, labels: Mapping[str, str]
              ) -> tuple[CheckStatus, str, tuple[Value, ...], dict[str, str]]:
    req = [g.by_key.get(k) for k in spec.required]
    missing = [k for k, v in zip(spec.required, req, strict=True) if not _usable(v)]
    if missing:
        return (CheckStatus.NOT_CHECKED, f"input missing, Not available or in conflict: {', '.join(missing)}",
                tuple(v for v in req if v is not None), {})
    vals = [v.value for v in req]

    opt_used: list[Value] = []
    opt_notes: list[str] = []
    opt_sum = ZERO
    for k in spec.optional:
        ov = g.by_key.get(k)
        if ov is not None and ov.conflict:
            return CheckStatus.NOT_CHECKED, f"input in conflict: {k}", (*req, ov), {}
        if _usable(ov):
            sign = 1
            if k == _DIRECTED:
                label = labels.get(ov.ref[0]) if ov.ref else None
                sign = exceptional_direction(label)
                if sign is None:
                    return (CheckStatus.NOT_CHECKED, f"the exceptional line is printed as {label!r}, which does not "
                            f"say whether a positive figure is income or expense", (*req, ov), {})
            opt_used.append(ov)
            opt_sum += sign * ov.value
        else:
            opt_notes.append(f"{_OPTIONAL_NAMES[k]} not reported, taken as nil")
    used = (*req, *opt_used)
    n_items = len(used)

    if spec.check_id == "balance_sheet":
        assets, equity, liabilities = vals
        result = _compare(equity + liabilities, assets, n_items * half_unit, "equity + liabilities", "total assets")
    elif spec.check_id == "income_to_pbt":
        income, expenses, pbt = vals
        result = _compare(income - expenses + opt_sum, pbt, n_items * half_unit, "computed PBT", "reported PBT")
    elif spec.check_id == "pbt_to_pat":
        pbt, tax, pat = vals
        result = _compare(pbt - tax, pat, n_items * half_unit, "PBT - tax", "reported PAT")
    elif spec.check_id == "eps":
        pat_owners, shares, eps = vals
        if shares <= 0:
            return CheckStatus.FAIL, f"weighted average shares {shares} is not positive", used, {}
        tolerance = eps_half_unit + half_unit / shares
        result = _compare(pat_owners / shares, eps, tolerance, "PAT to owners / shares", "reported basic EPS",
                          fmt=lambda x: f"₹{x:.4f}")
    elif spec.check_id == "cash_roll_forward":
        opening, flow, closing = vals
        result = _compare(opening + flow + opt_sum, closing, n_items * half_unit, "opening + flow", "closing cash")
    else:  # segment_revenue
        segments = g.segments()
        if not segments:
            return CheckStatus.NOT_APPLICABLE, "no segments reported", used, {}
        bad = [s.key for s in segments if not _usable(s)]
        if bad:
            return (CheckStatus.NOT_CHECKED, f"input missing, Not available or in conflict: {', '.join(bad)}",
                    (*segments, *used), {})
        used = (*segments, *used)
        total = sum((s.value for s in segments), ZERO)
        result = _compare(total, vals[0], len(used) * half_unit, "sum of segments", "revenue from operations")

    status, reason, observed = result
    if opt_notes:
        reason = f"{reason} ({'; '.join(opt_notes)})"
    return status, reason, used, observed


def _sort_key(p: Period | None) -> tuple:
    return (p.end, p.start or p.end) if p is not None else ()


def run_accounting_checks(fields: Iterable[Value], *, rounding_unit: Decimal, eps_rounding_unit: Decimal = Decimal("0.01"),
                          cross_source: Iterable[tuple[Value, Value]] = (),
                          labels: Mapping[str, str] | None = None) -> list[AccountingResult]:
    """rounding_unit is the source table's rounding unit in INR (₹ million to two decimals = 10000). labels: a
    field record ID -> its printed row label (the exceptional line's direction follows it)."""
    for x in (rounding_unit, eps_rounding_unit):
        if not isinstance(x, Decimal):
            raise TypeError("rounding units are Decimal, never float")
    half_unit, eps_half_unit = rounding_unit / 2, eps_rounding_unit / 2

    groups: dict[tuple[ReportingBasis, Period | None], list[Value]] = {}
    for v in fields:
        if v.key.startswith(F):
            groups.setdefault((v.basis, v.period), []).append(v)

    results: list[AccountingResult] = []
    for spec in _SPECS:
        for (basis, period), values in sorted(groups.items(), key=lambda kv: (kv[0][0], _sort_key(kv[0][1]))):
            g = _Group(values)
            if not any(k in g.by_key for k in (*spec.required, *spec.optional)):
                continue
            status, reason, used, observed = _evaluate(spec, g, half_unit, eps_half_unit, labels or {})
            results.append(AccountingResult(
                spec.check_id, spec.number, spec.description, basis, period.label if period else "Undated", status,
                reason, tuple(v.key for v in used), tuple(v.ref for v in used if v.ref is not None), observed))

    for summary, statement in cross_source:
        results.append(_cross_source(summary, statement, rounding_unit))
    return results


def _cross_source(summary: Value, statement: Value, rounding_unit: Decimal) -> AccountingResult:
    if summary.basis != statement.basis:
        raise MixedBasisError(f"{summary.key}: summary table is {summary.basis}, statement is {statement.basis}")
    desc = "summary table agrees with the restated statement"
    period = summary.period.label if summary.period else "Undated"
    keys = (summary.key, statement.key)
    refs = tuple(v.ref for v in (summary, statement) if v.ref is not None)
    if not (_usable(summary) and _usable(statement)):
        status, reason, observed = CheckStatus.NOT_CHECKED, "a value is missing, Not available or in conflict", {}
    else:
        status, reason, observed = _compare(summary.value, statement.value, rounding_unit, f"{summary.key} in the "
                                            f"summary table", "the restated statement")
    return AccountingResult("summary_vs_statement", 7, desc, summary.basis, period, status, reason, keys, refs,
                            observed)


def accounting_exceptions(results: Iterable[AccountingResult]) -> list[dict[str, Any]]:
    """Exception record content for every failed check, in result order."""
    return [e for r in results if (e := r.exception()) is not None]


def fields_to_lower(results: Iterable[AccountingResult]) -> Mapping[tuple[str, int], list[str]]:
    """Record ref -> failed check IDs, for the confidence stage to lower those fields' bands."""
    out: dict[tuple[str, int], list[str]] = {}
    for r in results:
        if r.status == CheckStatus.FAIL:
            for ref in r.refs:
                out.setdefault(ref, []).append(r.check_id)
    return out
