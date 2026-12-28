"""
Reads the board of directors from the offer document's Management section into issuer.directors, from the text
layer (the IC Note's board composition; decision 14 Dec 2026).

- Layout: the SEBI board table prints one director per row, the name above labelled lines in the same cell
  ("Designation: ...", "Date of birth: ...", "Address: ...", "DIN: 06497446"), in an order of the issuer's own; the
  designation may instead stand in a column of its own, and the name may be labelled too ("Name: ..."). The table is
  read by its geometry: the column is where the labels start, down to the white space before the next column, over
  as many pages as it runs; a director starts at the label the first one starts with, under the name's lines, or
  under a numbered name with another label in between ("5. Saloni Jhunjhunwalla", "Date of birth: ...").
- Names and designations are as printed, without footnote marks. A chairman emeritus listed with the board is no
  director and is left out, named in the note.
- Checks, a failing one an issue and nothing stored: every row has a name and a designation that names a post; serial
  numbers, where printed, run 1, 2, ...; no DIN appears twice; the number of directors is the one the section's own
  sentence states ("our Board comprises eight Directors"). A DIN the row does not print is None, never borrowed from
  a neighbour.
- Value: a list of {name, designation, din}. Cited to the first page of the table with a box over its rows there;
  the other pages are named in the note.
- The LLM is not involved.

Inputs:   the offer document's pages in the Management section, with word boxes
Outputs:  TextResult with an issuer.directors candidate or the issues; stored with text_fields.store_candidates
          (code version board.3, audit action document.board_read)
Tests:    tests/test_board.py: synthetic tables in each layout, over two pages, a gap, a repeated DIN, a wrong count;
          the Tonbo RHP's nine directors
Design:   docs/design.md §6, §14.1
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextPage, TextResult, reading_text

CODE_VERSION = "board.3"
SECTION = "Management"
FIELD = "issuer.directors"
RULE = "board.entries"
_LABEL = re.compile(
    r"(?<!\S)(?P<label>Name|Designation|Date\s+of\s+birth|DIN|Address|Occupation|(?:Current\s+)?Term|Age|Nationality|"
    r"Period\s+of\s+directorship|Date\s+of\s+(?:original\s+|first\s+)?appointment)\s?(?:\([^()]{1,20}\)\s?)?:", re.I)
_DIN = re.compile(r"(?<!\d)\d{8}(?!\d)")
_MARKS = r"(?:\s?(?:[*^#@$~†‡&]+|\(\d{1,2}\)))+"
_SERIAL = re.compile(r"^\(?(?P<no>\d{1,2})\s?[.)]\s*")
_NAME_WORD = re.compile(r"^(?:\(?[A-Z][\w.’'\-)]*,?|[a-z]{1,3})$")                     # "Kumar", "K.", "de", "(Retd.)"
_HEADER_NOUNS = {"name", "designation", "birth", "address", "occupation", "term", "directorship", "directorships", "din",
                 "age", "nationality", "appointment"}
_HEADER_WORDS = _HEADER_NOUNS | {"date", "of", "current", "period", "and", "original", "our", "directors", "director",
                                 "the", "years", "in", "s", "sr", "no", "tenure", "with", "expiration", "status"}
_NOT_NAME = re.compile(r"\b(?:Age|DIN|Directorships?|Nationality|Birth|Term|Occupation|Address|Designation|Name|Companies|"
                       r"Company|Limited|Nil|Prospectus|India)\b", re.I)
_POST = re.compile(r"\b(?:directors?|chair\w+|officer|president|founder)\b", re.I)
_NUMBERS = {w: n for n, w in enumerate(("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                        "fifteen sixteen seventeen eighteen").split(), start=1)}
_SIZE = re.compile(
    r"\b(?:(?:our\s+)?Board\s+(?:currently\s+|presently\s+)?(?:comprises|consists|comprising)(?:\s+of)?|"
    r"(?:our\s+Company|we)\s+(?:currently\s+|presently\s+)?(?:has|have))\s+(?:\(?\d{1,2}(?!\d)\)?\s*)?\(?(?P<n>\d{1,2}|"
    + "|".join(_NUMBERS) + r")\)?\s*(?:\(\s?\w+\s?\)\s*)?directors\b", re.I)


@dataclass
class _Line:
    page: TextPage
    words: list[tuple]

    @property
    def text(self) -> str:
        return " ".join(w[4] for w in self.words)

    @property
    def top(self) -> float:
        return min(w[1] for w in self.words)

    @property
    def height(self) -> float:
        return max(w[3] for w in self.words) - self.top


@dataclass
class _Entry:
    name: list[_Line]
    lines: list[_Line]
    no: int | None = None
    values: dict[str, str] = field(default_factory=dict)


def _rows(words: Iterable[tuple]) -> list[list[tuple]]:
    """Words of one column as printed lines, top to bottom."""
    out: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        if out and abs((w[1] + w[3]) / 2 - (out[-1][0][1] + out[-1][0][3]) / 2) < (w[3] - w[1]) / 2:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(r, key=lambda w: w[0]) for r in out]


def _label_words(page: TextPage) -> list[tuple]:
    """The first word of every label on the page."""
    rt = reading_text(page.words)
    starts = {m.start() for m in _LABEL.finditer(rt.text)}
    at = {rt.starts[k]: w for k, w in enumerate(rt.words)} if starts else {}
    return [at[s] for s in sorted(starts) if s in at]


def _columns(pages: list[tuple[TextPage, float]]) -> list[tuple[float, float]]:
    """The printed columns from the labels' own on, each from its left to its right edge, measured from the labels'
    left edge: what the white channels no word crosses on any of its pages set apart. A channel no wider than a word
    space counts where three lines or more start right behind it (a justified address may come that near)."""
    spans: list[tuple[float, float]] = []
    for page, left in pages:
        labels = _label_words(page)
        top, bottom = min(w[1] - 2.7 * (w[3] - w[1]) for w in labels), max(w[3] for w in labels)
        spans += [(w[0] - left, w[2] - left) for w in page.words if w[2] > left and w[3] > top and w[1] < bottom]
    out: list[tuple[float, float]] = [(0, 0)]
    for x0, x1 in sorted(spans):
        start, end = out[-1]
        narrow = 1.5 < x0 - end <= 3 and sum(abs(x - x0) < 0.7 for x, _ in spans) >= 3
        if (x0 - end > 3 or narrow) and end - start > 30:
            out.append((x0, x1))
        else:
            out[-1] = (start, max(end, x1))
    return out


def _is_header(text: str) -> bool:
    """A line of the table's own header: "Name, DIN, designation, date of birth, address, occupation,"."""
    words = [w for w in re.split(r"[\s,./()&]+", text.lower()) if w and not re.match(r"(?:father|husband|spouse)", w)]
    return ":" not in text and any(w in _HEADER_NOUNS for w in words) and all(w in _HEADER_WORDS for w in words)


def _is_name(text: str) -> bool:
    text = _SERIAL.sub("", re.sub(_MARKS + "$", "", text))
    words = text.split()
    return bool(words) and len(words) <= 8 and words[0][:1].isupper() and not _NOT_NAME.search(text) \
        and all(_NAME_WORD.match(w) for w in words)


def _clean(text: str) -> str:
    return re.sub(_MARKS + r"(?=\s|$|,)", "", " ".join(text.split())).strip(" ,;")


def _serial(name: _Line, left: float) -> list[tuple]:
    """The serial number in a column of its own beside the name."""
    return [w for w in name.page.words if w[0] < left - 2 and abs(w[1] - name.top) < 4 and re.fullmatch(r"\(?\d{1,2}[.)]?", w[4])]


def _entries(pages: list[TextPage]) -> tuple[list[_Entry], list[TextPage]]:
    """The table's rows in order, and the pages they are on."""
    held: list[tuple[TextPage, float]] = []
    for page in pages:
        labels = _label_words(page)
        if len(labels) >= 2:
            best = Counter(round(w[0] / 3) for w in labels).most_common(1)[0][0]
            held.append((page, min(w[0] for w in labels if abs(w[0] / 3 - best) <= 1)))
        elif held:                                         # the table has ended, but for a last label of its last row
            if labels and abs(labels[0][0] - held[-1][1]) < 3 and labels[0][1] < page.words[0][1] + 150:
                held.append((page, held[-1][1]))
            break
    if not held:
        return [], []
    columns = _columns(held)
    width = columns[0][1]
    lines: list[tuple[_Line, float]] = []
    for page, left in held:
        column = [_Line(page, r) for r in _rows(w for w in page.words if left - 2 <= w[0] < left + width + 1)]
        column = [ln for ln in column if not re.fullmatch(r"\d{1,3}", ln.text)]             # the page number
        heads = [k for k, ln in enumerate(column) if _is_header(ln.text)
                 and not any(_LABEL.match(x.text) for x in column[:k])]
        lines += [(ln, left) for ln in column[heads[-1] + 1 if heads else 0:]]
    first = next((m.group("label").lower() for ln, _ in lines if (m := _LABEL.match(ln.text)
                                                                 or _LABEL.search(ln.text))), None)
    out: list[_Entry] = []
    for k, (ln, left) in enumerate(lines):
        starts = next((m for m in _LABEL.finditer(ln.text) if m.group("label").lower() == first), None)
        if starts is None:
            if out:
                out[-1].lines.append(ln)
            continue
        name: list[_Line] = []
        if before := ln.text[:starts.start()].strip():
            name = [_Line(ln.page, ln.words[:len(before.split())])]
        below = ln
        while not before and len(name) < 3:                # the name may stand a blank line above, or on the page before
            up = lines[k - 1 - len(name)][0] if k > len(name) else None
            if up is None or not _is_name(up.text):
                break
            if up.page is below.page and below.top - up.top > (1.45 if name else 2.7) * up.height or \
                    up.page is not below.page and name:
                break
            name.insert(0, up)
            below = up
        between: list[_Line] = []
        if not name and out:
            at = next((j for j in range(k - 1, max(k - 5, -1), -1) if not _LABEL.match(lines[j][0].text)), k)
            up = lines[at][0]
            if at < k - 1 and up.page is ln.page and _is_name(up.text) and (_SERIAL.match(up.text) or _serial(up, left)):
                name, between = [up], [x for x, _ in lines[at + 1:k]]
        if out and name and not before:
            out[-1].lines = [x for x in out[-1].lines if x not in name and x not in between]
        serial = _serial(name[0], left) if name else []
        got = _SERIAL.match(name[0].text) if name else None
        no = int(got["no"]) if got else int(re.sub(r"\D", "", serial[0][4])) if len(serial) == 1 else None
        out.append(_Entry(name, [*between, ln], no))
    for k, e in enumerate(out):
        text = " ".join(ln.text for ln in e.lines)
        found = list(_LABEL.finditer(text))
        for i, m in enumerate(found):
            end = found[i + 1].start() if i + 1 < len(found) else len(text)
            e.values.setdefault(" ".join(m.group("label").lower().split()), " ".join(text[m.end():end].split()))
        if "designation" not in e.values and e.name and len(columns) > 1:
            page = e.name[0].page
            left = next(x for p, x in held if p is page)
            e.values["designation"] = _beside(e, out[k + 1] if k + 1 < len(out) else None,
                                              left + columns[1][0], left + columns[1][1])
    return out, [p for p, _ in held]


def _beside(e: _Entry, following: _Entry | None, left: float, right: float) -> str:
    """The designation from a column of its own beside the entry, headed so, level with the name."""
    page, top = e.name[0].page, e.name[0].top - 3
    if not any(w[4].lower().startswith("designation") and left - 5 <= w[0] < right for w in page.words if w[1] < top):
        return ""
    bottom = following.name[0].top - 3 if following and following.name and following.name[0].page is page else float("inf")
    said: list[list[tuple]] = []
    for r in _rows(w for w in page.words if left - 2 <= w[0] < right + 1 and top <= w[1] < bottom):
        if said and r[0][1] - said[-1][0][1] > 1.6 * (r[0][3] - r[0][1]):
            break
        said.append(r)
    return " ".join(w[4] for r in said for w in r)


def extract_board(pages: Iterable[TextPage]) -> TextResult:
    out = TextResult()
    pages = sorted((p for p in pages if p.section == SECTION), key=lambda p: p.page_index)
    entries, used = _entries(pages)
    if not entries:
        return out
    left_out = [e for e in entries if re.search(r"\bEmeritus\b(?!.*\bdirector\b)", e.values.get("designation", ""), re.I)]
    entries = [e for e in entries if e not in left_out]
    if not entries:
        return out
    value = [{"name": _clean(e.values.get("name") or _SERIAL.sub("", " ".join(ln.text for ln in e.name))),
              "designation": _clean(e.values.get("designation", "")),
              "din": m.group() if (m := _DIN.match(e.values.get("din", ""))) else None} for e in entries]
    first = entries[0].lines[0].page
    marked = [w for e in entries for ln in (*e.name, *e.lines) if ln.page is first for w in ln.words]
    box = (min(w[0] for w in marked), min(w[1] for w in marked), max(w[2] for w in marked), max(w[3] for w in marked))
    shown = "; ".join(f"{v['name']} ({v['designation']})" for v in value)

    def refuse(reason: str) -> TextResult:
        out.issues.append(TextIssue(FIELD, first.page_index, box, shown[:400], f"{RULE}: {reason}"))
        return out

    nos, dins = [e.no for e in entries if e.no is not None], [v["din"] for v in value if v["din"]]
    if bare := [k for k, v in enumerate(value, start=1) if not v["name"] or len(v["designation"]) > 200
                or not _POST.search(v["designation"]) or v["designation"][:1].islower()]:
        return refuse(f"board entry {bare[0]} of {len(value)} has no readable name or designation")
    if len(nos) == len(entries) and nos != list(range(1, len(nos) + 1)):
        return refuse(f"board entries are not numbered 1 to {len(nos)} without a gap: {' '.join(map(str, nos))}")
    if len(set(dins)) != len(dins):
        return refuse("a DIN appears twice")
    before = " ".join(reading_text(p.words).text for p in pages if p.page_index <= first.page_index)
    said = {int(n) if (n := m.group("n").lower()).isdigit() else _NUMBERS[n] for m in _SIZE.finditer(before)}
    if len(said) == 1 and said != {len(value)}:
        return refuse(f"{len(value)} directors read, but the section says the board has {said.pop()}")
    others = [p.page_index for p in used if p is not first]
    notes = tuple([f"continues on PDF page(s) {', '.join(map(str, others))}"] if others else []) + tuple(
        f"left out, not a director: {_clean(' '.join(ln.text for ln in e.name))} ({_clean(e.values['designation'])})"
        for e in left_out)
    out.candidates.append(TextCandidate(FIELD, value, shown, None, None, first.page_index, box, RULE, notes))
    return out
