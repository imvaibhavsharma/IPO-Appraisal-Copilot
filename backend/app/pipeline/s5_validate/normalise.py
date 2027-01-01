"""
Parses raw text straight to Decimal (never float): Indian and Western grouping, brackets and minus signs as
negatives, dashes and Nil as zero, NA and [●] as Not available, percentages as ratios, footnote markers kept as
notes, rupee-symbol OCR variants, Devanagari digits. Also currency unit notes (₹ lakh / crore / million), day-first
dates and structured periods (FY26 = 1 Apr 2025 to 31 Mar 2026; stubs never mixed with full years).
Anything malformed or ambiguous raises NormalisationError; nothing is guessed.

Inputs:   raw strings from table cells, text and OCR
Outputs:  ParsedNumber, Decimal amounts in INR, date, Period
Tests:    tests/test_normalise.py
Design:   docs/design.md §4.5, §16.2, §16.4
Status:   done (see docs/file-ownership.md)
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from app.core.errors import MissingUnitError, NormalisationError
from app.models.enums import PeriodType


# --- numbers ------------------------------------------------------------------------------------------------
class NumberKind(StrEnum):
    NUMBER = "number"
    PERCENT = "percent"            # value is the ratio: 12.5% -> 0.125
    NIL = "nil"                    # dash or Nil: zero
    NOT_AVAILABLE = "not_available"   # NA, N.A., [●]: no value, never zero


@dataclass(frozen=True)
class ParsedNumber:
    raw: str
    kind: NumberKind
    value: Decimal | None
    notes: tuple[str, ...] = ()


_DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")
_SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_NIL = {"-", "–", "—", "‒", "--", "nil"}
_NA = {"na", "n.a.", "n.a", "n/a", "not available", "not applicable", "[●]", "[•]", "[*]", "●", "*"}
_CURRENCY_PREFIX = re.compile(r"^(₹|rs\.?|inr|`)\s*", re.I)
_GROUPED = re.compile(r"(\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})*,\d{3}|\d+)(\.\d+)?")


def parse_number(raw: str) -> ParsedNumber:
    if not isinstance(raw, str):
        raise TypeError("parse_number takes the raw string, never a float or number")
    s = raw.translate(_DEVANAGARI).replace("−", "-").replace(" ", " ").replace(" ", " ").strip()
    notes: list[str] = []

    m = re.search(f"[{_SUPERSCRIPTS}]+$", s)
    if m:
        notes.append(m.group())
        s = s[: m.start()].rstrip()

    if s.lower() in _NIL:
        return ParsedNumber(raw, NumberKind.NIL, Decimal("0"), tuple(notes))
    if s.lower() in _NA:
        return ParsedNumber(raw, NumberKind.NOT_AVAILABLE, None, tuple(notes))

    s = _CURRENCY_PREFIX.sub("", s)
    if s.lower() in _NA:                                   # e.g. "₹[●]" on an RHP cover
        return ParsedNumber(raw, NumberKind.NOT_AVAILABLE, None, tuple(notes))

    s = re.sub(r"(?<=\d)([*#^†‡]+)(%\)?)$", r"\2\1", s)         # "17.75*%": the symbol before the sign
    m = re.search(r"\s*([*#^†‡]+|(?<=[\d%)])[*#^†‡$@]+)$", s)      # trailing footnote symbols: "9.69%$"
    if m:
        notes.append(m.group(1))
        s = s[: m.start()]
    m = re.match(r"([*#^†‡]+)\s*(?=[\d(])", s)             # or leading ones: "*4.45"
    if m:
        notes.append(m.group(1))
        s = s[m.end():]
    m = re.fullmatch(r"(.*[\d%)])\(([0-9]{1,2}|[a-z]{1,2})\)", s)   # "4,690.80(1)"
    if m:
        notes.append(f"({m.group(2)})")
        s = m.group(1)

    negative = percent = False
    if s.endswith("%"):
        percent, s = True, s[:-1].strip()
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.endswith("%"):
        percent, s = True, s[:-1].strip()
    if s.startswith("-"):
        if negative:
            raise NormalisationError(f"double negative in {raw!r}")
        negative, s = True, s[1:].strip()

    if not _GROUPED.fullmatch(s):
        raise NormalisationError(f"not a number (or ambiguous grouping): {raw!r}")
    value = Decimal(s.replace(",", ""))
    if negative:
        value = -value
    if percent:
        return ParsedNumber(raw, NumberKind.PERCENT, value.scaleb(-2), tuple(notes))
    return ParsedNumber(raw, NumberKind.NUMBER, value, tuple(notes))


# --- currency units -----------------------------------------------------------------------------------------
_SCALES: list[tuple[str, Decimal]] = [
    (r"\bcrores?\b|\bcr\b", Decimal("10000000")),
    (r"\blakhs?\b|\blacs?\b", Decimal("100000")),
    (r"\bmillions?\b|\bmn\b", Decimal("1000000")),
    (r"\bbillions?\b|\bbn\b", Decimal("1000000000")),
    (r"\bthousands?\b|'000", Decimal("1000")),
]
_CURRENCY_MARK = re.compile(r"₹|\brs\b|\binr\b|\brupees?\b", re.I)


def unit_multiplier(unit_note: str | None) -> Decimal | None:
    """Multiplier to rupees from a table's unit note. None when the note gives no currency unit (never assumed)."""
    if not unit_note:
        return None
    low = unit_note.lower()
    found = {mult for pattern, mult in _SCALES if re.search(pattern, low)}
    if len(found) > 1:
        raise NormalisationError(f"conflicting units in note: {unit_note!r}")
    if found:
        return found.pop()
    return Decimal("1") if _CURRENCY_MARK.search(unit_note) else None


def to_base_inr(value: Decimal, unit_note: str | None) -> Decimal:
    mult = unit_multiplier(unit_note)
    if mult is None:
        raise MissingUnitError(f"no currency unit in note {unit_note!r}; raise a Low confidence exception")
    return value * mult


_AMOUNT = re.compile(r"^(?P<num>.*?\d(?:[\d,]*\d)?(?:\.\d+)?)\s*(?P<unit>crores?|cr\.?|lakhs?|lacs?|millions?|mn|"
                     r"billions?|bn|thousands?)?\s*$", re.I)


def parse_amount(raw: str) -> Decimal | None:
    """Rupee amount written with a unit word, e.g. "₹852.18 crore" -> 8521800000.00. None if Not available."""
    m = _AMOUNT.match(raw.strip())
    if not m:
        raise NormalisationError(f"not an amount: {raw!r}")
    parsed = parse_number(m.group("num"))
    if parsed.value is None:
        return None
    unit = (m.group("unit") or "").rstrip(".")
    return parsed.value * (unit_multiplier(unit) if unit else Decimal("1"))


# --- dates --------------------------------------------------------------------------------------------------
_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%d %B %Y",
                 "%d %b %Y", "%d %B, %Y", "%d %b, %Y", "%d-%b-%Y", "%d-%B-%Y", "%d-%b-%y", "%d-%B-%y")


MONTH_PATTERN = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?"
                 r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_ORD = r"(?:st|nd|rd|th)?"
# A printed date inside other text (search case-insensitively; read the match with parse_date).
DATE_PATTERN = (rf"(?:{MONTH_PATTERN}\.?\s*\d{{1,2}}{_ORD}\s*,?\s*(?:19|20)\d{{2}}"
                rf"|\d{{1,2}}\s*{_ORD}\s+{MONTH_PATTERN}\.?\s*,?\s*(?:19|20)\d{{2}}"
                rf"|\d{{1,2}}-{MONTH_PATTERN}-(?:(?:19|20)\d{{2}}|\d{{2}})(?!\d)"          # "30-Jun-26"
                r"|\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2})")


def parse_date(raw: str) -> date:
    """Day-first: 03/04/2026 is 3 April 2026. "30th June 2026", "June 30,2026" and "Sept 30, 2026" read as printed."""
    s = re.sub(r"(\d+)\s*(st|nd|rd|th)\b", r"\1", raw.strip().translate(_DEVANAGARI), flags=re.I)
    s = re.sub(r"\bsept\b", "Sep", re.sub(r"(?<=[a-z])\.", " ", s, flags=re.I), flags=re.I)
    s = re.sub(r"\s+", " ", re.sub(r"\s*,\s*", ", ", s)).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise NormalisationError(f"unrecognised date: {raw!r}")


# --- periods ------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Period:
    type: PeriodType
    start: date | None
    end: date
    months: int | None
    label: str


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _start_of_window(end: date, months: int) -> date:
    m = end.month - months + 1
    y = end.year
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


def fiscal_year(end_year: int, fy_end_month: int = 3) -> Period:
    """Full fiscal year ending in `end_year`. FY label follows the end date (FY26 ends 31 Mar 2026)."""
    end = _month_end(end_year, fy_end_month)
    return Period(PeriodType.FULL_YEAR, _start_of_window(end, 12), end, 12, f"FY{end_year % 100:02d}")


def _stub(end: date, months: int) -> Period:
    if months == 12:
        return fiscal_year(end.year, end.month)
    return Period(PeriodType.STUB, _start_of_window(end, months), end, months, f"{months}M ended {end:%d-%b-%Y}")


def _as_on(end: date) -> Period:
    return Period(PeriodType.AS_ON, None, end, None, f"As at {end:%d-%b-%Y}")


_WORD_MONTHS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_FY = re.compile(r"^(?:fy|f\.y\.|fiscal(?: year)?|financial year)\s*(\d{4}|\d{2})(?:\s*[-–/]\s*(\d{4}|\d{2}))?$")


def parse_period(raw: str, statement: Literal["flow", "stock"] | None = None, fy_end_month: int = 3) -> Period:
    """`statement` resolves a bare column date: "flow" (P&L, cash flow) gives a year or stub ending then,
    "stock" (balance sheet) gives an as-on date."""
    s = re.sub(r"\s+", " ", raw.strip().lower())

    m = _FY.match(s)
    if m:
        first, second = m.group(1), m.group(2)
        if second:
            century = int(first[:2]) * 100 if len(first) == 4 else 2000
            end_year = int(second) if len(second) == 4 else century + int(second)
        else:
            end_year = int(first) if len(first) == 4 else 2000 + int(first)
        return fiscal_year(end_year, fy_end_month)

    m = re.match(r"^(?:the )?(?:financial )?year ended (.+)$", s)
    if m:
        end = parse_date(m.group(1))
        return fiscal_year(end.year, end.month)

    m = re.match(rf"^({'|'.join(_WORD_MONTHS)}|\d{{1,2}})[- ]months?(?: period)? ended (.+)$", s)
    if m:
        months = _WORD_MONTHS.get(m.group(1)) or int(m.group(1))
        return _stub(parse_date(m.group(2)), months)

    m = re.match(r"^as (?:at|on) (.+)$", s)
    if m:
        return _as_on(parse_date(m.group(1)))

    end = parse_date(raw)
    if statement == "stock":
        return _as_on(end)
    if statement == "flow":
        if end != _month_end(end.year, end.month):
            raise NormalisationError(f"period end is not a month end: {raw!r}")
        months = (end.month - fy_end_month) % 12 or 12
        return _stub(end, months)
    raise NormalisationError(f"bare date {raw!r} is ambiguous without the statement type (flow or stock)")


def comparable_for_growth(earlier: Period, later: Period) -> bool:
    """Growth needs two consecutive full years; stubs are never mixed with full years."""
    full = all(p.type == PeriodType.FULL_YEAR and p.months == 12 for p in (earlier, later))
    return full and earlier.end is not None and later.start == earlier.end + timedelta(days=1)
