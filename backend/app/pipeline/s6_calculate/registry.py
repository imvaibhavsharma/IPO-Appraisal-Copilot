"""
Metric registry: formula text, Excel formula, inputs, unit, period rule per metric.

Specs come from catalogue/calculations.yaml (yaml.safe_load), functions from the four metric modules through the
@metric decorator. Start-up validation: every catalogue metric has a function and every function a catalogue entry;
function arguments match the declared inputs; every input appears in the Excel twin and every placeholder is a
known argument; case.price only on price-dependent metrics; no dependency cycle. Also the shared NM guards.

Inputs:   catalogue/calculations.yaml + functions
Outputs:  registered metrics (Registry, MetricSpec), NotMeaningful, div
Tests:    every metric has Excel twin formula (tests/test_calculations.py)
Design:   docs/design.md §4.7, §7
Status:   done (see docs/file-ownership.md)
"""

import importlib
import inspect
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.models.enums import MetricExceptionStatus
from app.pipeline.s6_calculate import graph

CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue" / "calculations.yaml"
METRIC_MODULES = ("financial", "issue_valuation", "anchor_metrics", "bank_metrics")
PERIOD_RULES = frozenset({"none", "each", "latest_fy", "pair", "span"})
PRICE_RULES = frozenset({"none", "both", "fresh_issue"})
UNITS = frozenset({"ratio", "x", "INR", "INR_per_share", "shares", "days"})
CASE_INPUTS = frozenset({"case.price", "case.amount_tested"})
CONTEXT_ARGS = {"days": {"each", "latest_fy"}, "years": {"span"}}   # argument -> period rules that supply it
SUFFIXES = {"prior": "pair", "first": "span"}
_SPEC_KEYS = frozenset({"key", "formula", "excel", "unit", "period", "price_basis", "inputs", "na_as_zero", "params",
                        "bank_params",
                        "constants", "note", "display", "definition_source", "skip_if_missing"})
DISPLAY_UNITS = frozenset({"crore", "lakh", "pct", "x", "inr", "shares", "days"})
DISPLAY_ROUNDING = frozenset({"half_up", "truncate", "down"})
_FIELD_KEY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)(?:\.[a-z0-9_]+)?\}")


class RegistryError(ValueError):
    """The calculation catalogue and the registered functions disagree. Raised at start-up, never at run time."""


# --- NM guards shared by the metric functions --------------------------------------------------------------
class NotMeaningful(Exception):
    """Raised by a metric function: the result is NM (or Unsupported) with this status and an optional note."""

    def __init__(self, status: MetricExceptionStatus, note: str | None = None):
        super().__init__(note or status.value)
        self.status, self.note = status, note


def div(numerator: Decimal, denominator: Decimal) -> Decimal:
    """Division with the design's guards: a zero or negative denominator gives NM, never infinity or a sign flip."""
    if denominator == 0:
        raise NotMeaningful(MetricExceptionStatus.DIVISION_BY_ZERO)
    if denominator < 0:
        raise NotMeaningful(MetricExceptionStatus.NEGATIVE_DENOMINATOR)
    return numerator / denominator


# --- registration -------------------------------------------------------------------------------------------
_FUNCTIONS: dict[str, Callable[..., Any]] = {}


def metric(*keys: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a pure Decimal function under one or more catalogue keys."""
    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        for key in keys:
            if _FUNCTIONS.get(key, fn) is not fn:
                raise RegistryError(f"metric {key!r} registered twice")
            _FUNCTIONS[key] = fn
        return fn
    return register


def registered_functions() -> dict[str, Callable[..., Any]]:
    for name in METRIC_MODULES:
        importlib.import_module(f"app.pipeline.s6_calculate.{name}")
    return dict(_FUNCTIONS)


@dataclass(frozen=True)
class MetricSpec:
    key: str
    formula: str
    excel: str
    unit: str
    period: str
    price_basis: str
    inputs: Mapping[str, str]                 # argument -> input key (optionally key@prior / key@first), or
                                              # printed|metric.<derived>: alternatives, printed first
    func: Callable[..., Any] = field(repr=False)
    na_as_zero: frozenset[str] = frozenset()
    params: tuple[str, ...] = ()
    constants: Mapping[str, str] = field(default_factory=dict)
    optional_params: frozenset[str] = frozenset()   # bank_params: from the bank's policy overlay; absent -> Unsupported
    note: str | None = None
    display: Mapping[str, Any] | None = None      # {unit, dp, rounding}: display only; results stay unrounded
    definition_source: str | None = None          # where the definition comes from (bank working, RHP, design)
    skip_if_missing: bool = False                 # derived from figures the document may not print: then no result

    @property
    def input_groups(self) -> list[tuple[str, ...]]:
        """Per input, its key and its alternatives (printed first, then derived), without @suffix."""
        return list(dict.fromkeys(tuple(a.partition("@")[0] for a in k.split("|")) for k in self.inputs.values()))

    @property
    def input_keys(self) -> list[str]:
        """Input keys (alternatives included) without @suffix, in declaration order."""
        return list(dict.fromkeys(k for group in self.input_groups for k in group))

    @property
    def metric_deps(self) -> list[str]:
        return [k[len("metric."):] for k in self.input_keys if k.startswith("metric.")]

    @property
    def context_args(self) -> tuple[str, ...]:
        return tuple(a for a in inspect.signature(self.func).parameters if a in CONTEXT_ARGS)

    def has_default(self, arg: str) -> bool:
        return inspect.signature(self.func).parameters[arg].default is not inspect.Parameter.empty


class Registry:
    def __init__(self, specs: Iterable[MetricSpec], calc_code_version: str):
        by_key = {s.key: s for s in specs}
        self._deps = {k: [d.removeprefix("metric.") for d in s.input_keys] for k, s in by_key.items()}
        self.order = graph.topological_order(self._deps)            # raises CycleError at start-up
        self._specs = {k: by_key[k] for k in self.order}
        self.calc_code_version = calc_code_version

    def __getitem__(self, key: str) -> MetricSpec:
        return self._specs[key]

    def __iter__(self) -> Iterator[MetricSpec]:
        return iter(self._specs.values())

    def __len__(self) -> int:
        return len(self._specs)

    def keys(self) -> list[str]:
        return list(self._specs)

    def downstream(self, changed: Iterable[str]) -> list[str]:
        """Metrics to recompute, in order, when these field keys (or metric.<key>) change."""
        return graph.downstream(self._deps, [c.removeprefix("metric.") for c in changed])


# --- loading and validation ---------------------------------------------------------------------------------
def _validate(raw: Mapping[str, Any], fn: Callable[..., Any], metric_keys: set[str]) -> MetricSpec:
    key = raw.get("key")
    where = f"metric {key!r}"
    unknown = set(raw) - _SPEC_KEYS
    if unknown:
        raise RegistryError(f"{where}: unknown keys {sorted(unknown)}")
    for required in ("key", "formula", "excel", "unit", "period"):
        if not isinstance(raw.get(required), str) or not raw[required]:
            raise RegistryError(f"{where}: {required} is required")
    period, price = raw["period"], raw.get("price_basis", "none")
    if period not in PERIOD_RULES or price not in PRICE_RULES or raw["unit"] not in UNITS:
        raise RegistryError(f"{where}: bad period, price_basis or unit")
    inputs: dict[str, str] = dict(raw.get("inputs") or {})
    bank_params = tuple(raw.get("bank_params") or ())
    params = tuple(raw.get("params") or ()) + bank_params
    constants = {k: str(v) for k, v in (raw.get("constants") or {}).items()}
    na_as_zero = frozenset(raw.get("na_as_zero") or ())
    display = raw.get("display")
    if display is not None and (not isinstance(display, Mapping) or display.get("unit") not in DISPLAY_UNITS
                                or display.get("rounding") not in DISPLAY_ROUNDING
                                or not isinstance(display.get("dp"), int) or display["dp"] < 0):
        raise RegistryError(f"{where}: display needs unit {sorted(DISPLAY_UNITS)}, dp >= 0, rounding "
                            f"{sorted(DISPLAY_ROUNDING)}")

    for alternatives in inputs.values():
        first, *derived = alternatives.split("|")
        if derived and (first.startswith(("metric.", "case.")) or any(not d.startswith("metric.") for d in derived)):
            raise RegistryError(f"{where}: alternatives are a printed field, then derived metrics: {alternatives!r}")
    for key_ in (alt for k in inputs.values() for alt in k.split("|")):
        base, _, suffix = key_.partition("@")
        if suffix and SUFFIXES.get(suffix) != period:
            raise RegistryError(f"{where}: @{suffix} needs period {SUFFIXES.get(suffix, '?')}")
        if base.startswith("metric."):
            if base[len("metric."):] not in metric_keys:
                raise RegistryError(f"{where}: unknown metric input {base!r}")
        elif base.startswith("case."):
            if base not in CASE_INPUTS:
                raise RegistryError(f"{where}: unknown case input {base!r}")
        elif not _FIELD_KEY.match(base):
            raise RegistryError(f"{where}: bad input key {base!r}")
    if "case.price" in inputs.values() and price == "none":
        raise RegistryError(f"{where}: case.price needs price_basis both or fresh_issue")
    if not na_as_zero <= set(inputs):
        raise RegistryError(f"{where}: na_as_zero names an unknown argument")

    sig = inspect.signature(fn).parameters
    context = {a for a in sig if a in CONTEXT_ARGS}
    for a in context:
        if period not in CONTEXT_ARGS[a]:
            raise RegistryError(f"{where}: argument {a!r} is not available with period {period}")
    supplied = set(inputs) | context | set(params) | set(constants)
    if overlap := set(inputs) & (set(params) | set(constants)):
        raise RegistryError(f"{where}: {sorted(overlap)} declared twice")
    for a, p in sig.items():
        if a not in supplied and p.default is inspect.Parameter.empty:
            raise RegistryError(f"{where}: function argument {a!r} is not supplied")
    if extra := supplied - set(sig):
        raise RegistryError(f"{where}: function has no argument {sorted(extra)}")

    excel = raw["excel"]
    placeholders = set(_PLACEHOLDER.findall(excel))
    if not excel.startswith("=") or placeholders - supplied:
        raise RegistryError(f"{where}: Excel placeholder not an argument: {sorted(placeholders - supplied)}")
    if missing := set(inputs) - placeholders:
        raise RegistryError(f"{where}: Excel placeholder missing for {sorted(missing)}")

    return MetricSpec(key=key, formula=raw["formula"], excel=excel, unit=raw["unit"], period=period,
                      price_basis=price, inputs=inputs, func=fn, na_as_zero=na_as_zero, params=params,
                      constants=constants, note=raw.get("note"), display=display, optional_params=frozenset(bank_params),
                      definition_source=raw.get("definition_source"),
                      skip_if_missing=bool(raw.get("skip_if_missing")))


def build_registry(raw: Mapping[str, Any], functions: Mapping[str, Callable[..., Any]] | None = None,
                   *, require_all: bool = True) -> Registry:
    """Validate a parsed catalogue against the functions. require_all: every function must be in the catalogue."""
    functions = registered_functions() if functions is None else functions
    entries = raw.get("metrics")
    if not isinstance(entries, list) or not entries:
        raise RegistryError("catalogue has no metrics")
    keys = [e.get("key") for e in entries]
    if len(set(keys)) != len(keys):
        raise RegistryError("duplicate metric key in catalogue")
    specs = []
    for entry in entries:
        if entry.get("key") not in functions:
            raise RegistryError(f"metric {entry.get('key')!r} has no function")
        specs.append(_validate(entry, functions[entry["key"]], set(keys)))
    if require_all and (orphans := set(functions) - set(keys)):
        raise RegistryError(f"functions without a catalogue entry: {sorted(orphans)}")
    return Registry(specs, str(raw.get("calc_code_version", "0")))


@lru_cache(maxsize=4)
def load_registry(path: str | None = None) -> Registry:
    raw = yaml.safe_load(Path(path or CATALOGUE).read_text(encoding="utf-8"))
    return build_registry(raw)
