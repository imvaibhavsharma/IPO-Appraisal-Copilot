"""
Calculation engine: runs every registered metric in dependency order, once per reporting basis × price basis ×
period, on unrounded Decimal inputs.

- One basis per metric: inputs are looked up in the metric's basis only; a direct call that mixes consolidated and
  standalone inputs raises MixedBasisError.
- Price-dependent metrics run at the lower and upper band (case.price); a metric built on a price-dependent metric
  inherits both bands.
- Periods: stubs are never mixed with full years; balance-sheet values match the period ending on their date.
- Across bases: when the year before a basis's first full year exists only on the other basis (Tonbo: FY2024 is
  standalone, later years consolidated), growth for that first year is reported as Non-comparable period with
  the reason, never silently left out, and a CAGR notes that its span starts later for that reason.
- Guards: NM for zero or negative denominators and non-comparable periods; Unsupported for a missing input or a
  Not applicable one that no rule counts as zero; Conflict in input when a value is flagged or appears twice
  (never silently picked). A metric whose input metric is not usable carries that status.
- Printed or derived (catalogue `printed|metric.<derived>`): the printed field where it is printed, else the derived
  metric (a sum of printed components, cited to them). Where both exist and differ beyond rounding
  (DERIVED_TOLERANCE, relative), the input is in conflict with both values in the note (records.py raises the
  Conflicting value exception); a Not applicable set by a rule on the printed field is never overridden.
- A derived metric marked skip_if_missing gives no result where the document does not print what it is derived from
  (it prints the figure itself, or the other form of it), so only what applies to the case is listed.
- Rounding happens only for display, never here.

Inputs:   Value per resolved field (one record version each), case.amount_tested, params from the policy rules
Outputs:  Results: MetricResult per metric × basis × price basis × period (→ Calculated Metric Records)
Tests:    tests/test_calculations.py
Design:   docs/design.md §4.7, §7
Status:   done (see docs/file-ownership.md)
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.core.errors import MixedBasisError
from app.models.enums import MetricExceptionStatus as MS
from app.models.enums import PeriodType, PriceBasis, ReportingBasis
from app.pipeline.s5_validate.normalise import Period, comparable_for_growth
from app.pipeline.s6_calculate.registry import MetricSpec, NotMeaningful, Registry, load_registry

NA = ReportingBasis.NOT_APPLICABLE
BANDS = (PriceBasis.LOWER, PriceBasis.UPPER)
NM_STATUSES = frozenset({MS.DIVISION_BY_ZERO, MS.NEGATIVE_DENOMINATOR, MS.NON_COMPARABLE_PERIOD})
BAND_FIELDS = {PriceBasis.LOWER: "issue.price_band_lower", PriceBasis.UPPER: "issue.price_band_upper"}
DERIVED_TOLERANCE = Decimal("0.0001")       # printed vs derived: 0.01% relative (rounding of printed components)
DERIVED_CONFLICT = "printed and derived differ"


def _no_float(value: Any) -> None:
    if isinstance(value, float):
        raise TypeError("financial values are Decimal parsed from strings, never float")


@dataclass(frozen=True)
class Value:
    """One resolved input: a field value (with its record reference) or another metric's result."""
    key: str
    value: Any = None                       # Decimal, text, or a list of rows (anchor allocations, peers)
    basis: ReportingBasis = NA
    period: Period | None = None
    not_applicable: bool = False            # set by a rule, never by the LLM
    conflict: bool = False                  # an open Conflict exception on the field
    status: MS = MS.NONE                    # for a metric result used as input
    price_basis: PriceBasis = PriceBasis.NONE
    ref: tuple[str, int] | None = None      # (record_id, version) of the Extracted Field Record
    printed: str | None = None              # as printed, with its unit, e.g. "₹685.43 million" (for reasons only)
    cite: str | None = None                 # e.g. "RHP printed page 89 (PDF page index 93), Restated financial
                                            # information": quoted in a rule's reason so a reviewer can check it
    conflict_note: str | None = None        # why the input is in conflict (printed and derived differ)

    def __post_init__(self) -> None:
        _no_float(self.value)


@dataclass(frozen=True)
class MetricResult:
    metric: str
    value: Decimal | None                   # unrounded; None when NM, Unsupported or in conflict
    status: MS
    unit: str
    formula: str
    excel_formula: str
    reporting_basis: ReportingBasis
    price_basis: PriceBasis
    period: Period | None
    inputs: tuple[Value, ...]
    note: str | None = None
    calc_code_version: str = ""
    input_args: tuple[str, ...] = ()        # the argument each input fills, same order (the Excel twin's cells)

    @property
    def is_nm(self) -> bool:
        return self.status in NM_STATUSES

    def as_input(self) -> Value:
        return Value(f"metric.{self.metric}", self.value, self.reporting_basis, self.period,
                     status=self.status, price_basis=self.price_basis)


class Results:
    def __init__(self, items: Iterable[MetricResult] = ()):
        self._items = list(items)
        self._by_metric: dict[str, list[MetricResult]] = defaultdict(list)
        for r in self._items:
            self._by_metric[r.metric].append(r)

    def add(self, result: MetricResult) -> None:
        self._items.append(result)
        self._by_metric[result.metric].append(result)

    def __iter__(self) -> Iterator[MetricResult]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def find(self, metric: str, *, basis: ReportingBasis | None = None, price: PriceBasis | None = None,
             period: str | Period | None = None) -> list[MetricResult]:
        out = self._by_metric.get(metric, [])
        if basis is not None:
            out = [r for r in out if r.reporting_basis == basis]
        if price is not None:
            out = [r for r in out if r.price_basis == price]
        if isinstance(period, str):
            out = [r for r in out if r.period is not None and r.period.label == period]
        elif period is not None:
            out = [r for r in out if r.period is not None and _same(r.period, period)]
        return out

    def one(self, metric: str, **filters: Any) -> MetricResult:
        found = self.find(metric, **filters)
        if len(found) != 1:
            raise LookupError(f"{metric} {filters}: {len(found)} results")
        return found[0]


# --- periods -------------------------------------------------------------------------------------------------
def _same(a: Period, b: Period) -> bool:
    return (a.type, a.start, a.end) == (b.type, b.start, b.end)


def _matches(value_period: Period | None, target: Period | None) -> bool:
    """A value fits a period if it is undated, the same period, or a balance-sheet value on the period end."""
    if value_period is None:
        return True
    if target is None:
        return False
    return _same(value_period, target) or (value_period.type == PeriodType.AS_ON and value_period.end == target.end)


def _is_fy_end(d: date, fy_end_month: int) -> bool:
    return d.month == fy_end_month and (d + timedelta(days=1)).day == 1


# --- evaluation of one metric instance ----------------------------------------------------------------------
def evaluate(spec: MetricSpec, args: Mapping[str, Value | None], *, basis: ReportingBasis | None = None,
             price_basis: PriceBasis = PriceBasis.NONE, period: Period | None = None,
             params: Mapping[str, Decimal] | None = None, other_period: Period | None = None,
             calc_code_version: str = "") -> MetricResult:
    present = {a: v for a, v in args.items() if v is not None}
    bases = {v.basis for v in present.values() if v.basis != NA} | ({basis} if basis not in (None, NA) else set())
    if len(bases) > 1:
        raise MixedBasisError(f"{spec.key}: inputs on {sorted(b.value for b in bases)}")
    result_basis = next(iter(bases)) if bases else NA
    dated = [v.period for a, v in present.items() if v.period is not None and "@" not in spec.inputs[a]]
    if period is None and dated:
        period = dated[0]

    def done(value: Decimal | None, status: MS = MS.NONE, note: str | None = None) -> MetricResult:
        return MetricResult(spec.key, value, status, spec.unit, spec.formula, spec.excel, result_basis, price_basis,
                            period, tuple(present.values()), note, calc_code_version, tuple(present))

    kwargs: dict[str, Any] = {}
    for arg, key in spec.inputs.items():
        v = args.get(arg)
        if v is None or (v.value is None and not v.not_applicable and v.status == MS.NONE and not v.conflict):
            if spec.has_default(arg):
                continue
            return done(None, MS.UNSUPPORTED, f"missing input {key}")
        if v.conflict:
            return done(None, MS.CONFLICT_IN_INPUT, v.conflict_note or f"conflict in {v.key}")
        if v.status != MS.NONE:
            return done(None, v.status, f"input {v.key}: {v.status.value}")
        if v.not_applicable:
            if arg in spec.na_as_zero:
                kwargs[arg] = Decimal(0)
                continue
            if spec.has_default(arg):                 # an optional input Not applicable by rule: absent
                continue
            return done(None, MS.UNSUPPORTED, f"{v.key} is Not applicable")
        kwargs[arg] = v.value

    if any(not _matches(p, period) for p in dated):
        return done(None, MS.NON_COMPARABLE_PERIOD, "inputs from different periods")
    note = None
    if spec.period == "pair" and (other_period is None or period is None
                                  or not comparable_for_growth(other_period, period)):
        return done(None, MS.NON_COMPARABLE_PERIOD, "needs two consecutive full years")
    if "days" in spec.context_args:
        if period is None or period.start is None:
            return done(None, MS.NON_COMPARABLE_PERIOD, "needs a period with a start date")
        kwargs["days"] = (period.end - period.start).days + 1
    if "years" in spec.context_args:
        if period is None or other_period is None:
            return done(None, MS.NON_COMPARABLE_PERIOD, "needs two full years")
        kwargs["years"] = Decimal(period.end.year - other_period.end.year)
        note = f"{other_period.label} to {period.label}"
    for name in spec.params:
        if name not in (params or {}) and name in spec.optional_params:
            return done(None, MS.UNSUPPORTED, f"no {name} in the policy rules: the bank's limit percentages come "
                                              f"from its policy overlay")
        kwargs[name] = (params or {})[name]
    kwargs.update(spec.constants)

    try:
        out = spec.func(**kwargs)
    except NotMeaningful as nm:
        return done(None, nm.status, nm.note or note)
    if isinstance(out, tuple):
        out, note = out
    if not isinstance(out, Decimal):
        raise TypeError(f"{spec.key} returned {type(out).__name__}, not Decimal")
    return done(out, note=note)


# --- the run over a whole case ------------------------------------------------------------------------------
class _Run:
    def __init__(self, values: Iterable[Value], registry: Registry, bases: tuple[ReportingBasis, ...],
                 fy_end_month: int):
        self.by_key: dict[str, list[Value]] = defaultdict(list)
        for v in values:
            self.by_key[v.key].append(v)
        self.registry, self.bases, self.fy_end_month = registry, bases, fy_end_month
        self.results = Results()
        issue_type = next((v.value for v in self.by_key.get("issue.type", []) if v.value), None)
        self.fresh_issue = issue_type != "ofs"           # unknown issue type: compute at both bands (conservative)

    def per_basis(self, key: str) -> bool:
        return any(v.basis != NA for v in self.by_key.get(key, []))

    def _source_bases(self, key: str) -> set[ReportingBasis]:
        if key.startswith("metric."):
            return {r.reporting_basis for r in self.results.find(key[len("metric."):])}
        return {v.basis for v in self.by_key.get(key, [])}

    def spec_bases(self, spec: MetricSpec) -> list[ReportingBasis]:
        found = set().union(*(self._source_bases(k) for k in spec.input_keys)) - {NA}
        return [b for b in self.bases if b in found] if found else [NA]

    def spec_prices(self, spec: MetricSpec) -> list[PriceBasis]:
        if spec.price_basis == "both" or (spec.price_basis == "fresh_issue" and self.fresh_issue):
            return list(BANDS)
        if spec.price_basis == "none" and any(r.price_basis in BANDS for dep in spec.metric_deps
                                              for r in self.results.find(dep)):
            return list(BANDS)
        return [PriceBasis.NONE]

    def _dated(self, keys: tuple[str, ...], basis: ReportingBasis, price: PriceBasis) -> list[Period]:
        items: list[Period | None] = []
        for key in keys:                                                 # a key and its alternatives
            if key.startswith("metric."):
                items += [r.period for r in self.results.find(key[len("metric."):])
                          if r.reporting_basis in (basis, NA) and r.price_basis in (price, PriceBasis.NONE)]
            else:
                items += [v.period for v in self.by_key.get(key, [])
                          if not self.per_basis(key) or v.basis == basis]
        unique: dict[tuple[Any, ...], Period] = {}
        for p in items:
            if p is not None:
                unique.setdefault((p.type, p.start, p.end), p)
        return sorted(unique.values(), key=lambda p: (p.end, p.type != PeriodType.FULL_YEAR))

    def spec_periods(self, spec: MetricSpec, basis: ReportingBasis,
                     price: PriceBasis) -> list[tuple[Period | None, Period | None]]:
        if spec.period == "none":
            return [(None, None)]
        periods: list[Period] = []
        for group in spec.input_groups:
            periods = self._dated(group, basis, price)
            if periods:
                break
        full = [p for p in periods if p.type == PeriodType.FULL_YEAR]
        if spec.period == "each":
            return [(p, None) for p in periods] or [(None, None)]
        if spec.period == "latest_fy":
            candidates = full + [p for p in periods if p.type == PeriodType.AS_ON
                                 and _is_fy_end(p.end, self.fy_end_month)]
            return [(max(candidates, key=lambda p: p.end), None)] if candidates else [(None, None)]
        if spec.period == "pair":
            return [(full[i], full[i - 1]) for i in range(1, len(full))]
        return [(full[-1], full[0])] if len(full) >= 2 else []          # span

    def lookup(self, key: str, basis: ReportingBasis, price: PriceBasis, period: Period | None,
               other: Period | None) -> Value | None:
        if "|" in key:
            return self._printed_or_derived(key, [self.lookup(k, basis, price, period, other)
                                                  for k in key.split("|")])
        base, _, suffix = key.partition("@")
        target = other if suffix else period
        if base == "case.price":
            if price == PriceBasis.NONE:
                return None
            candidates = self.by_key.get(BAND_FIELDS[price], [])
        elif base.startswith("metric."):
            candidates = [r.as_input() for r in self.results.find(base[len("metric."):])
                          if r.reporting_basis in (basis, NA) and r.price_basis in (price, PriceBasis.NONE)
                          and _matches(r.period, target)]
        else:
            candidates = [v for v in self.by_key.get(base, [])
                          if (not self.per_basis(base) or v.basis == basis) and _matches(v.period, target)]
        if not candidates:
            return None
        if len(candidates) > 1:                                          # never silently pick between values
            return Value(base, None, basis=candidates[0].basis, period=candidates[0].period, conflict=True)
        return candidates[0]

    @staticmethod
    def _printed_or_derived(key: str, found: list[Value | None]) -> Value | None:
        """The printed value where printed, else the derived one; both present and different: a conflict."""
        present = [v for v in found if v is not None]
        if not present:
            return None
        for v in present:
            if v.conflict or v.not_applicable:                          # a flag or a rule's Not applicable wins
                return v
        usable = [v for v in present if v.value is not None and v.status == MS.NONE]
        if not usable:
            return present[0]
        first = usable[0]
        for v in usable[1:]:
            scale = max(abs(first.value), abs(v.value))
            if abs(first.value - v.value) > scale * DERIVED_TOLERANCE:
                return Value(key, None, basis=first.basis, period=first.period, conflict=True,
                             conflict_note=f"{DERIVED_CONFLICT}: {first.key} {first.value} against {v.key} "
                                           f"{v.value}")
        return first

    def earlier_on_other_basis(self, spec: MetricSpec, basis: ReportingBasis) -> tuple[Period, Period,
                                                                                         ReportingBasis] | None:
        """(first full year on this basis, the year before it, that year's basis) when the year before exists
        only on another basis. Field inputs only."""
        if basis == NA or spec.period not in ("pair", "span"):
            return None
        key = next((k.partition("@")[0] for k in spec.input_keys if not k.startswith(("metric.", "case."))), None)
        if key is None:
            return None
        mine = [v.period for v in self.by_key.get(key, []) if v.basis == basis and v.period is not None
                and v.period.type == PeriodType.FULL_YEAR]
        if not mine:
            return None
        first = min(mine, key=lambda p: p.end)
        for v in self.by_key.get(key, []):
            if (v.basis not in (basis, NA) and v.period is not None and v.period.type == PeriodType.FULL_YEAR
                    and comparable_for_growth(v.period, first)):
                return first, v.period, v.basis
        return None

    def run(self, params: Mapping[str, Decimal]) -> Results:
        for spec in self.registry:
            for basis in self.spec_bases(spec):
                cross = self.earlier_on_other_basis(spec, basis)
                for price in self.spec_prices(spec):
                    if cross and spec.period == "pair":
                        first, prior, prior_basis = cross
                        args = {arg: self.lookup(key, basis, price, first, None)
                                for arg, key in spec.inputs.items() if "@" not in key}
                        result = evaluate(spec, args, basis=basis, price_basis=price, period=first, params=params,
                                          other_period=None, calc_code_version=self.registry.calc_code_version)
                        self.results.add(replace(result, value=None, status=MS.NON_COMPARABLE_PERIOD, note=(
                            f"{prior.label} is reported only on the {prior_basis.value} basis; growth across "
                            f"bases is not computed")))
                    for period, other in self.spec_periods(spec, basis, price):
                        args = {arg: self.lookup(key, basis, price, period, other)
                                for arg, key in spec.inputs.items()}
                        result = evaluate(spec, args, basis=basis, price_basis=price, period=period,
                                          params=params, other_period=other,
                                          calc_code_version=self.registry.calc_code_version)
                        if spec.skip_if_missing and result.status == MS.UNSUPPORTED:
                            continue
                        if cross and spec.period == "span":
                            why = (f"starts at {cross[0].label}: {cross[1].label} is reported only on the "
                                   f"{cross[2].value} basis")
                            result = replace(result, note=f"{result.note}; {why}" if result.note else why)
                        self.results.add(result)
        return self.results


def compute(values: Iterable[Value], *, params: Mapping[str, Decimal] | None = None,
            registry: Registry | None = None,
            bases: tuple[ReportingBasis, ...] = (ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE),
            fy_end_month: int = 3) -> Results:
    """Every registered metric for one case version. params come from the policy rules (params_from_policy)."""
    registry = registry or load_registry()
    params = dict(params or {})
    for name, value in params.items():
        if not isinstance(value, Decimal):
            raise TypeError(f"parameter {name} must be Decimal, not {type(value).__name__}")
    needed = {p for spec in registry for p in spec.params if p not in spec.optional_params}
    if missing := needed - params.keys():
        raise ValueError(f"missing calculation parameters: {sorted(missing)}")
    return _Run(values, registry, bases, fy_end_month).run(params)
