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
                          "Exceptional items" alone names neither side, and some statements print a gain under it as a
                          plain figure (Supreet, 205.35 and 137.10 make 342.45): deducted first, then added, and the
                          reason says so where the statement's own totals show a gain.
                          The label is the chosen candidate's printed row label (the caller passes labels); without
                          one the line is deducted as Schedule III prints it. Share of associates keeps its sign.
  3 pbt_to_pat            PBT - total tax expense = PAT
                          "(expense)/credit" prints a credit as positive and is added. Some statements print the
                          expense itself in brackets, as a deduction (Carlsberg, "Total income tax expense
                          (1,042.36)"): a bracketed tax figure may be either that or a credit, so both are tried and
                          the reason says which one the statement's own totals bear out.
  4 eps                   PAT attributable to owners / weighted average basic shares ≈ reported basic EPS
                          Where the RHP prints no profit attributable to owners, the profit for the period stands in:
                          if it gives the EPS, all of it is the owners'. If it does not, a consolidated statement is
                          Not checked (part of it may be the non-controlling interests'), a standalone one fails.
  5 cash_roll_forward     opening cash + net cash flow + exchange differences = closing cash; also without the
                          exchange differences where the printed net cash flow already includes them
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
from itertools import combinations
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
    _Spec("pbt_to_pat", 3, "PBT - total tax expense = PAT", (F + "pbt", F + "total_tax_expense", F + "pat"),
          (F + "share_of_associates", F + "profit_discontinued_operations")),
    _Spec("eps", 4, "PAT attributable to owners / weighted average shares ≈ basic EPS",
          (F + "pat_attributable_to_owners", F + "weighted_average_shares_basic", F + "basic_eps")),
    _Spec("cash_roll_forward", 5, "opening cash + net cash flow + exchange differences = closing cash",
          (F + "cash_opening", F + "net_cash_flow", F + "cash_closing"),
          (F + "cash_fx_difference", F + "cash_acquired")),
    _Spec("segment_revenue", 6, "segment revenues add up to revenue from operations", (F + "revenue_from_operations",)),
)

# A total the balance sheet does not print, from the lines it does: (parts it needs, parts it may have)
_PARTS = {F + "total_equity": ((F + "equity_share_capital", F + "other_equity"), (F + "non_controlling_interests",)),
          F + "total_liabilities": ((F + "total_non_current_liabilities", F + "total_current_liabilities"), ())}
_TAX_CREDIT_FIRST = re.compile(r"\(\s*(?:expenses?|charge)\s*\)\s*/|credit\s*/\s*\(")    # "(expense)/credit": credit positive
_DIRECTED = F + "exceptional_items"             # its direction follows its printed label
_GAIN_WORDS = re.compile(r"\b(?:income|gains?)\b")
_CHARGE_WORDS = re.compile(r"\b(?:expenses?|loss(?:es)?|charges?)\b")


_ONLY_A_LOSS = re.compile(r"^(?!.*\b(?:profits?|income|gains?|results?)\b).*\bloss(?:es)?\b", re.S)


def _names_a_side(label: str | None) -> bool:
    """Whether an exceptional line's label says gain or charge at all, in brackets or not. No label counts as saying
    so: without one the line is deducted as Schedule III prints it."""
    return label is None or bool(_GAIN_WORDS.search(label.lower()) or _CHARGE_WORDS.search(label.lower()))


def exceptional_direction(label: str | None) -> int | None:
    """+1: a positive figure is a gain and adds to PBT; -1: a positive figure is a charge and is deducted (Schedule
    III line VI, and the default without a label); None: the label names both sides and does not say which is
    positive. A bracketed word names the negative side ("income/(expense)": positive is income) and is ignored; so is
    only the inner one of "Exceptional items (Income/(Expense))"."""
    if label is None:
        return -1
    text = re.sub(r"\([^()]*\)", " ", label.lower())
    gain, charge = bool(_GAIN_WORDS.search(text)), bool(_CHARGE_WORDS.search(text))
    if gain and charge:
        return None
    return 1 if gain else -1
_OPTIONAL_NAMES = {F + "exceptional_items": "exceptional items", F + "share_of_associates": "share of associates",
                   F + "cash_fx_difference": "exchange differences",
                   F + "profit_discontinued_operations": "discontinued operations", F + "cash_acquired": "cash acquired"}
_ONLY_IF_USED = {F + "profit_discontinued_operations", F + "cash_acquired"}      # few statements print them: not noted as nil


def _sum_of_parts(g: "_Group", key: str) -> list[Value] | None:
    """The printed lines that make up a total the statement does not print, or None when one is missing."""
    if key not in _PARTS or ((v := g.by_key.get(key)) is not None and v.conflict):
        return None
    needed, extra = _PARTS[key]
    found = [g.by_key.get(k) for k in needed]
    if not all(_usable(v) for v in found) or any((v := g.by_key.get(k)) is not None and v.conflict for k in extra):
        return None
    return found + [g.by_key[k] for k in extra if _usable(g.by_key.get(k))]


def _with_optional(base: Decimal, target: Decimal, tolerance: Decimal, extras: list[tuple[str, Decimal]]
                   ) -> tuple[Decimal, list[str]] | None:
    """The base with those optional lines that bring it to the target, fewest first, and their names; None if none do."""
    for n in range(1, len(extras) + 1):
        for chosen in combinations(extras, n):
            total = base + sum((v for _, v in chosen), ZERO)
            if abs(total - target) <= tolerance:
                return total, [name for name, _ in chosen]
    return None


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
    whole = (spec.check_id == "eps" and not _usable(req[0]) and not (req[0] and req[0].conflict)
             and _usable(g.by_key.get(F + "pat")))                 # no profit attributable to owners is printed
    if whole:
        req[0] = g.by_key[F + "pat"]
    parts = {k: p for k, v in zip(spec.required, req, strict=True) if not _usable(v) and (p := _sum_of_parts(g, k))}
    missing = [k for k, v in zip(spec.required, req, strict=True) if not _usable(v) and k not in parts]
    if missing:
        return (CheckStatus.NOT_CHECKED, f"input missing, Not available or in conflict: {', '.join(missing)}",
                tuple(v for v in req if v is not None), {})
    vals = [sum((p.value for p in parts[k]), ZERO) if k in parts else v.value
            for k, v in zip(spec.required, req, strict=True)]
    req = [x for k, v in zip(spec.required, req, strict=True) for x in (parts[k] if k in parts else [v])]

    opt_used: list[Value] = []
    opt_notes: list[str] = []
    opt_sum = undirected = ZERO
    for k in spec.optional:
        ov = g.by_key.get(k)
        if spec.check_id == "pbt_to_pat":
            continue                                               # tried only where PBT - tax does not give PAT
        if ov is not None and ov.conflict:
            return CheckStatus.NOT_CHECKED, f"input in conflict: {k}", (*req, ov), {}
        if _usable(ov):
            sign = 1
            if k == F + "share_of_associates":
                label = (labels.get(ov.ref[0]) if ov.ref else None) or ""
                if ov.value > 0 and _ONLY_A_LOSS.search(label.lower()):
                    sign = -1                                       # "Share of loss of associate 1.02": a loss, unsigned
            if k == _DIRECTED:
                label = labels.get(ov.ref[0]) if ov.ref else None
                sign = exceptional_direction(label)
                if sign is None:
                    return (CheckStatus.NOT_CHECKED, f"the exceptional line is printed as {label!r}, which does not "
                            f"say whether a positive figure is income or expense", (*req, ov), {})
                if not _names_a_side(label):
                    undirected = ov.value
            opt_used.append(ov)
            opt_sum += sign * ov.value
        elif k not in _ONLY_IF_USED:
            opt_notes.append(f"{_OPTIONAL_NAMES[k]} not reported, taken as nil")
    used = (*req, *opt_used)
    n_items = len(used)

    if spec.check_id == "balance_sheet":
        assets, equity, liabilities = vals
        result = _compare(equity + liabilities, assets, n_items * half_unit, "equity + liabilities", "total assets")
        if parts:
            names = " and ".join("total equity" if k.endswith("equity") else "total liabilities" for k in parts)
            if result[0] == CheckStatus.FAIL:
                return (CheckStatus.NOT_CHECKED, f"{names} not printed, and the lines read do not make up the whole",
                        used, result[2])
            opt_notes.append(f"{names} not printed, taken as the sum of the printed lines")
    elif spec.check_id == "income_to_pbt":
        income, expenses, pbt = vals
        tolerance = n_items * half_unit
        result = _compare(income - expenses + opt_sum, pbt, tolerance, "computed PBT", "reported PBT")
        gain = income - expenses + opt_sum + 2 * undirected            # deducted above; added instead
        if result[0] == CheckStatus.FAIL and undirected and abs(gain - pbt) <= tolerance:
            result = _compare(gain, pbt, tolerance, "computed PBT (the exceptional items are a gain, by the "
                              "statement's own totals)", "reported PBT")
        share = g.by_key.get(F + "share_of_associates")
        if result[0] == CheckStatus.FAIL and share in opt_used:
            for times, how in ((1, "is printed after tax"), (2, "is a loss")):
                base = income - expenses + opt_sum - times * share.value
                if result[0] == CheckStatus.FAIL and abs(base - pbt) <= tolerance:
                    result = _compare(base, pbt, tolerance, f"computed PBT (the share of associates {how})", "reported PBT")
    elif spec.check_id == "pbt_to_pat":
        pbt, tax, pat = vals
        label = (labels.get(req[1].ref[0]) if req[1].ref else None) or ""
        tolerance = n_items * half_unit
        if _TAX_CREDIT_FIRST.search(label.lower()):
            result = _compare(pbt + tax, pat, tolerance, "PBT + tax credit", "reported PAT")
        else:
            result = _compare(pbt - tax, pat, tolerance, "PBT - tax", "reported PAT")
            if result[0] == CheckStatus.FAIL and tax < 0 and abs(pbt + tax - pat) <= tolerance:
                result = _compare(pbt + tax, pat, tolerance, "PBT less the tax printed as a deduction", "reported PAT")
        extras = [v for k in spec.optional if _usable(v := g.by_key.get(k)) and v.value]
        if result[0] == CheckStatus.FAIL and extras:
            tolerance += len(extras) * half_unit
            after_tax = pbt + tax if _TAX_CREDIT_FIRST.search(label.lower()) else pbt - tax
            named = [(_OPTIONAL_NAMES[v.key], v.value) for v in extras]
            if found := _with_optional(after_tax, pat, tolerance, named):
                result = _compare(found[0], pat, tolerance, f"PBT - tax, with {' and '.join(found[1])}", "reported PAT")
                used = (*used, *(v for v in extras if _OPTIONAL_NAMES[v.key] in found[1]))
    elif spec.check_id == "eps":
        pat_owners, shares, eps = vals
        if shares <= 0:
            return CheckStatus.FAIL, f"weighted average shares {shares} is not positive", used, {}
        tolerance = eps_half_unit + half_unit / shares
        result = _compare(pat_owners / shares, eps, tolerance, f"{'PAT' if whole else 'PAT to owners'} / shares",
                          "reported basic EPS", fmt=lambda x: f"₹{x:.4f}")
        if whole:
            if result[0] == CheckStatus.FAIL and req[0].basis != ReportingBasis.STANDALONE:
                return (CheckStatus.NOT_CHECKED, "PAT attributable to owners is not printed, and the whole PAT does not "
                        "give the EPS: part of it may belong to non-controlling interests", used, result[2])
            opt_notes.append("PAT attributable to owners is not printed: the whole PAT is taken")
    elif spec.check_id == "cash_roll_forward":
        opening, flow, closing = vals
        result = _compare(opening + flow + opt_sum, closing, n_items * half_unit, "opening + flow", "closing cash")
        if result[0] == CheckStatus.FAIL and opt_sum and abs(opening + flow - closing) <= n_items * half_unit:
            result = _compare(opening + flow, closing, n_items * half_unit,
                              "opening + flow (printed after exchange differences)", "closing cash")
        elif result[0] == CheckStatus.FAIL and opt_used:           # one of them is in the net cash flow already
            named = [(_OPTIONAL_NAMES[v.key], v.value) for v in opt_used]
            named += [(f"{name}, deducted", -value) for name, value in named]
            if found := _with_optional(opening + flow, closing, n_items * half_unit, named):
                result = _compare(found[0], closing, n_items * half_unit, f"opening + flow + {' + '.join(found[1])}",
                                  "closing cash")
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
