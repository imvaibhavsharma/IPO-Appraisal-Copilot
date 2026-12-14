"""
LLM writes with placeholders; code fills numbers; post-check rejects unverified numbers and uncited claims.

- Placeholders: {{P<n>}} IDs bound to verified values (a field record or a calculated metric of the frozen
  version, see narrative.py). An unknown ID, or a brace that is not a whole placeholder, blocks the sentence.
- Numbers: the LLM writes none. Outside placeholders, any digit is blocked, and number words (two to twenty,
  hundred, thousand, lakh, crore, million, billion, half, double, twice, triple, dozen) are blocked too, except
  dates and period phrases that match the case's own records (KnownDates, decision 13 Dec 2026): its full fiscal
  years (FY26, FY2026, Fiscal 2026, Fiscal Year 2026, a bare year the case has), "the last three fiscal years"
  when the case has three, a stub as "three months ended June 30, 2026" or "Q1 FY27" when that stub exists, and
  the full dates of its period ends, issue dates and appraisal as-of (June 30, 2026; 30 June 2026). Any other
  date, year or period phrase stays blocked; with no KnownDates, none passes. "one" is allowed ("one of our
  customers") because it is a pronoun far more often than a figure. A unit written right after a placeholder whose
  display already ends with it ("{{P5}}%" for "100.00%") is dropped, never printed twice. After filling, a
  post-check confirms that every number in the final text came from a placeholder's verified display value or
  the case's own dates (format variants of the same value pass because the display text is the only source).
- Citations: each sentence names the PDF page indexes of the passages it relies on; a page outside the passages
  given is blocked. A sentence with neither a placeholder nor a cited page is an uncited claim. A claim word
  (leader, leading, largest, only, first, best, dominant, unique, pioneer, sole, premier, top) needs a cited page
  whose text contains that word; a placeholder alone never supports it.
- Recommendation language (recommend, subscribe, buy, sell, apply for, should invest, worth investing, avoid) is
  blocked: the system never recommends.
- A blocked sentence is never printed; its reasons go to the Narrative guard exception (narrative.py).

Inputs:   narrative draft, verified IDs
Outputs:  safe narrative or NarrativeGuardError (per sentence: GuardedSentence with ok and reasons)
Tests:    tests/test_narrative_guard.py: '34.2%' not in verified data → blocked; unknown placeholder, uncited claim,
          recommendation language, claim word not on the cited page, years allowed
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from app.core.errors import NarrativeGuardError

PLACEHOLDER = re.compile(r"\{\{\s*(P\d+)\s*\}\}")
_FILL = re.compile(r"\{\{\s*(P\d+)\s*\}\}(\s?(?:%|x\b))?")


def _fill(m: re.Match, placeholders: Mapping[str, "Placeholder"]) -> str:
    display, unit = placeholders[m.group(1)].display, m.group(2) or ""
    return display if unit and display.endswith(unit.strip()) else display + unit
_MONTHS = {m: i for i, names in enumerate(
    (("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
     ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
     ("december", "dec")), start=1) for m in names}
_M = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = (rf"(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m1>{_M})\.?,?\s+(?P<y1>\d{{4}})|"
         rf"(?P<m2>{_M})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{{4}}))")
_WORDS = {w: i for i, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                                      "eleven", "twelve"), start=1)}
_COUNT = r"(?P<n>\d{1,2}|" + "|".join(_WORDS) + ")"
_STUB = re.compile(rf"\b{_COUNT}[\s-]+months?\s+(?:period\s+)?ended\s+(?:on\s+)?{_DATE}", re.I)
_FULL_YEARS = re.compile(rf"\b(?:(?:last|past|preceding|previous)\s+)?{_COUNT}\s+(?:fiscal|financial)\s+years\b", re.I)
_A_DATE = re.compile(rf"\b{_DATE}\b", re.I)
_PART = re.compile(r"\b(?P<part>Q[1-4]|H[12])\s+(?:FY\s?(?P<a>\d{2}(?:\d{2})?)|(?:Fiscal|Financial)\s+(?:Year\s+)?"
                   r"(?P<b>\d{4}))\b", re.I)
_FY = re.compile(r"\b(?:FY\s?(?P<a>\d{2}(?:\d{2})?)|(?:Fiscal|Financial)\s+(?:Year\s+)?(?P<b>\d{4}))\b", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f]")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NUMBER_WORDS = re.compile(r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
                           r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
                           r"eighty|ninety|hundreds?|thousands?|lakhs?|crores?|millions?|billions?|half|double[ds]?|"
                           r"twice|triple[ds]?|dozens?)\b", re.I)
_CLAIMS = re.compile(r"\b(leader|leading|largest|only|first|best|dominant|unique|pioneer\w*|sole|premier|top)\b",
                     re.I)
_RECOMMEND = re.compile(r"\b(recommend\w*|subscrib\w*|buy|sell|apply for|should invest|worth investing|avoid)\b",
                        re.I)


@dataclass(frozen=True)
class Placeholder:
    pid: str                                    # "P12"
    label: str                                  # "Revenue from operations (Consolidated, FY26)"
    display: str                                # "₹362.65 crore": the verified value as code formats it
    ref: dict                                   # {"record_type", "record_id", "version"}


@dataclass
class GuardedSentence:
    draft: str                                  # as the LLM wrote it, with placeholders
    text: str = ""                              # filled by code; empty when blocked
    pages: list[int] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class KnownDates:
    """The case's own periods and dates: the only dates and period phrases a sentence may write."""
    fiscal_years: frozenset[int]                # 2026 for FY26 (year ended March 31, 2026)
    stubs: frozenset[tuple[int, date]]          # (months, period end)
    dates: frozenset[date]
    named: tuple[tuple[str, date], ...] = ()    # issue dates and the as-of, for the prompt

    @classmethod
    def build(cls, *, full_years: Iterable[date], stubs: Iterable[tuple[int, date]],
              dates: Mapping[str, date]) -> "KnownDates":
        full, stub = sorted(set(full_years)), sorted(set(stubs), key=lambda s: s[1])
        return cls(frozenset(d.year if d.month <= 3 else d.year + 1 for d in full), frozenset(stub),
                   frozenset([*full, *(e for _, e in stub), *dates.values()]), tuple(sorted(dates.items())))

    @property
    def years(self) -> frozenset[int]:
        return self.fiscal_years | {d.year for d in self.dates}

    def part(self, label: str, fy: int) -> bool:
        """Q1-Q4 or H1-H2 of a fiscal year (April to March) that is one of the case's stubs."""
        months, n = (3, int(label[1])) if label[0].upper() == "Q" else (6, int(label[1]))
        end_month = (3 + months * n - 1) % 12 + 1
        end_year = fy if end_month <= 3 else fy - 1
        return any(m == months and e.month == end_month and e.year == end_year for m, e in self.stubs)

    def describe(self) -> str:
        fys = ", ".join(f"FY{y % 100:02d}" for y in sorted(self.fiscal_years))
        lines = [f"Full fiscal years: {fys} ({len(self.fiscal_years)} years)"] if self.fiscal_years else []
        lines += [f"Stub: {m} months ended {e:%B} {e.day}, {e.year}" for m, e in sorted(self.stubs, key=lambda s: s[1])]
        lines += [f"{name}: {d:%B} {d.day}, {d.year}" for name, d in self.named]
        return "\n".join(lines)


def _date(m: re.Match) -> date | None:
    d, mo, y = (m.group("d1"), m.group("m1"), m.group("y1")) if m.group("d1") else \
        (m.group("d2"), m.group("m2"), m.group("y2"))
    try:
        return date(int(y), _MONTHS[mo.lower()], int(d))
    except (ValueError, KeyError):
        return None


def _count(raw: str) -> int:
    return int(raw) if raw.isdigit() else _WORDS[raw.lower()]


def _fy(raw: str) -> int:
    return 2000 + int(raw) if len(raw) == 2 else int(raw)


def _strip_known(text: str, known: KnownDates | None) -> str:
    """The text with the case's own dates and period phrases blanked; anything else is left to be blocked."""
    if known is None:
        return text
    text = _SPACES.sub(" ", text)
    keep = lambda m, ok: " " if ok else m.group(0)                                     # noqa: E731
    text = _STUB.sub(lambda m: keep(m, (_count(m.group("n")), _date(m)) in known.stubs), text)
    text = _FULL_YEARS.sub(lambda m: keep(m, _count(m.group("n")) == len(known.fiscal_years)), text)
    text = _A_DATE.sub(lambda m: keep(m, _date(m) in known.dates), text)
    text = _PART.sub(lambda m: keep(m, known.part(m.group("part"), _fy(m.group("a") or m.group("b")))), text)
    text = _FY.sub(lambda m: keep(m, _fy(m.group("a") or m.group("b")) in known.fiscal_years), text)
    return _YEAR.sub(lambda m: keep(m, int(m.group(0)) in known.years), text)


def _numbers(text: str, known: KnownDates | None = None) -> list[str]:
    return _NUMBER.findall(_strip_known(text, known))


def check_sentence(draft: str, pages: Iterable[int], placeholders: Mapping[str, Placeholder],
                   page_text: Mapping[int, str], known: KnownDates | None = None) -> GuardedSentence:
    """One sentence through every check; filled only when nothing blocks it."""
    pages = sorted(set(pages))
    out = GuardedSentence(draft, pages=pages)
    ids = PLACEHOLDER.findall(draft)
    out.placeholders = list(dict.fromkeys(ids))
    if unknown := [i for i in out.placeholders if i not in placeholders]:
        out.reasons.append(f"unknown placeholder {', '.join(unknown)}")
    bare = PLACEHOLDER.sub(" ", draft)
    if "{" in bare or "}" in bare:
        out.reasons.append("a brace that is not a placeholder")
    if nums := _numbers(bare, known):
        out.reasons.append(f"unverified number {', '.join(nums)} (numbers come only from placeholders)")
    if words := _NUMBER_WORDS.findall(_strip_known(bare, known)):
        out.reasons.append(f"number word {', '.join(w.lower() for w in words)}")
    if m := _RECOMMEND.search(bare):
        out.reasons.append(f"recommendation language {m.group(0)!r}: the system never recommends")
    if outside := [p for p in pages if p not in page_text]:
        out.reasons.append(f"cites page {', '.join(map(str, outside))}, which was not given")
    if not pages and not ids:
        out.reasons.append("uncited claim: no placeholder and no cited page")
    for claim in {c.lower() for c in _CLAIMS.findall(bare)}:
        if not any(re.search(rf"\b{re.escape(claim)}\b", page_text.get(p, ""), re.I) for p in pages):
            out.reasons.append(f"claim {claim!r} not found on a cited page")
    if out.reasons:
        return out
    text = _FILL.sub(lambda m: _fill(m, placeholders), draft)
    allowed = {n for i in out.placeholders for n in _NUMBER.findall(placeholders[i].display)}
    if stray := [n for n in _numbers(text, known) if n not in allowed]:           # post-check on the final text
        out.reasons.append(f"post-check: number {', '.join(stray)} is not a verified value")
        return out
    out.text = text
    return out


def guard(sentences: Iterable[Mapping], placeholders: Mapping[str, Placeholder],
          page_text: Mapping[int, str], known: KnownDates | None = None) -> list[GuardedSentence]:
    """Every sentence of a draft (each {"text", "pages"}), checked; blocked ones keep their reasons."""
    return [check_sentence(str(s.get("text", "")), [int(p) for p in s.get("pages") or []], placeholders, page_text,
                           known) for s in sentences]


def require_safe(draft: str, pages: Iterable[int], placeholders: Mapping[str, Placeholder],
                 page_text: Mapping[int, str], known: KnownDates | None = None) -> str:
    """The filled sentence, or NarrativeGuardError with the reasons."""
    s = check_sentence(draft, pages, placeholders, page_text, known)
    if not s.ok:
        raise NarrativeGuardError("; ".join(s.reasons))
    return s.text
