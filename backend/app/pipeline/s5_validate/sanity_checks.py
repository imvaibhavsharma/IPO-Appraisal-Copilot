"""
Sanity checks on issue terms against SEBI structural rules. Catches OCR misreads early; never auto-corrects.

Three checks on the resolved issue fields:
  price_band_cap   floor > 0, floor <= cap, and cap <= 120% of floor (a fixed price has floor == cap)
  min_application  Mainboard only: lot size is a whole number and lot size x cap falls in the SEBI minimum
                   application range of ₹10,000–15,000 (assumption, design §14.1); SME: Not applicable
  issue_size       a stated issue size (e.g. "₹852.18 crore" in the price band ad) equals OFS shares x cap plus
                   the fresh issue amount, within half the stated figure's rounding unit
A check whose input is missing, Not available or in conflict is Not checked: the Missing field or Conflict
exception already covers that field. A Fail becomes a Low confidence exception (Medium, blocking until a reviewer
confirms) linking every field involved; the values themselves are never changed.

Inputs:   resolved issue fields as engine Values (with record refs), the case's IPO type, optional stated size
Outputs:  SanityResult per check; sanity_exceptions() gives Exception record content for each Fail
Tests:    tests/test_sanity_checks.py: band cap <= 120% of floor; Mainboard lot x upper band in the minimum
          application range (Tonbo: 21 x 700 = 14,700); issue size = offer shares x upper band
          (Tonbo: 12,174,046 x 700 = 8,521,832,200)
Design:   docs/design.md §16.1 (sanity checks on issue terms), §9.2; idea-phase deck slide 9 (item 5)
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.models.enums import ExceptionType, IpoType, IssueType, Severity
from app.pipeline.s6_calculate.engine import Value

MAX_CAP_TO_FLOOR = Decimal("1.2")
MIN_APPLICATION_RANGE = (Decimal("10000"), Decimal("15000"))      # SEBI ICDR, Mainboard (design §14.1)

LOWER, UPPER, LOT = "issue.price_band_lower", "issue.price_band_upper", "issue.lot_size"
TYPE, OFS, FRESH = "issue.type", "issue.ofs_shares", "issue.fresh_issue_amount"


class CheckStatus(StrEnum):
    PASS = "Pass"
    FAIL = "Fail"
    NOT_CHECKED = "Not checked"             # an input is missing, Not available or in conflict
    NOT_APPLICABLE = "Not applicable"       # the check does not apply to this issue


@dataclass(frozen=True)
class SanityResult:
    check_id: str
    description: str
    status: CheckStatus
    reason: str
    fields: tuple[str, ...]                                     # field keys involved
    refs: tuple[tuple[str, int], ...] = ()                      # (record_id, version) of those fields
    observed: dict[str, str] = field(default_factory=dict)      # values as plain strings, for the report

    def exception(self) -> dict[str, Any] | None:
        """Exception record content (design §9.2) for a failed check; None otherwise."""
        if self.status != CheckStatus.FAIL:
            return None
        return {
            "type": ExceptionType.LOW_CONFIDENCE,
            "severity": Severity.MEDIUM,
            "blocking": True,
            "linked_records": [{"record_type": "field", "record_id": rid, "version": ver} for rid, ver in self.refs],
            "description": f"Sanity check failed ({self.description}): {self.reason}. Confirm the values against "
                           f"the source; nothing was changed automatically.",
        }


def indian_grouping(n: Decimal) -> str:
    """Indian digit grouping for whole parts: 8521832200 -> 8,52,18,32,200."""
    sign = "-" if n < 0 else ""
    whole, _, frac = f"{abs(n):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    out = ",".join([*groups, tail])
    return sign + out + (f".{frac}" if frac and frac.strip("0") else "")


def _usable(v: Value | None) -> bool:
    return v is not None and isinstance(v.value, Decimal) and not v.conflict and not v.not_applicable


def _refs(*values: Value | None) -> tuple[tuple[str, int], ...]:
    return tuple(v.ref for v in values if v is not None and v.ref is not None)


def _not_checked(check_id: str, description: str, keys: tuple[str, ...], missing: list[str]) -> SanityResult:
    return SanityResult(check_id, description, CheckStatus.NOT_CHECKED,
                        f"input missing, Not available or in conflict: {', '.join(missing)}", keys)


def _band(f: Mapping[str, Value]) -> SanityResult:
    cid, desc, keys = "price_band_cap", "price band cap within 120% of floor", (LOWER, UPPER)
    lower, upper = f.get(LOWER), f.get(UPPER)
    missing = [k for k in keys if not _usable(f.get(k))]
    if missing:
        return _not_checked(cid, desc, keys, missing)
    lo, hi = lower.value, upper.value
    observed = {"floor": str(lo), "cap": str(hi)}
    if lo <= 0:
        status, reason = CheckStatus.FAIL, f"floor price ₹{lo} is not positive"
    elif hi < lo:
        status, reason = CheckStatus.FAIL, f"floor price ₹{lo} is above the cap ₹{hi}"
    else:
        ratio = hi / lo
        observed["cap_to_floor"] = str(ratio)
        if ratio > MAX_CAP_TO_FLOOR:
            status, reason = CheckStatus.FAIL, f"cap ₹{hi} is more than 120% of the floor ₹{lo}"
        else:
            status, reason = CheckStatus.PASS, f"cap ₹{hi} is within 120% of the floor ₹{lo}"
    return SanityResult(cid, desc, status, reason, keys, _refs(lower, upper), observed)


def _min_application(f: Mapping[str, Value], ipo_type: IpoType) -> SanityResult:
    cid, desc, keys = "min_application", "lot size x cap in the minimum application range", (LOT, UPPER)
    if ipo_type != IpoType.MAINBOARD:
        return SanityResult(cid, desc, CheckStatus.NOT_APPLICABLE, "applies to Mainboard issues only", keys)
    lot, upper = f.get(LOT), f.get(UPPER)
    missing = [k for k in keys if not _usable(f.get(k))]
    if missing:
        return _not_checked(cid, desc, keys, missing)
    low, high = MIN_APPLICATION_RANGE
    amount = lot.value * upper.value
    observed = {"lot_size": str(lot.value), "cap": str(upper.value), "application_value": str(amount)}
    if lot.value <= 0 or lot.value != lot.value.to_integral_value():
        status, reason = CheckStatus.FAIL, f"lot size {lot.value} is not a positive whole number of shares"
    elif not low <= amount <= high:
        status = CheckStatus.FAIL
        reason = (f"{indian_grouping(lot.value)} shares x ₹{upper.value} = ₹{indian_grouping(amount)}, outside the minimum "
                  f"application range ₹{indian_grouping(low)}–₹{indian_grouping(high)}")
    else:
        status = CheckStatus.PASS
        reason = f"{indian_grouping(lot.value)} shares x ₹{upper.value} = ₹{indian_grouping(amount)}, within the range"
    return SanityResult(cid, desc, status, reason, keys, _refs(lot, upper), observed)


def _issue_size(f: Mapping[str, Value], stated: Value | None, precision: Decimal) -> SanityResult:
    cid, desc = "issue_size", "stated issue size = OFS shares x cap + fresh issue amount"
    keys = (OFS, UPPER, FRESH, "stated issue size")
    ofs, upper, fresh, kind = f.get(OFS), f.get(UPPER), f.get(FRESH), f.get(TYPE)
    if stated is None or stated.value is None:
        return SanityResult(cid, desc, CheckStatus.NOT_CHECKED, "no stated issue size to compare", keys)
    if kind is None or kind.conflict or kind.value not in set(IssueType):
        return _not_checked(cid, desc, keys, [TYPE])
    needs_fresh = kind.value in (IssueType.FRESH, IssueType.BOTH)
    needs_ofs = kind.value in (IssueType.OFS, IssueType.BOTH)
    required = {UPPER: upper, "stated issue size": stated}
    if needs_ofs:
        required[OFS] = ofs
    if needs_fresh:
        required[FRESH] = fresh
    missing = [k for k, v in required.items() if not _usable(v)]
    if missing:
        return _not_checked(cid, desc, keys, missing)

    computed = (ofs.value * upper.value if needs_ofs else Decimal(0)) + (fresh.value if needs_fresh else Decimal(0))
    tolerance = precision / 2
    diff = abs(computed - stated.value)
    observed = {"computed_issue_size": str(computed), "stated_issue_size": str(stated.value),
                "difference": str(diff), "tolerance": str(tolerance)}
    used = (ofs if needs_ofs else None, upper, fresh if needs_fresh else None, stated)
    if diff > tolerance:
        status = CheckStatus.FAIL
        reason = (f"computed ₹{indian_grouping(computed)} differs from the stated ₹{indian_grouping(stated.value)} by "
                  f"₹{indian_grouping(diff)}, more than the rounding tolerance ₹{indian_grouping(tolerance)}")
    else:
        status = CheckStatus.PASS
        reason = f"computed ₹{indian_grouping(computed)} matches the stated ₹{indian_grouping(stated.value)} within rounding"
    return SanityResult(cid, desc, status, reason, keys, _refs(*used), observed)


def run_sanity_checks(fields: Iterable[Value], *, ipo_type: IpoType, stated_issue_size: Value | None = None,
                      issue_size_precision: Decimal = Decimal(0)) -> list[SanityResult]:
    """Run the three checks. issue_size_precision is the stated figure's rounding unit in INR (0.01 crore =
    100000); the tolerance is half of it, and zero precision means an exact match."""
    if not isinstance(issue_size_precision, Decimal):
        raise TypeError("issue_size_precision is a Decimal, never a float")
    by_key = {v.key: v for v in fields}
    return [
        _band(by_key),
        _min_application(by_key, ipo_type),
        _issue_size(by_key, stated_issue_size, issue_size_precision),
    ]


def sanity_exceptions(results: Iterable[SanityResult]) -> list[dict[str, Any]]:
    """Exception record content for every failed check, in check order."""
    return [e for r in results if (e := r.exception()) is not None]
