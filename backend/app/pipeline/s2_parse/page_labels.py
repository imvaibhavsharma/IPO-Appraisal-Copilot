"""
Maps PDF page index to the printed page label.

Citations show the number printed on the page (design §4.2, §15); RHPs number pages differently from the PDF
(Tonbo RHP: printed = PDF index - 4 in the body, unnumbered cover pages). Two steps:

  footer_candidates  numbers printed alone on a line in the bottom 10% of the page ("89", "Page 89", "- 89 -",
                     "89 of 554", "65 | P a g e", roman "xii"); the top 8% is used only when the footer has none
  assign_labels      a candidate is accepted when it continues the sequence on a neighbouring page (previous
                     page printed n-1 or next page n+1), so a jump in the print (DRHP: 312 then 314) is followed,
                     not smoothed over. An isolated candidate is accepted only if it sits on the dominant
                     index-to-number offset; anything else (a year on the cover, a stray figure) is dropped.
A page with no printed number gets None, never a number inferred from its neighbours; an embedded PDF page
label, if the file has one, fills that gap. Scanned pages get labels after OCR supplies their words.

Inputs:   page words (text_layer.page_words) per page, optional embedded PDF labels
Outputs:  printed label per page (str or None)
Tests:    tests/test_page_labels.py: citation label matches the page number printed in the RHP
Design:   docs/design.md §4.2
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import Counter, defaultdict
from collections.abc import Sequence

FOOTER_BAND, HEADER_BAND = 0.90, 0.08
_ROMAN = re.compile(r"^(?=[mdclxvi])m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$")
_LINE = re.compile(r"^(?:page\s+)?[-–—]?\s*([0-9]{1,4}|[ivxlcdm]{1,7})\s*[-–—]?(?:\s+of\s+\d{1,4}|\s*\|\s*p\s*a\s*g\s*e)?$", re.I)
_VALUES = {"m": 1000, "d": 500, "c": 100, "l": 50, "x": 10, "v": 5, "i": 1}

Word = tuple  # (x0, y0, x1, y1, text, block_no, line_no, word_no), display coordinates


def roman_to_int(s: str) -> int | None:
    s = s.lower()
    if not s or not _ROMAN.match(s):
        return None
    total = 0
    for a, b in zip(s, s[1:] + " ", strict=True):
        v = _VALUES[a]
        total += -v if b != " " and _VALUES[b] > v else v
    return total


def _value(label: str) -> tuple[str, int] | None:
    if label.isdigit():
        return "arabic", int(label)
    n = roman_to_int(label)
    return ("roman", n) if n is not None else None


def footer_candidates(words: Sequence[Word], width: float, height: float) -> list[str]:
    """Page-number-like labels printed alone on a line in the footer band, else the header band."""
    lines: dict[tuple[int, int], list[Word]] = defaultdict(list)
    for wd in words:
        lines[(wd[5], wd[6])].append(wd)
    footer, header = [], []
    for line_words in lines.values():
        y0, y1 = min(wd[1] for wd in line_words), max(wd[3] for wd in line_words)
        text = " ".join(wd[4] for wd in sorted(line_words, key=lambda wd: (wd[7], wd[0])))
        m = _LINE.match(text.strip())
        if not m or _value(m.group(1)) is None:
            continue
        if y0 >= FOOTER_BAND * height:
            footer.append(m.group(1))
        elif y1 <= HEADER_BAND * height:
            header.append(m.group(1))
    return footer or header


def assign_labels(candidates: Sequence[Sequence[str]], pdf_labels: Sequence[str] | None = None) -> list[str | None]:
    n = len(candidates)
    parsed = [[(c, v) for c in cands if (v := _value(c)) is not None] for cands in candidates]

    def has(i: int, kind: str, value: int) -> bool:
        return 0 <= i < n and any(v == (kind, value) for _, v in parsed[i])

    labels: list[str | None] = [None] * n
    offsets: dict[str, Counter] = {"arabic": Counter(), "roman": Counter()}
    for i, cands in enumerate(parsed):
        for c, (kind, value) in cands:
            if has(i - 1, kind, value - 1) or has(i + 1, kind, value + 1):
                labels[i] = c
                offsets[kind][i - value] += 1
                break

    dominant = {kind: (cnt.most_common(1)[0][0] if cnt else None) for kind, cnt in offsets.items()}
    for i, cands in enumerate(parsed):
        if labels[i] is None:
            for c, (kind, value) in cands:
                if dominant[kind] is not None and i - value == dominant[kind]:
                    labels[i] = c
                    break

    if pdf_labels:
        labels = [lbl if lbl is not None else (pdf_labels[i] or None) for i, lbl in enumerate(labels)]
    return labels
