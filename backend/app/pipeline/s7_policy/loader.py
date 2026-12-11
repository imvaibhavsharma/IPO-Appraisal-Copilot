"""
Safe-loads catalogue/policy_rules.yaml into versioned rule objects.

yaml.safe_load only (no Python tags), then a strict schema: known keys, an operator from the evaluator's fixed set,
a known price-band handling, on_missing that is never Pass or Fail, unique rule IDs, and thresholds written as
quoted strings so YAML never turns them into floats. Rules can never run code.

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

CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue" / "policy_rules.yaml"
OPERATORS = frozenset({"gte", "gt", "lte", "lt", "all_gt", "rating_at_least", "monitoring_condition"})
PRICE_BANDS = frozenset({"none", "both", "both_if_fresh_issue", "both_lower_worst_case", "both_before_allotment"})
ON_MISSING = frozenset({"manual_review", "conditional"})
UNCONFIRMED = "UNCONFIRMED"
_RULE_KEYS = frozenset({"id", "description", "clause", "input", "operator", "threshold", "price_band", "on_missing"})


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

    @property
    def value(self) -> Decimal | None:
        raw = self.threshold.get("value")
        return None if raw is None else Decimal(raw)


@dataclass(frozen=True)
class RuleSet:
    rules_version: str
    policy_version: str
    rules: tuple[Rule, ...]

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
    if unknown := set(raw) - _RULE_KEYS:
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
    if raw["operator"] == "rating_at_least":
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
    return Rule(**{k: raw[k] for k in _RULE_KEYS - {"threshold"}}, threshold=dict(threshold))


def parse_rules(text: str) -> RuleSet:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"invalid YAML: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list) or not raw["rules"]:
        raise PolicyLoadError("policy rules file has no rules")
    for key in ("rules_version", "policy_version"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise PolicyLoadError(f"{key} must be a non-empty string")
    rules = tuple(_rule(r) for r in raw["rules"])
    ids = [r.id for r in rules]
    if len(set(ids)) != len(ids):
        raise PolicyLoadError(f"duplicate rule id in {ids}")
    return RuleSet(raw["rules_version"], raw["policy_version"], rules)


def load_rules(path: str | Path | None = None) -> RuleSet:
    return parse_rules(Path(path or CATALOGUE).read_text(encoding="utf-8"))


def to_records(ruleset: RuleSet, *, created_by: str = "system:s7_policy") -> list[PolicyRule]:
    """Append-only Policy Rule rows for one rules version."""
    return [PolicyRule(rules_version=ruleset.rules_version, policy_version=ruleset.policy_version, rule_id=r.id,
                       description=r.description, clause=r.clause, input_ref=r.input, operator=r.operator,
                       threshold=dict(r.threshold), price_band=r.price_band, on_missing=r.on_missing,
                       created_by=created_by)
            for r in ruleset.rules]
