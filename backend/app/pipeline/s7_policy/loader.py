"""
Safe-loads catalogue/policy_rules.yaml into versioned rule objects.

yaml.safe_load only (no Python tags), then a strict schema: known keys, an operator from the evaluator's fixed set,
a known price-band handling, on_missing that is never Pass or Fail, unique rule IDs, and thresholds written as
quoted strings so YAML never turns them into floats. Rules can never run code.

- Optional rule keys: years_basis (all_gt: "primary", the default, or "as_presented": a year the offer document
  presents only on the other basis counts, with a note); alternative ({when: "<field> == <literal>", input, note}:
  another input when a reviewer-set field says so, e.g. the shorter profitability record for a tech-led issuer);
  evidence (checklist: the offer document sections the reviewer opens).
- checklist: a qualitative condition (litigation, defaults, track record, ...): always Manual review, with links to
  its evidence; threshold may be empty.
- Bank limits (decision 15 Dec 2026): the overlay's bank_limits ({name: {value, clause}}, names in
  BANK_LIMIT_PARAMS) are the percentages of the bank's own limits; they reach the calculations as bank_params.
- Bank overlay (decision 14 Dec 2026): the bank's own policy values and clause citations are confidential, so they
  live in a private YAML (settings.policy_overlay, under data/private) merged over this file: rules by id (keys
  replaced, new ids appended), policy_version and rules_version replaced. boards: {SME: [partial rules by id]}
  applies on top for a case of that board type. The committed file keeps the problem statement's thresholds.

Inputs:   YAML file
Outputs:  RuleSet (Rule objects); PolicyRule rows through to_records
Tests:    yaml.safe_load only; unknown operator rejected (tests/test_policy.py)
Design:   docs/design.md §4.8
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from app.models.policy_rule import PolicyRule
from app.pipeline.s5_validate.availability import parse_rule as parse_condition

CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue" / "policy_rules.yaml"
OPERATORS = frozenset({"gte", "gt", "lte", "lt", "all_gt", "rating_at_least", "monitoring_condition", "checklist"})
PRICE_BANDS = frozenset({"none", "both", "both_if_fresh_issue", "both_lower_worst_case", "both_before_allotment"})
ON_MISSING = frozenset({"manual_review", "conditional"})
UNCONFIRMED = "UNCONFIRMED"
_RULE_KEYS = frozenset({"id", "description", "clause", "input", "operator", "threshold", "price_band", "on_missing"})
_OPTIONAL_KEYS = frozenset({"years_basis", "alternative", "evidence"})
YEARS_BASES = frozenset({"primary", "as_presented"})


class PolicyLoadError(ValueError):
    """The policy rules file is unsafe or does not match the schema. Nothing is loaded."""


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    clause: str
    input: str
    operator: str
    threshold: Mapping[str, Any]        # as written in the YAML (strings), JSON-safe
    price_band: str
    on_missing: str
    years_basis: str = "primary"
    alternative: Mapping[str, str] | None = None
    evidence: tuple[str, ...] = ()

    @property
    def value(self) -> Decimal | None:
        raw = self.threshold.get("value")
        return None if raw is None else Decimal(raw)


@dataclass(frozen=True)
class RuleSet:
    rules_version: str
    policy_version: str
    rules: tuple[Rule, ...]
    bank_limits: tuple[tuple[str, Decimal, str], ...] = ()     # (parameter, value, clause): the overlay's

    def bank_limit(self, name: str) -> tuple[Decimal, str] | None:
        return next(((v, c) for n, v, c in self.bank_limits if n == name), None)

    @property
    def confirmed(self) -> bool:
        """False while the bank's policy extract is unconfirmed: the conclusion is capped at Manual review."""
        return bool(self.policy_version) and self.policy_version.upper() != UNCONFIRMED

    def __getitem__(self, rule_id: str) -> Rule:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        raise KeyError(rule_id)


def _rule(raw: Any) -> Rule:
    if not isinstance(raw, dict):
        raise PolicyLoadError("each rule must be a mapping")
    where = f"rule {raw.get('id')!r}"
    if unknown := set(raw) - _RULE_KEYS - _OPTIONAL_KEYS:
        raise PolicyLoadError(f"{where}: unknown keys {sorted(unknown)}")
    if missing := _RULE_KEYS - set(raw):
        raise PolicyLoadError(f"{where}: missing keys {sorted(missing)}")
    for key in ("id", "description", "clause", "input", "operator", "price_band", "on_missing"):
        if not isinstance(raw[key], str) or not raw[key]:
            raise PolicyLoadError(f"{where}: {key} must be a non-empty string")
    if raw["operator"] not in OPERATORS:
        raise PolicyLoadError(f"{where}: operator {raw['operator']!r} is not in the fixed set")
    if raw["price_band"] not in PRICE_BANDS:
        raise PolicyLoadError(f"{where}: unknown price_band {raw['price_band']!r}")
    if raw["on_missing"] not in ON_MISSING:
        raise PolicyLoadError(f"{where}: on_missing must be one of {sorted(ON_MISSING)}")
    threshold = raw["threshold"]
    if not isinstance(threshold, dict):
        raise PolicyLoadError(f"{where}: threshold must be a mapping")
    if raw.get("years_basis", "primary") not in YEARS_BASES:
        raise PolicyLoadError(f"{where}: years_basis must be one of {sorted(YEARS_BASES)}")
    alt = raw.get("alternative")
    if alt is not None:
        if not isinstance(alt, dict) or set(alt) != {"when", "input", "note"} or not all(
                isinstance(v, str) and v for v in alt.values()):
            raise PolicyLoadError(f"{where}: alternative needs when, input and note (strings)")
        try:
            parse_condition(alt["when"])
        except ValueError as exc:
            raise PolicyLoadError(f"{where}: alternative condition: {exc}") from exc
    evidence = raw.get("evidence", [])
    if not isinstance(evidence, list) or not all(isinstance(e, str) and e for e in evidence):
        raise PolicyLoadError(f"{where}: evidence must be a list of section names")
    if raw["operator"] == "checklist":
        pass                                            # a qualitative condition: no threshold to check
    elif raw["operator"] == "rating_at_least":
        if not isinstance(threshold.get("rating"), str) or not isinstance(threshold.get("outlook_in"), list):
            raise PolicyLoadError(f"{where}: rating_at_least needs rating and outlook_in")
    else:
        value = threshold.get("value")
        if not isinstance(value, str):
            raise PolicyLoadError(f"{where}: threshold value must be a quoted string, got {type(value).__name__}")
        try:
            Decimal(value)
        except InvalidOperation as exc:
            raise PolicyLoadError(f"{where}: threshold value {value!r} is not a number") from exc
    return Rule(**{k: raw[k] for k in _RULE_KEYS - {"threshold"}}, threshold=dict(threshold),
                years_basis=raw.get("years_basis", "primary"), alternative=dict(alt) if alt else None,
                evidence=tuple(evidence))


def _safe(text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"invalid YAML: {exc}") from exc


def _merge_rules(rules: list[dict], changes: Any, where: str) -> list[dict]:
    """Rules by id: a known id has the given keys replaced, an unknown one is appended whole."""
    if not isinstance(changes, list) or not all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in changes):
        raise PolicyLoadError(f"{where}: a list of rules, each with an id")
    out = [dict(r) for r in rules]
    for change in changes:
        hit = next((r for r in out if r.get("id") == change["id"]), None)
        if hit is None:
            out.append(dict(change))
        else:
            hit.update(change)
    return out


def merge(base: Mapping[str, Any], overlay: Mapping[str, Any] | None, board: str | None = None) -> dict[str, Any]:
    """The committed rules, the bank's overlay over them, then the overrides for the case's board type."""
    raw = dict(base)
    boards: dict[str, Any] = dict(raw.pop("boards", None) or {})
    if overlay:
        if not isinstance(overlay, Mapping):
            raise PolicyLoadError("the policy overlay must be a mapping")
        if unknown := set(overlay) - {"rules_version", "policy_version", "rules", "boards", "bank_limits"}:
            raise PolicyLoadError(f"policy overlay: unknown keys {sorted(unknown)}")
        raw["rules"] = _merge_rules(raw.get("rules") or [], overlay.get("rules", []), "policy overlay rules")
        for key in ("rules_version", "policy_version", "bank_limits"):
            if key in overlay:
                raw[key] = overlay[key]
        for name, changes in (overlay.get("boards") or {}).items():
            boards[name] = [*(boards.get(name) or []), *changes]
    if board and board in boards:
        raw["rules"] = _merge_rules(raw["rules"], boards[board], f"board {board}")
        raw["rules_version"] = f"{raw.get('rules_version')}/{board}"
    return raw


def parse_rules(text: str, overlay: str | None = None, board: str | None = None) -> RuleSet:
    raw = _safe(text)
    if isinstance(raw, dict):
        raw = merge(raw, _safe(overlay) if overlay else None, board)
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list) or not raw["rules"]:
        raise PolicyLoadError("policy rules file has no rules")
    for key in ("rules_version", "policy_version"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise PolicyLoadError(f"{key} must be a non-empty string")
    rules = tuple(_rule(r) for r in raw["rules"])
    ids = [r.id for r in rules]
    if len(set(ids)) != len(ids):
        raise PolicyLoadError(f"duplicate rule id in {ids}")
    return RuleSet(raw["rules_version"], raw["policy_version"], rules, _bank_limits(raw.get("bank_limits")))


# The bank's own limit percentages (decision 15 Dec 2026), named as the calculations' bank_params; values and
# clauses come only from the bank's private overlay.
BANK_LIMIT_PARAMS = frozenset({"direct_cme_pct", "total_cme_pct", "single_ipo_pct", "mainboard_ipo_pct",
                               "sme_ipo_pct", "single_borrower_pct", "group_borrower_pct"})


def _bank_limits(raw: Any) -> tuple[tuple[str, Decimal, str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, Mapping):
        raise PolicyLoadError("bank_limits must map a limit name to {value, clause}")
    out = []
    for name, spec in sorted(raw.items()):
        if name not in BANK_LIMIT_PARAMS:
            raise PolicyLoadError(f"unknown bank limit {name!r}; known: {sorted(BANK_LIMIT_PARAMS)}")
        if not isinstance(spec, Mapping) or not isinstance(spec.get("clause"), str) or not spec["clause"]:
            raise PolicyLoadError(f"bank limit {name}: needs a value and a clause")
        if not isinstance(spec.get("value"), str):
            raise PolicyLoadError(f"bank limit {name}: value must be a quoted decimal, e.g. '0.15'")
        try:
            value = Decimal(spec["value"])
        except InvalidOperation as e:
            raise PolicyLoadError(f"bank limit {name}: value {spec['value']!r} is not a number") from e
        if not 0 < value < 1:
            raise PolicyLoadError(f"bank limit {name}: value must be between 0 and 1")
        out.append((name, value, spec["clause"]))
    return tuple(out)


def load_rules(path: str | Path | None = None, *, board: str | None = None,
               overlay: str | Path | None = None) -> RuleSet:
    """The committed rules (or `path`), merged with the bank's overlay (`overlay`, else settings.policy_overlay
    when that file exists) and the overrides for `board` (Mainboard or SME)."""
    from app.config import settings

    over = Path(overlay) if overlay else (Path(settings.policy_overlay) if settings.policy_overlay else None)
    text = over.read_text(encoding="utf-8") if over and over.is_file() else None
    return parse_rules(Path(path or CATALOGUE).read_text(encoding="utf-8"), text, board)


def to_records(ruleset: RuleSet, *, created_by: str = "system:s7_policy") -> list[PolicyRule]:
    """Append-only Policy Rule rows for one rules version."""
    return [PolicyRule(rules_version=ruleset.rules_version, policy_version=ruleset.policy_version, rule_id=r.id,
                       description=r.description, clause=r.clause, input_ref=r.input, operator=r.operator,
                       threshold=dict(r.threshold), price_band=r.price_band, on_missing=r.on_missing,
                       created_by=created_by)
            for r in ruleset.rules]
