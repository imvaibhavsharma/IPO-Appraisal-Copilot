"""
Evaluates R1–R7 with a fixed operator set and band handling; uncertain input → Manual review.

- Operators (no code, no eval): gte, gt, lte, lt, all_gt, rating_at_least, monitoring_condition.
- Band handling: none; both (Pass at both, Conditional if only one band passes, Fail at neither);
  both_if_fresh_issue (as both when the metric is band-dependent, else one value); both_lower_worst_case (Pass if
  the lower band passes, Conditional if only the upper band does); both_before_allotment (shown at both bands).
- A missing input gives the rule's on_missing status (Manual review or Conditional, never Pass or Fail). An
  uncertain input (open conflict, low confidence, NM metric, unreadable rating) gives Manual review.
- monitoring_condition is always Conditional, never Pass.
- R1 tests long-term ratings only (term: long), the lowest applying; short-term ratings are listed, not
  tested. A rating whose term or rated instrument is not stated gives Manual review. Its age runs from the
  rating date, else from the date the source states it as current (as_on); over the configured age, or
  after the as-of, gives Manual review. The reason names agency, grade, outlook, instrument and date basis.
- Rules run on the consolidated basis; where standalone data exists and gives another status, the difference is
  written into the reason for the reviewer.
- all_gt with years_basis as_presented (R3, decision 14 Dec 2026): a full year the offer document presents only on
  the other basis (Tonbo FY24, standalone) counts, and the reason names the year and its basis. With "primary" it
  is shown beside the counted years and the rule gives its on_missing status.
- alternative: when its condition holds on a resolved field (issuer.tech_led == yes, set by a reviewer), the rule
  reads the alternative input instead, and the reason carries its note. An unresolved condition field leaves the
  rule as written.
- checklist: a qualitative condition, always Manual review, never Pass; its evidence is the offer document's pages
  in the rule's sections (inputs_used kind "section"), so the reviewer opens them in one click.

Inputs:   rules, metrics, fields
Outputs:  RuleResult per rule, field names matching the Compliance Test Record
Tests:    uncertain input never returns Pass or Fail (tests/test_policy.py)
Design:   docs/design.md §8
Status:   done (see docs/file-ownership.md)
"""

import operator
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from app.config import settings
from app.core.errors import NormalisationError
from app.models.enums import MetricExceptionStatus, PeriodType, PriceBasis, ReportingBasis, RuleStatus
from app.pipeline.s5_validate.availability import evaluate_rule as evaluate_condition
from app.pipeline.s5_validate.availability import parse_rule as parse_condition
from app.pipeline.s5_validate.normalise import comparable_for_growth
from app.pipeline.s6_calculate.engine import MetricResult, Results, Value
from app.pipeline.s6_calculate.registry import Registry, load_registry
from app.pipeline.s7_policy import rating_scale
from app.pipeline.s7_policy.loader import Rule, RuleSet

COMPARE: dict[str, Callable[[Any, Any], bool]] = {"gte": operator.ge, "gt": operator.gt, "lte": operator.le,
                                                  "lt": operator.lt}
NA = ReportingBasis.NOT_APPLICABLE
_LAST_N_FY = re.compile(r"^(?P<key>[a-z_]+\.[a-z0-9_]+)_last_(?P<n>\d+)_fy$")


@dataclass(frozen=True)
class RuleResult:
    """One Compliance Test Record's content (same field names), before it is stored."""
    rule_id: str
    rule_description: str
    policy_clause: str
    policy_version: str
    rules_version: str
    threshold: dict[str, Any]
    actual_value: dict[str, Any]
    status: RuleStatus
    status_reason: str
    reporting_basis: ReportingBasis
    inputs_used: list[dict[str, Any]] = field(default_factory=list)
    deviation_reference: str | None = None
    deviation_approved_by: str | None = None


class _Outcome:
    def __init__(self, status: RuleStatus, reason: str, actual: dict[str, Any] | None = None,
                 used: list[dict[str, Any]] | None = None):
        self.status, self.reason, self.actual, self.used = status, reason, actual or {}, used or []


def _missing(rule: Rule, what: str) -> _Outcome:
    status = RuleStatus.CONDITIONAL if rule.on_missing == "conditional" else RuleStatus.MANUAL_REVIEW
    return _Outcome(status, f"{what}; on missing input the rule gives {status.value}")


def _uncertain(what: str) -> _Outcome:
    return _Outcome(RuleStatus.MANUAL_REVIEW, f"uncertain input: {what}")


def _field_ref(v: Value) -> dict[str, Any]:
    return {"kind": "field", "key": v.key, "record_id": v.ref[0] if v.ref else None,
            "version": v.ref[1] if v.ref else None}


def _rating_label(e: dict[str, Any], text: str) -> str:
    """'Crisil Ratings Limited BBB+/Stable, long-term bank facilities': agency, rating as printed, instrument."""
    head = " ".join(x for x in (e.get("agency"), text) if x)
    return f"{head}, {e['instrument']}" if e.get("instrument") else head


def _dated(e: dict[str, Any]) -> str:
    """Which date the age is measured from: the rating action date, else the date the source states it as current."""
    if e.get("date"):
        return f"rating dated {e['date']:%d %b %Y}"
    return f"rating date not printed; stated as current as on {e['as_on']:%d %b %Y}" + (
        f" ({e['as_on_source']})" if e.get("as_on_source") else "")


class _Evaluator:
    def __init__(self, rules: RuleSet, metrics: Results, fields: Iterable[Value], as_of: date,
                 uncertain_keys: Iterable[str], registry: Registry, rating_max_age_days: int,
                 evidence: Mapping[str, list[dict[str, Any]]] | None = None):
        self.rules, self.metrics, self.as_of = rules, metrics, as_of
        self.evidence = dict(evidence or {})
        self.fields: dict[str, list[Value]] = {}
        for v in fields:
            self.fields.setdefault(v.key, []).append(v)
        self.uncertain = set(uncertain_keys)
        self.uncertain_metrics = set(registry.downstream(self.uncertain))
        self.rating_max_age = timedelta(days=rating_max_age_days)

    # --- scalar rules on metrics ------------------------------------------------------------------------------
    def _metric_values(self, name: str, basis: ReportingBasis) -> list[MetricResult]:
        return [r for r in self.metrics.find(name) if r.reporting_basis in (basis, NA)]

    def metric_rule(self, rule: Rule, basis: ReportingBasis) -> _Outcome:
        name = rule.input.removeprefix("metric.")
        if name in self.uncertain_metrics:
            return _uncertain(f"{rule.input} depends on a field under review")
        results = self._metric_values(name, basis)
        if not results:
            return _missing(rule, f"{rule.input} not computed")
        used = [{"kind": "metric", "key": name, "price_basis": r.price_basis.value,
                 "value": None if r.value is None else str(r.value)} for r in results]
        actual = {(r.price_basis.value if r.price_basis != PriceBasis.NONE else "value"):
                  (str(r.value) if r.value is not None else r.status.value) for r in results}
        unsupported = [r for r in results if r.status == MetricExceptionStatus.UNSUPPORTED]
        if unsupported:
            out = _missing(rule, f"{rule.input}: {unsupported[0].note or 'missing input'}")
            return _Outcome(out.status, out.reason, actual, used)
        if bad := [r for r in results if r.status != MetricExceptionStatus.NONE]:
            return _Outcome(RuleStatus.MANUAL_REVIEW, f"uncertain input: {rule.input} is {bad[0].status.value}",
                            actual, used)

        if rule.operator == "monitoring_condition":
            return _Outcome(RuleStatus.CONDITIONAL, "Monitoring condition after purchase: sell trigger at "
                            + ", ".join(f"{k} {v}" for k, v in actual.items())
                            + "; final trigger set from the acquisition price after allotment", actual, used)

        compare = COMPARE[rule.operator]
        passes = {r.price_basis: compare(r.value, rule.value) for r in results}
        return _Outcome(*self._band_status(rule, passes), actual, used)

    @staticmethod
    def _band_status(rule: Rule, passes: dict[PriceBasis, bool]) -> tuple[RuleStatus, str]:
        if set(passes) == {PriceBasis.NONE}:
            ok = passes[PriceBasis.NONE]
            return (RuleStatus.PASS, "meets the threshold") if ok else (RuleStatus.FAIL, "breaches the threshold")
        lower, upper = passes.get(PriceBasis.LOWER), passes.get(PriceBasis.UPPER)
        if lower is None or upper is None:
            return RuleStatus.MANUAL_REVIEW, "a price-band end is missing"
        if rule.price_band == "both_lower_worst_case":
            if lower:
                return RuleStatus.PASS, "meets the threshold at the lower band (worst case)"
            if upper:
                return RuleStatus.CONDITIONAL, "meets the threshold at the upper band only"
            return RuleStatus.FAIL, "breaches the threshold at both bands"
        if lower and upper:
            return RuleStatus.PASS, "meets the threshold at both bands"
        if not lower and not upper:
            return RuleStatus.FAIL, "breaches the threshold at both bands"
        return RuleStatus.CONDITIONAL, f"meets the threshold at the {'upper' if upper else 'lower'} band only"

    # --- all_gt over the last n full years ------------------------------------------------------------------------
    def years_rule(self, rule: Rule, basis: ReportingBasis) -> _Outcome:
        m = _LAST_N_FY.match(rule.input)
        if not m:
            return _uncertain(f"{rule.input} is not a supported input")
        key, n = m["key"], int(m["n"])
        if key in self.uncertain:
            return _uncertain(f"{key} is under review")
        values = [v for v in self.fields.get(key, []) if v.basis in (basis, NA) and v.period is not None]
        full = sorted((v for v in values if v.period.type == PeriodType.FULL_YEAR), key=lambda v: v.period.end)
        stubs = [v for v in values if v.period.type == PeriodType.STUB]
        if not full:
            return _missing(rule, f"no full-year {key}")
        if len({v.period.end for v in full}) != len(full) or any(v.conflict for v in full):
            return _uncertain(f"{key} has conflicting values")
        last = full[-n:]
        actual = {v.period.label: (None if v.value is None else str(v.value)) for v in last}
        used = [_field_ref(v) for v in last]
        if len(last) < n or any(v.value is None for v in last):
            reason = f"needs {key} for {n} full years, found {sum(v.value is not None for v in last)}"
            earlier = sorted((v for v in self.fields.get(key, []) if v.basis not in (basis, NA) and v.value is not None
                              and v.period is not None and v.period.type == PeriodType.FULL_YEAR
                              and v.period.end < last[0].period.end), key=lambda v: v.period.end)[-(n - len(last)):]
            if earlier and basis != NA and rule.years_basis == "as_presented" and len(earlier) == n - len(last) \
                    and all(v.value is not None for v in last):
                return self._as_presented(rule, basis, sorted([*earlier, *last], key=lambda v: v.period.end), n,
                                          key, stubs)
            if earlier and basis != NA:
                other = earlier[0].basis.value
                above = all(v.value > rule.value for v in earlier)
                quoted = "; ".join(f"{v.period.label} {other.lower()} {v.printed or v.value}"
                                   + (f", {v.cite}" if v.cite else "") for v in earlier)
                reason += (f" on the {basis.value} basis; {', '.join(v.period.label for v in earlier)} reported only "
                           f"on the {other} basis ({'above' if above else 'not above'} {rule.value} there: {quoted}): "
                           f"a reviewer decides whether the track record may combine bases")
                # Shown beside the counted years, labelled with its basis, so the reviewer opens it in one click;
                # it is not counted towards the rule.
                actual.update({f"{v.period.label} ({other})": str(v.value) for v in earlier})
                used += [{**_field_ref(v), "basis": other, "counted": False} for v in earlier]
            out = _missing(rule, reason)
            return _Outcome(out.status, out.reason, actual, used)
        if not all(comparable_for_growth(a.period, b.period) for a, b in zip(last, last[1:], strict=False)):
            return _Outcome(RuleStatus.MANUAL_REVIEW, f"the last {n} full years are not consecutive", actual, used)
        ok = all(v.value > rule.value for v in last)
        status, reason = ((RuleStatus.PASS, f"above {rule.value} in each of the last {n} full years") if ok else
                          (RuleStatus.FAIL, "not above the threshold in "
                           + ", ".join(v.period.label for v in last if not v.value > rule.value)))
        stub_losses = [v.period.label for v in stubs if v.value is not None and v.period.end > last[-1].period.end
                       and not v.value > rule.value]
        if stub_losses:
            reason += f"; note: stub period below the threshold ({', '.join(stub_losses)})"
        return _Outcome(status, reason, actual, used)

    def _as_presented(self, rule: Rule, basis: ReportingBasis, years: list[Value], n: int, key: str,
                      stubs: list[Value]) -> _Outcome:
        """The last n full years, each on the basis the offer document presents it (decision 14 Dec 2026)."""
        actual = {(v.period.label if v.basis in (basis, NA) else f"{v.period.label} ({v.basis.value})"):
                  (None if v.value is None else str(v.value)) for v in years}
        used = [{**_field_ref(v), "basis": v.basis.value} for v in years]
        if not all(comparable_for_growth(a.period, b.period) for a, b in zip(years, years[1:], strict=False)):
            return _Outcome(RuleStatus.MANUAL_REVIEW, f"the last {n} full years are not consecutive", actual, used)
        others = [v for v in years if v.basis not in (basis, NA)]
        note = "; ".join(f"{v.period.label} on the {v.basis.value} basis, as presented in the offer document"
                         for v in others)
        ok = all(v.value > rule.value for v in years)
        status, reason = ((RuleStatus.PASS, f"above {rule.value} in each of the last {n} full years ({note})") if ok
                          else (RuleStatus.FAIL, "not above the threshold in " + ", ".join(
                              v.period.label for v in years if not v.value > rule.value) + f" ({note})"))
        stub_losses = [v.period.label for v in stubs if v.value is not None and v.period.end > years[-1].period.end
                       and not v.value > rule.value]
        if stub_losses:
            reason += f"; note: stub period below the threshold ({', '.join(stub_losses)})"
        return _Outcome(status, reason, actual, used)

    # --- checklist: qualitative conditions --------------------------------------------------------------------
    def checklist_rule(self, rule: Rule) -> _Outcome:
        refs = [ref for section in rule.evidence for ref in self.evidence.get(section, [])]
        where = ", ".join(rule.evidence) or "the offer document"
        found = f"{len(refs)} page(s) in {where}" if refs else f"no pages found in {where}"
        recorded = [v for v in self.fields.get(rule.input, []) if v.value is not None]
        if rule.input in self.uncertain or len({str(v.value) for v in recorded}) > 1 or any(v.conflict for v in recorded):
            return _uncertain(f"{rule.input} is under review")
        if recorded:                                   # the reviewer's recorded judgement on the evidence
            answer = str(recorded[0].value).strip().casefold()
            used = [_field_ref(recorded[0]), *refs]
            if answer == "confirmed":
                return _Outcome(RuleStatus.PASS, f"confirmed by the reviewer from the evidence ({found})",
                                {"reviewer": "confirmed"}, used)
            if answer == "not_met":
                return _Outcome(RuleStatus.FAIL, f"not met, as recorded by the reviewer from the evidence ({found})",
                                {"reviewer": "not_met"}, used)
            return _uncertain(f"{rule.input} reads {recorded[0].value!r}: neither confirmed nor not_met")
        return _Outcome(RuleStatus.MANUAL_REVIEW, f"checklist item: a reviewer confirms it from the evidence ({found})",
                        {}, refs)

    # --- R1 credit rating ---------------------------------------------------------------------------------------
    def rating_rule(self, rule: Rule) -> _Outcome:
        if rule.input in self.uncertain:
            return _uncertain(f"{rule.input} is under review")
        values = self.fields.get(rule.input, [])
        entries: list[Any] = []
        for v in values:
            if v.conflict:
                return _uncertain(f"{rule.input} has a conflict")
            if v.value is not None:
                entries.extend(v.value if isinstance(v.value, list) else [v.value])
        if not entries:
            return _missing(rule, "no credit rating")
        used = [_field_ref(v) for v in values]
        ratings: list[tuple[rating_scale.Rating, dict[str, Any]]] = []
        short: list[str] = []
        for entry in entries:
            e = entry if isinstance(entry, dict) else {"text": str(entry)}
            text = e.get("text", "")
            if e.get("term") == "short":
                short.append(_rating_label(e, text))
                continue
            if e.get("term") != "long":
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"{_rating_label(e, text)}: not stated as a long-term "
                                "rating; R1 tests long-term ratings only", {"ratings": [text]}, used)
            try:
                ratings.append((rating_scale.parse_rating(text), e))
            except NormalisationError:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"unrecognised rating {text!r}", {"ratings": [text]}, used)
        actual: dict[str, Any] = {"ratings": [_rating_label(e, r.raw) for r, e in ratings]}
        if short:
            actual["not_tested"] = short
        tail = f"; not tested (short term): {', '.join(short)}" if short else ""
        if not ratings:
            return _Outcome(RuleStatus.MANUAL_REVIEW, f"no long-term rating{tail}", actual, used)
        for r, e in ratings:
            label = _rating_label(e, r.raw)
            if r.status != rating_scale.ACTIVE:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"rating {r.status}: {label}", actual, used)
            if r.enhanced:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"credit-enhanced rating is not the issuer's own: {label}",
                                actual, used)
            if not e.get("instrument"):
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"rated instrument not stated: {label}", actual, used)
            dated = e.get("date") or e.get("as_on")
            if dated is None:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"rating date unknown: {label}", actual, used)
            if dated > self.as_of:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"{label}: dated {dated}, after the appraisal as-of "
                                f"{self.as_of}", actual, used)
            if self.as_of - dated > self.rating_max_age:
                return _Outcome(RuleStatus.MANUAL_REVIEW, f"{label}: {_dated(e)} is more than "
                                f"{self.rating_max_age.days} days before the appraisal as-of {self.as_of}",
                                actual, used)

        def severity(item: tuple[rating_scale.Rating, dict[str, Any]]) -> tuple[int, int]:
            r = item[0]
            return r.rank, 1 if (r.watch or r.outlook == "Negative") else 0

        lowest, e = max(ratings, key=severity)
        actual["applied"] = lowest.raw
        shown = f"{_rating_label(e, lowest.raw)}; {_dated(e)}{tail}"
        floor = rule.threshold["rating"]
        if not rating_scale.at_least(lowest.grade, floor):
            return _Outcome(RuleStatus.FAIL, f"lowest rating {lowest.grade} is below {floor}: {shown}", actual, used)
        if lowest.watch or lowest.outlook == "Negative":
            return _Outcome(RuleStatus.CONDITIONAL, f"{lowest.grade} with negative outlook or rating watch: {shown}",
                            actual, used)
        if lowest.outlook in rule.threshold["outlook_in"]:
            return _Outcome(RuleStatus.PASS, f"{lowest.grade} {lowest.outlook}, at or above {floor}: {shown}",
                            actual, used)
        return _Outcome(RuleStatus.MANUAL_REVIEW, f"outlook {lowest.outlook or 'not stated'} needs review: {shown}",
                        actual, used)

    # --- dispatch -------------------------------------------------------------------------------------------------
    def outcome(self, rule: Rule, basis: ReportingBasis) -> _Outcome:
        if rule.operator == "checklist":
            return self.checklist_rule(rule)
        if rule.alternative:
            cond = parse_condition(rule.alternative["when"])
            resolved = {k: vs[0].value for k, vs in self.fields.items() if vs and vs[0].value is not None}
            holds, _ = evaluate_condition(cond, resolved)
            if holds:
                alt = replace(rule, input=rule.alternative["input"], alternative=None)
                out = self.outcome(alt, basis)
                return _Outcome(out.status, f"{rule.alternative['note']}: {out.reason}", out.actual, out.used)
        if rule.operator == "rating_at_least":
            return self.rating_rule(rule)
        if rule.operator == "all_gt":
            return self.years_rule(rule, basis)
        if rule.input.startswith("metric."):
            return self.metric_rule(rule, basis)
        return _uncertain(f"{rule.input} cannot be read by operator {rule.operator}")

    def has_basis(self, rule: Rule, basis: ReportingBasis) -> bool:
        if rule.operator == "checklist":
            return False
        m = _LAST_N_FY.match(rule.input)
        key = m["key"] if m else rule.input
        if key.startswith("metric."):
            return any(r.reporting_basis == basis for r in self.metrics.find(key.removeprefix("metric.")))
        return any(v.basis == basis for v in self.fields.get(key, []))

    def evaluate(self, rule: Rule, primary: ReportingBasis) -> RuleResult:
        out = self.outcome(rule, primary)
        reason = out.reason
        basis = primary if self.has_basis(rule, primary) else NA
        for other in (ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE):
            if other != primary and self.has_basis(rule, other):
                alt = self.outcome(rule, other)
                if alt.status != out.status:
                    reason += f"; {other.value} basis: {alt.status.value} ({alt.reason})"
        return RuleResult(rule_id=rule.id, rule_description=rule.description, policy_clause=rule.clause,
                          policy_version=self.rules.policy_version, rules_version=self.rules.rules_version,
                          threshold={"operator": rule.operator, **rule.threshold}, actual_value=out.actual,
                          status=out.status, status_reason=reason, reporting_basis=basis, inputs_used=out.used)


def evaluate_rules(rules: RuleSet, *, metrics: Results, fields: Iterable[Value], as_of: date,
                   uncertain_keys: Iterable[str] = (), registry: Registry | None = None,
                   rating_max_age_days: int | None = None,
                   primary_basis: ReportingBasis = ReportingBasis.CONSOLIDATED,
                   evidence: Mapping[str, list[dict[str, Any]]] | None = None) -> list[RuleResult]:
    """Every rule once, on the primary basis. uncertain_keys: fields with an open conflict or low confidence.
    evidence: section name -> page references of the offer document (checklist rules)."""
    ev = _Evaluator(rules, metrics, fields, as_of, uncertain_keys, registry or load_registry(),
                    settings.rating_max_age_days if rating_max_age_days is None else rating_max_age_days, evidence)
    return [ev.evaluate(rule, primary_basis) for rule in rules.rules]

