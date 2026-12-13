"""
LLM writes with placeholders; code fills numbers; post-check rejects unverified numbers and uncited claims.

- Placeholders: {{P<n>}} IDs bound to verified values (a field record or a calculated metric of the frozen
  version, see narrative.py). An unknown ID, or a brace that is not a whole placeholder, blocks the sentence.
- Numbers: the LLM writes none. Outside placeholders, any digit is blocked except years (1990-2099) and period
  labels (FY26, Q1, H1, Fiscal 2026); number words (two to twenty, hundred, thousand, lakh, crore, million,
  billion, half, double, twice, triple, dozen) are blocked too. "one" is allowed ("one of our customers") because
  it is a pronoun far more often than a figure. After filling, a post-check confirms that every number in the
  final text came from a placeholder's verified display value or the allow-list (format variants of the same
  value pass because the display text is the only source).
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

from app.core.errors import NarrativeGuardError

PLACEHOLDER = re.compile(r"\{\{\s*(P\d+)\s*\}\}")
_ALLOWED = re.compile(r"\b(?:FY\s?\d{2}(?:\d{2})?|Q[1-4]|H[12]|(?:19|20)\d{2})\b", re.I)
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


def _numbers(text: str) -> list[str]:
    return _NUMBER.findall(_ALLOWED.sub(" ", text))


def check_sentence(draft: str, pages: Iterable[int], placeholders: Mapping[str, Placeholder],
                   page_text: Mapping[int, str]) -> GuardedSentence:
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
    if nums := _numbers(bare):
        out.reasons.append(f"unverified number {', '.join(nums)} (numbers come only from placeholders)")
    if words := _NUMBER_WORDS.findall(bare):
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
    text = PLACEHOLDER.sub(lambda m: placeholders[m.group(1)].display, draft)
    allowed = {n for i in out.placeholders for n in _NUMBER.findall(placeholders[i].display)}
    if stray := [n for n in _numbers(text) if n not in allowed]:           # post-check on the final text
        out.reasons.append(f"post-check: number {', '.join(stray)} is not a verified value")
        return out
    out.text = text
    return out


def guard(sentences: Iterable[Mapping], placeholders: Mapping[str, Placeholder],
          page_text: Mapping[int, str]) -> list[GuardedSentence]:
    """Every sentence of a draft (each {"text", "pages"}), checked; blocked ones keep their reasons."""
    return [check_sentence(str(s.get("text", "")), [int(p) for p in s.get("pages") or []], placeholders, page_text)
            for s in sentences]


def require_safe(draft: str, pages: Iterable[int], placeholders: Mapping[str, Placeholder],
                 page_text: Mapping[int, str]) -> str:
    """The filled sentence, or NarrativeGuardError with the reasons."""
    s = check_sentence(draft, pages, placeholders, page_text)
    if not s.ok:
        raise NarrativeGuardError("; ".join(s.reasons))
    return s.text
