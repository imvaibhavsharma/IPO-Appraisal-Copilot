"""
Anchor share of issue/QIB, top-5 concentration, mix by category.

Allocations are the anchor file's rows: {"name", "category", "amount"} with Decimal amounts. Categories are mapped
to MF, Insurer, FPI or Other; anything unrecognised or blank is listed as Other (design §7.2).

Inputs:   anchor fields
Outputs:  Calculated Metric Records (through engine.compute)
Tests:    matches hand calculation from the anchor file (tests/test_calculations.py)
Design:   docs/design.md §7.2
Status:   done (see docs/file-ownership.md)
"""

import re
from decimal import Decimal
from typing import Any

from app.core.decimal_ctx import D
from app.pipeline.s6_calculate.registry import div, metric

_CATEGORIES = [
    ("MF", re.compile(r"\bmutual funds?\b|^mf$|\bamc\b")),
    ("Insurer", re.compile(r"insurance|insurer|assurance")),
    ("FPI", re.compile(r"\bfpi\b|\bfii\b|foreign portfolio|foreign institutional")),
]


def normalise_anchor_category(raw: str | None) -> str:
    text = (raw or "").strip().lower()
    for name, pattern in _CATEGORIES:
        if pattern.search(text):
            return name
    return "Other"


def _amounts(allocations: list[dict[str, Any]]) -> list[Decimal]:
    return [D(a["amount"]) for a in allocations]


@metric("anchor_share_of_issue")
def anchor_share_of_issue(anchor_amount: Decimal, issue_size: Decimal) -> Decimal:
    return div(anchor_amount, issue_size)


@metric("anchor_share_of_qib")
def anchor_share_of_qib(anchor_shares: Decimal, qib_shares: Decimal) -> Decimal:
    return div(anchor_shares, qib_shares)


@metric("anchor_top5_concentration")
def anchor_top5_concentration(allocations: list[dict[str, Any]]) -> Decimal:
    amounts = _amounts(allocations)
    return div(sum(sorted(amounts, reverse=True)[:5], Decimal(0)), sum(amounts, Decimal(0)))


@metric("anchor_mix_mf", "anchor_mix_insurer", "anchor_mix_fpi", "anchor_mix_other")
def anchor_mix(allocations: list[dict[str, Any]], category: str) -> Decimal:
    total = sum(_amounts(allocations), Decimal(0))
    part = sum((D(a["amount"]) for a in allocations if normalise_anchor_category(a.get("category")) == category),
               Decimal(0))
    return div(part, total)
