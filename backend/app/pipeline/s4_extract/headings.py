"""
Reads the issuer's competitive strengths and business strategies from the offer document's Our Business section as
the RHP heads them: each strength or strategy is a bold heading line, followed by its paragraphs (the IC Note's
"Competitive strengths" and "Key business strategies" lists, which the DCM desk copies from these headings).

- Layout: a bold capitals heading "OUR STRENGTHS" (or OUR KEY / COMPETITIVE STRENGTHS, or STRENGTHS) opens the
  strengths, "OUR STRATEGIES" (or OUR BUSINESS STRATEGY / STRATEGIES) the strategies; each item is a bold line in
  body size (not a table's smaller header), at the left margin, in sentence case; a heading wrapped over two lines is
  joined. The list ends at the next bold capitals heading. Where the document has the heading more than once (the
  summary and the business section), the occurrence with the most items is read.
- Value: a list of {text, page_index} as printed (a trailing full stop dropped), cited to the first item's page and
  box. Fewer than two items is an issue and nothing is stored, never a guess.
- The LLM is not involved.

Inputs:   the offer document's PDF (font flags are not in the stored word boxes)
Outputs:  TextResult with issuer.strengths and issuer.strategies candidates, or issues; stored with
          text_fields.store_candidates (code version headings.1, audit action document.headings_read)
Tests:    tests/test_headings.py: a synthetic business section over two pages, a wrapped heading, a table header that
          is not an item, a missing strategies heading
Design:   docs/design.md §6
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextResult

CODE_VERSION = "headings.1"
_OPEN = {"issuer.strengths": re.compile(r"^(?:OUR\s+)?(?:KEY\s+|COMPETITIVE\s+)?STRENGTHS$"),
         "issuer.strategies": re.compile(r"^(?:OUR\s+)?(?:KEY\s+)?(?:BUSINESS\s+)?STRATEG(?:Y|IES)$")}
MIN_SIZE = 9.5                                  # body headings; table headers print smaller
MARGIN = 6.0                                    # points from the page's left text margin


@dataclass(frozen=True)
class _Line:
    page: int
    block: int
    x0: float
    y0: float
    y1: float
    size: float
    bold: bool
    text: str


def _lines(pdf: Any) -> list[_Line]:
    out = []
    for i, page in enumerate(pdf):
        for b_no, block in enumerate(page.get_text("dict")["blocks"]):
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                bold = all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans)
                text = " ".join("".join(s["text"] for s in spans).split())
                out.append(_Line(i, b_no, line["bbox"][0], line["bbox"][1], line["bbox"][3],
                                 max(s["size"] for s in spans), bold, text))
    return out


def _caps_heading(ln: _Line) -> bool:
    letters = [c for c in ln.text if c.isalpha()]
    return ln.bold and len(letters) >= 4 and all(c.isupper() for c in letters)


def _items(lines: list[_Line], start: int, margin: dict[int, float]) -> tuple[list[dict[str, Any]], list[_Line]]:
    """The bold sentence-case heading lines after lines[start], to the next bold capitals heading."""
    items: list[dict[str, Any]] = []
    firsts: list[_Line] = []
    prev: _Line | None = None
    for ln in lines[start + 1:]:
        if _caps_heading(ln) and ln.size >= MIN_SIZE:
            break
        is_item = (ln.bold and ln.size >= MIN_SIZE and abs(ln.x0 - margin.get(ln.page, ln.x0)) <= MARGIN
                   and not _caps_heading(ln) and len(ln.text) >= 12)
        if is_item and prev is not None and prev.page == ln.page and prev.block == ln.block \
                and ln.y0 - prev.y1 < prev.size:
            items[-1]["text"] = f"{items[-1]['text']} {ln.text}"     # a heading wrapped onto a second line
        elif is_item:
            items.append({"text": ln.text, "page_index": ln.page})
            firsts.append(ln)
        prev = ln if is_item else None
    for it in items:
        it["text"] = it["text"].rstrip(" .")
    return items, firsts


def extract_headings(pdf: Any) -> TextResult:
    out = TextResult()
    lines = _lines(pdf)
    starts: dict[int, Counter] = {}
    for ln in lines:                                # the page's left text margin: where most body lines start
        if ln.size >= MIN_SIZE:
            starts.setdefault(ln.page, Counter())[round(ln.x0)] += 1
    margin = {page: float(c.most_common(1)[0][0]) for page, c in starts.items()}
    for field_name, pattern in _OPEN.items():
        best: tuple[list[dict[str, Any]], list[_Line]] = ([], [])
        for i, ln in enumerate(lines):
            if ln.bold and pattern.match(ln.text.upper() if _caps_heading(ln) else "~"):
                found = _items(lines, i, margin)
                if len(found[0]) > len(best[0]):
                    best = found
        items, firsts = best
        if len(items) < 2:
            out.issues.append(TextIssue(field_name, firsts[0].page if firsts else 0, None, None,
                                        f"{len(items)} heading(s) found under a {field_name.split('.')[1]} heading: "
                                        f"not read"))
            continue
        first = firsts[0]
        pages = sorted({it["page_index"] for it in items})
        out.candidates.append(TextCandidate(
            field_name, items, f"{len(items)} headings, pages {pages[0] + 1}-{pages[-1] + 1} (PDF)", None, None,
            first.page, (first.x0, first.y0, first.x0 + 400, first.y1), "headings.bold_lines",
            (f"items on PDF pages {', '.join(str(p + 1) for p in pages)}",)))
    return out
