"""
Reads the board of directors from the offer document's Management section into issuer.directors, from the text
layer (the IC Note's board composition; decision 14 Dec 2026).

- Layout: the SEBI board table prints one director per numbered entry, "1. Sonal Shrivastava Designation:
  Chairperson and Independent Director Address: ... DIN: 06497446". An entry starts at its number, name,
  "Designation:" and "Address:" labels and runs to the next entry; the table may run over several pages. The text
  layer may place a DIN away from its entry (Tonbo: entries 3 and 7), so a DIN is kept only when exactly one stands
  in the entry's own text, otherwise it is left out (None), never borrowed from a neighbour.
- Checks, a failing one an issue and nothing stored: the serial numbers run 1, 2, ... without a gap or a repeat,
  and no DIN appears twice.
- Value: a list of {name, designation, din}, as printed. Cited to the first page of the table with a box over its
  entries there; the other pages are named in the note.
- The LLM is not involved.

Inputs:   the offer document's pages in the Management section, with word boxes
Outputs:  TextResult with an issuer.directors candidate or the issues; stored with text_fields.store_candidates
          (code version board.1, audit action document.board_read)
Tests:    tests/test_board.py: synthetic entries over two pages, a gap, a repeated DIN; the Tonbo RHP's seven directors
Design:   docs/design.md §6, §14.1
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable

from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextPage, TextResult, reading_text

CODE_VERSION = "board.1"
SECTION = "Management"
FIELD = "issuer.directors"
_ENTRY = re.compile(
    r"(?<!\S)(?P<no>\d{1,2})\.\s+(?P<name>[^:\d]{3,80}?)\s+Designation\s*:\s*(?P<designation>[^:]{3,160}?)\s+"
    r"Address\s*:")
_DIN = re.compile(r"\bDIN\s*:\s*(\d{8})\b")


def extract_board(pages: Iterable[TextPage]) -> TextResult:
    out = TextResult()
    entries, first, spans, others = [], None, [], []
    for page in sorted(pages, key=lambda p: p.page_index):
        if page.section != SECTION:
            continue
        rt = reading_text(page.words)
        found = list(_ENTRY.finditer(rt.text))
        if not found:
            if entries:
                break                                   # the table has ended
            continue
        for k, m in enumerate(found):
            end = found[k + 1].start() if k + 1 < len(found) else len(rt.text)
            dins = _DIN.findall(rt.text, m.end(), end)
            entries.append({"no": int(m["no"]), "name": " ".join(m["name"].split()),
                            "designation": " ".join(m["designation"].split()),
                            "din": dins[0] if len(dins) == 1 else None})
        if first is None:
            first, spans = (page, rt), [m.span() for m in found]
        else:
            others.append(page.page_index)
    if not entries:
        return out
    page, rt = first
    box = rt.box(spans)
    nos, dins = [e["no"] for e in entries], [e["din"] for e in entries if e["din"]]
    if nos != list(range(1, len(nos) + 1)):
        out.issues.append(TextIssue(FIELD, page.page_index, box, " ".join(map(str, nos)),
                                    f"board entries are not numbered 1 to {len(nos)} without a gap"))
        return out
    if len(set(dins)) != len(dins):
        out.issues.append(TextIssue(FIELD, page.page_index, box, " ".join(dins), "a DIN appears twice"))
        return out
    if box is None:
        return out
    value = [{k: e[k] for k in ("name", "designation", "din")} for e in entries]
    notes = (f"continues on PDF page(s) {', '.join(str(i) for i in others)}",) if others else ()
    out.candidates.append(TextCandidate(FIELD, value, "; ".join(f"{e['name']} ({e['designation']})" for e in value),
                                        None, None, page.page_index, box, "board.entries", notes))
    return out
