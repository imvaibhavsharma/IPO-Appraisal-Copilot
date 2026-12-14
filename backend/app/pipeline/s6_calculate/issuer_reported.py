"""
Issuer-reported figures beside non-comparable metrics (design §7, §4.3).

- A field marked `reported_only` in catalogue/fields.yaml is the issuer's own printed figure (for Tonbo, FY25 revenue
  growth 9.55% in risk factor 1, which compares standalone FY24 with consolidated FY25). It is never a calculation
  or rule input: tests check that no calculation or policy rule names it.
- It is shown beside the metric its `shows_beside` names, for the same period, only when that metric is
  `Non-comparable period`: labelled "Issuer-reported", with the caveat "as presented by the issuer; bases differ",
  and its own field record (and so its own citation).
- Code copies the value through; it never recomputes, rounds or compares it.

Inputs:   metric results, resolved field values, catalogue/fields.yaml
Outputs:  {(metric, period label): IssuerReported}
Tests:    tests/test_calculations.py
Design:   docs/design.md §4.3, §7
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from app.models.enums import MetricExceptionStatus
from app.pipeline.s6_calculate.engine import MetricResult, Value

LABEL = "Issuer-reported"
CAVEAT = "as presented by the issuer; bases differ"
_FIELDS = Path(__file__).resolve().parents[2] / "catalogue" / "fields.yaml"


@dataclass(frozen=True)
class IssuerReported:
    metric: str
    period_label: str
    field_key: str
    value: Decimal
    ref: tuple[str, int] | None
    printed: str | None
    label: str = LABEL
    caveat: str = CAVEAT


def reported_only_fields(fields: Iterable[dict[str, Any]] | None = None) -> dict[str, str]:
    """{field key: metric it is shown beside} for every reported_only field in the catalogue."""
    if fields is None:
        fields = yaml.safe_load(_FIELDS.read_text(encoding="utf-8"))["fields"]
    return {f["key"]: f["shows_beside"] for f in fields if f.get("reported_only")}


def beside(metrics: Iterable[MetricResult], values: Iterable[Value],
           catalogue: dict[str, str] | None = None) -> dict[tuple[str, str], IssuerReported]:
    catalogue = reported_only_fields() if catalogue is None else catalogue
    reported: dict[tuple[str, str], Value] = {}
    for v in values:
        if v.key in catalogue and v.period is not None and v.value is not None and not v.conflict:
            reported[(catalogue[v.key], v.period.label)] = v
    out: dict[tuple[str, str], IssuerReported] = {}
    for m in metrics:
        if m.status != MetricExceptionStatus.NON_COMPARABLE_PERIOD or m.period is None:
            continue
        v = reported.get((m.metric, m.period.label))
        if v is not None:
            out[(m.metric, m.period.label)] = IssuerReported(m.metric, m.period.label, v.key, v.value, v.ref,
                                                              v.printed)
    return out
