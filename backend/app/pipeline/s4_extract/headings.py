"""
Reads the issuer's competitive strengths and business strategies from the offer document's Our Business section as
the RHP heads them: each strength or strategy is a heading line followed by its paragraphs (the IC Note's
"Competitive strengths" and "Key business strategies" lists, which the DCM desk copies from these headings).

- The list's heading: a bold line of its own, "Our Strengths", "COMPETITIVE STRENGTHS", "Our Growth Strategies",
  "BUSINESS STRATEGY" and the like, in capitals or not. A bare "Key Strengths" is read only when no other heading is
  found: industry reports and overviews use it for products and competitors. Of several, the one with the most items.
- The items, in the first of these forms that gives two or more: bold lines in the style (bold or bold italic) and
  size of the first one; bullets that stand as a title over their own paragraph; plain one-line paragraphs with no
  full stop. All alone on their row, set apart from the text above and in line with the running text that follows, so
  that table headers, captions, sub-headings and titles quoted in a sentence are left out. Positions are compared from
  each page's own left margin, which moves after a landscape page. Numbers and bullets are dropped, a wrapped heading
  is joined.
- The list ends at the other list's heading (strategies nearly always follow strengths). Failing that, at the next
  section heading: a bold line where the list's own heading stands that is in capitals, in the style of that heading
  (when the items have another), or further out than the items.
- Value: a list of {text, page_index} as printed (a trailing full stop dropped), cited to the first item's page and
  box. Fewer than two items, or a gap in printed numbers, is an issue and nothing is stored, never a guess.
- The LLM is not involved.

Inputs:   the offer document's PDF (font flags are not in the stored word boxes); the pages of its business section
Outputs:  TextResult with issuer.strengths and issuer.strategies candidates, or issues; stored with
          text_fields.store_candidates (code version headings.4, audit action document.headings_read)
Tests:    tests/test_headings.py: capitals and sentence-case headings, bold, bold italic, numbered, bulleted and plain
          items, a wrapped heading, table headers, captions and sub-headings that are no items, where the list ends, a
          missing heading, a gap in the numbers
Design:   docs/design.md §6
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextResult

CODE_VERSION = "headings.4"
SECTION = "Our business"
_KIND = r"(?:(?:KEY|CORE|COMPETITIVE|BUSINESS|GROWTH|STRATEGIC|MAIN|PRINCIPAL)\s+)*"
_OPEN = {"issuer.strengths": re.compile(rf"^(?:OUR\s+)?{_KIND}(?:STRENGTHS?|COMPETITIVE\s+ADVANTAGES?)$"),
         "issuer.strategies": re.compile(rf"^(?:OUR\s+)?{_KIND}(?:STRATEG(?:Y|IES)|STRATEGIC\s+(?:PRIORITIES|"
                                         rf"INITIATIVES))$")}
_LOOSE = re.compile(r"^(?:KEY\s+STRENGTHS?|STRENGTH)$")
_BULLET = "•·●▪■◦‣➢➤✓✔❖\uf0b7\uf0a7\uf0d8\uf0fc\uf076\uf0be\u2013-"
_MARK = re.compile(rf"^(?:\(?(?P<no>\d{{1,2}}|[a-z]|[ivx]{{1,4}})[.)]|[{_BULLET}])(?:\s+|(?=[A-Z])|$)")
MIN_SIZE = 9.4                                  # body headings; table headers print smaller
INDENT = 24.0                                   # how much further in than its heading a paragraph may stand
SAME = 8.0                                      # points: the same margin
SHORT = 12                                      # characters: anything shorter is no strength or strategy
NEAR = 30                                       # pages within which the other list's heading ends this one
_NOTE = re.compile(r"^(?:source|notes?|as certified|as per|\(|\*|#)\b", re.I)


@dataclass(frozen=True)
class Line:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    bold: bool
    italic: bool
    text: str
    mark: str = ""                              # the number or bullet printed before it
    left: float = 0.0                           # where that mark, or without one the text, starts
    alone: bool = True                          # nothing else on its row
    apart: bool = True                          # a space above it, or the top of a page after no open sentence

    @property
    def style(self) -> tuple[bool, bool]:
        return self.bold, self.italic


def read_lines(pdf: Any, pages: Iterable[int] | None = None) -> list[Line]:
    out = []
    for i in (range(len(pdf)) if pages is None else pages):
        for block in pdf[i].get_text("dict", flags=0)["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans:
                    out.append(Line(i, *line["bbox"], max(s["size"] for s in spans),
                                    all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans),
                                    all(s["flags"] & 2 or "italic" in s["font"].lower() for s in spans),
                                    " ".join("".join(s["text"] for s in line["spans"]).split())))   # a space may be
    return out                                                                                      # a span of its own


def _shifts(lines: list[Line]) -> dict[int, float]:
    """How far each page's text stands to the right of where it stands on most pages."""
    starts: dict[int, list[float]] = {}
    for ln in lines:
        if ln.size >= MIN_SIZE and ln.x1 - ln.x0 > 300:
            starts.setdefault(ln.page, []).append(ln.x0)
    margin = {page: min(near) for page, xs in starts.items()
              if (near := [x for x in xs if sum(abs(x - y) <= 2 for y in xs) >= 3])}
    if not margin:
        return {}
    usual = Counter(round(x) for x in margin.values()).most_common(1)[0][0]
    left = {page: min(ln.x0 for ln in lines if ln.page == page and ln.size >= MIN_SIZE) for page in margin}
    return {page: x - usual for page, x in margin.items() if abs(x - usual) > SAME and left[page] > x - SAME}


def _rows(lines: list[Line]) -> list[Line]:
    """The lines from top to bottom, a number or bullet joined to the line it stands before, page numbers dropped."""
    out: list[Line] = []
    for ln in sorted(lines, key=lambda x: (x.page, round(x.y0), x.x0)):
        if ln.text.isdigit() and ln.x0 > 200:
            continue
        prev = out[-1] if out else None
        beside = prev is not None and prev.page == ln.page and abs(prev.y0 - ln.y0) <= 4
        if beside and prev.mark and not prev.text:
            out[-1] = replace(ln, mark=prev.mark, left=prev.left, y0=min(ln.y0, prev.y0), apart=prev.apart)
            continue
        if beside and ln.x0 > prev.x0 + 1:
            out[-1] = replace(prev, alone=False)
            out.append(replace(ln, left=ln.x0, alone=False))
            continue
        if prev is None or prev.page != ln.page:
            apart = prev is None or prev.bold or not prev.alone or prev.size < MIN_SIZE or prev.text[-1:] in ".:;)”’"
        else:
            apart = ln.y0 - prev.y1 > 0.3 * ln.size
        m = _MARK.match(ln.text)
        out.append(replace(ln, left=ln.x0, apart=apart, mark=m.group().strip() if m else "",
                           text=ln.text[m.end():].strip() if m else ln.text))
    return [ln for ln in out if ln.text]


def _caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 4 and all(c.isupper() for c in letters)


def _opens(ln: Line, pattern: re.Pattern[str]) -> bool:
    return (ln.bold and ln.alone and ln.size >= MIN_SIZE
            and pattern.match(ln.text.upper().rstrip(" :.-–")) is not None)


@dataclass(frozen=True)
class _Title:
    """A line or a few that may be an item: its text, its first line and the line that follows."""
    text: str
    first: Line
    after: Line | None


def _titles(rows: list[Line]) -> list[_Title]:
    """Lines of their own with the lines they wrap onto (the same style, no space between)."""
    out, i = [], 0
    while i < len(rows):
        ln, text, j = rows[i], rows[i].text, i + 1
        if not (ln.alone and ln.size >= MIN_SIZE):
            i += 1
            continue
        last = ln
        while (ln.bold and j < len(rows) and rows[j].style == ln.style and not rows[j].mark and rows[j].alone
               and _follows(last, rows[j])):
            text, last, j = f"{text}{'' if text[-1] in '-‑–/' else ' '}{rows[j].text}", rows[j], j + 1
        out.append(_Title(text, ln, rows[j] if j < len(rows) else None))
        i = j
    return out


def _follows(a: Line, b: Line) -> bool:
    return a.page == b.page and b.y0 - a.y1 < 0.5 * a.size and abs(a.size - b.size) < 0.6


def _heads(t: _Title) -> bool:
    """It heads a paragraph: set apart from the text above, over running text (not a table header, a caption or a
    figure) that starts where it does or a little further in; a point of its own ("a) Market ...") a step further."""
    a, ln = t.after, t.first
    return (ln.apart and len(t.text) >= SHORT and not t.text[0].islower() and not _NOTE.match(t.text)
            and a is not None and a.size >= MIN_SIZE and not a.bold and a.alone
            and ln.left - SAME <= (a.left if a.mark else a.x0) <= ln.x0 + INDENT + (SAME if a.mark else 0))


def _end(rows: list[Line], start: int, first: Line | None) -> int:
    """Where the list opened by rows[start] ends; first is its first item, when that is known."""
    opener = rows[start]
    other = next((i for i in range(start + 1, len(rows)) if any(_opens(rows[i], p) for p in _OPEN.values())
                  and not _LOOSE.match(rows[i].text.upper())), len(rows))
    follows = other < len(rows) and rows[other].page - opener.page <= NEAR
    for i in range(start + 1, other):
        ln, after = rows[i], rows[i + 1] if i + 1 < len(rows) else None
        if not (ln.bold and ln.alone and ln.size >= MIN_SIZE and not ln.mark and abs(ln.x0 - opener.x0) <= SAME):
            continue
        if _caps(ln.text):
            return i
        cell = after is not None and after.page == ln.page and not after.alone       # a table's header
        if follows or first is None or cell or not ln.apart or (ln.page, ln.y0) <= (first.page, first.y0):
            continue
        if ln.x0 < first.x0 - SAME or (ln.style == opener.style and ln.style != first.style):
            return i
    return other


def _bold(rows: list[Line]) -> list[_Title]:
    found = [t for t in _titles(rows) if t.first.bold and _heads(t)]
    if not found:
        return []
    first, out = found[0].first, []
    for t in found:
        numbered = bool(first.mark and t.first.mark) and _next(out[-1].first.mark if out else "", t.first.mark)
        if numbered or (t.first.style == first.style and abs(t.first.size - first.size) < 0.6
                        and abs(t.first.x0 - first.x0) <= SAME and bool(first.mark) == bool(t.first.mark)):
            out.append(t)
    return out


def _bullets(rows: list[Line]) -> list[_Title]:
    """Bullets that head a paragraph of their own: the text below starts a new sentence, further in. Another bullet
    further in is a point under one of them."""
    found = [t for t in _titles(rows) if t.first.mark and t.first.mark in _BULLET and _heads(t) and not t.after.mark
             and t.after.text[:1].isupper() and t.after.x0 > t.first.left + 1 and not t.text.endswith(".")]
    return [t for t in found if t.first.mark == found[0].first.mark and abs(t.first.left - found[0].first.left) <= SAME]


def _plain(rows: list[Line]) -> list[_Title]:
    """One-line paragraphs with no full stop, over a paragraph set apart by a space."""
    return [t for t in _titles(rows) if t.first.style == (False, False) and _heads(t) and t.after.apart
            and t.text[0].isupper() and t.text[-1] not in ".:;,)" and t.after.page == t.first.page
            and t.after.x1 - t.after.x0 > 300]


def _next(before: str, mark: str) -> bool:
    a, b = (re.sub(r"\W", "", m) for m in (before, mark))
    if not b or not a:
        return bool(b)
    return int(b) == int(a) + 1 if a.isdigit() and b.isdigit() else ord(b[0]) == ord(a[0]) + 1


def _gap(found: list[_Title]) -> bool:
    """The printed numbers skip one: an item was missed."""
    marks = [t.first.mark for t in found]
    if not all(re.search(r"\w", m) for m in marks):
        return False
    return any(not _next(a, b) for a, b in zip(marks, marks[1:], strict=False))


def _items(rows: list[Line], start: int) -> list[_Title]:
    region = rows[start + 1:_end(rows, start, None)]
    for read in (_bold, _bullets, _plain):
        found = read(region)
        if found:
            found = read(rows[start + 1:_end(rows, start, found[0].first)])
        if len(found) >= 2:
            return found
    return []


def headings_in(lines: list[Line]) -> TextResult:
    out = TextResult()
    shift = _shifts(lines)
    rows = _rows([replace(ln, x0=ln.x0 - by, x1=ln.x1 - by) if (by := shift.get(ln.page)) else ln for ln in lines])
    for field_name, pattern in _OPEN.items():
        starts = [i for i, ln in enumerate(rows) if _opens(ln, pattern)]
        named = [i for i in starts if not _LOOSE.match(rows[i].text.upper().rstrip(" :.-–"))]
        best: list[_Title] = max((_items(rows, i) for i in named or starts), key=len, default=[])
        what = field_name.split(".")[1]
        if len(best) < 2 or _gap(best):
            page = best[0].first.page if best else rows[starts[0]].page if starts else 0
            why = (f"the printed numbers {', '.join(t.first.mark for t in best)} skip one" if len(best) >= 2 else
                   f"no list of headings found under the {what} heading" if starts else f"no {what} heading found")
            out.issues.append(TextIssue(field_name, page, None, None, f"{why}: not read"))
            continue
        items = [{"text": t.text.rstrip(" .:"), "page_index": t.first.page} for t in best]
        first = best[0].first
        x0 = first.x0 + shift.get(first.page, 0)
        pages = sorted({it["page_index"] for it in items})
        out.candidates.append(TextCandidate(
            field_name, items, f"{len(items)} headings, pages {pages[0] + 1}-{pages[-1] + 1} (PDF)", None, None,
            first.page, (x0, first.y0, x0 + 400, first.y1), "headings.bold_lines",
            (f"items on PDF pages {', '.join(str(p + 1) for p in pages)}",)))
    return out


def extract_headings(pdf: Any, pages: Iterable[int] | None = None) -> TextResult:
    """pages: the business section's (0-based); without them, or if they hold neither list, the whole document."""
    wanted = sorted(set(pages or ()))
    if wanted:
        out = headings_in(read_lines(pdf, wanted))
        if out.candidates:
            return out
    return headings_in(read_lines(pdf))
