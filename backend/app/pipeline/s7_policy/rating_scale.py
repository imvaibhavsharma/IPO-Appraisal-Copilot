"""
Normalises agency ratings and outlooks to one ordinal scale.

Long-term scale shared by the Indian agencies (CRISIL, ICRA, CARE, India Ratings, Acuité, Brickwork,
Infomerics): AAA best, D worst. Reads the grade, outlook (Stable, Positive, Negative, Developing), rating watch,
status (withdrawn, issuer not cooperating) and credit enhancement ((CE) / (SO): not the issuer's own rating).
Short-term grades (A1+) and anything unreadable raise NormalisationError, which R1 turns into Manual review.

Inputs:   rating strings
Outputs:  Rating (ordinal rank + outlook)
Tests:    BBB- Stable passes R1; withdrawn → Manual review (tests/test_policy.py)
Design:   docs/design.md §8 R1
Status:   done (see docs/file-ownership.md)
"""

import re
from dataclasses import dataclass

from app.core.errors import NormalisationError

SCALE = ("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-",
         "C", "D")
_GRADE = re.compile(r"(?<![A-Z0-9])(AAA|AA|A|BBB|BB|B|C|D)([+-]?)(?![A-Z0-9+])")
_WATCH = re.compile(r"(rating |credit )?watch( with (negative|positive|developing) implications)?", re.I)
_OUTLOOKS = ("Stable", "Positive", "Negative", "Developing")
ACTIVE, WITHDRAWN, NOT_COOPERATING = "active", "withdrawn", "not cooperating"


@dataclass(frozen=True)
class Rating:
    raw: str
    grade: str
    rank: int                   # 0 is AAA; larger is worse
    outlook: str | None
    watch: bool
    status: str                 # active | withdrawn | not cooperating
    enhanced: bool              # (CE) or (SO): credit-enhanced, not the issuer's standalone rating


def rank(grade: str) -> int:
    return SCALE.index(grade)


def at_least(grade: str, floor: str) -> bool:
    return rank(grade) <= rank(floor)


def parse_rating(text: str) -> Rating:
    upper = (text or "").upper()
    grades = {g + s for g, s in _GRADE.findall(upper) if g + s in SCALE}
    if len(grades) != 1:
        raise NormalisationError(f"no single long-term rating grade in {text!r}")
    grade = grades.pop()
    lower = text.lower()
    watch = bool(_WATCH.search(text))
    rest = _WATCH.sub(" ", text).lower()
    outlook = next((o for o in _OUTLOOKS if o.lower() in rest), None)
    if "withdraw" in lower:
        status = WITHDRAWN
    elif "not cooperating" in lower or "non-cooperat" in lower or re.search(r"\binc\b", lower):
        status = NOT_COOPERATING
    else:
        status = ACTIVE
    enhanced = bool(re.search(r"\((ce|so)\)", lower))
    return Rating(text, grade, rank(grade), outlook, watch, status, enhanced)
