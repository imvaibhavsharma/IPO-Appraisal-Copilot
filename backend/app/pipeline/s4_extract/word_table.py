"""
Reads one table of figures from the position of its words, for the small tables offer documents print without ruling
lines, where s2_parse/tables.py finds no table (the listed-peer comparison in the Basis for offer price).

- A line of figures is a printed line with five or more figures, "NA"s or placeholders set apart. Lines of figures
  with no paragraph and no new line of headings between them are one table; its columns are where their figures stand,
  and where the word "Standalone" or "Consolidated" stands between the name and the figures (also cut at the line's
  end: "Consolidat" over "ed").
- A heading is every printed cell above the first line of figures, given to the column it stands over (the nearest);
  the header ends upwards at a paragraph or a wide space.
- A row is a line of figures with the name to its left. Names wrap, and the figures may stand level with the first
  line of the name or its middle, so the lines between two lines of figures are parted at the widest space. A figure
  printed on a line of its own goes to its column in that row. Lines above the first group title, under the header,
  are the end of the row before (on the page before), and are left out.
- A line that holds only a group's title ("Listed peers") is no row: the rows after it carry it as their group.
- The table goes on where the next page's first table has the same number of columns under the same or no headings.
- Text only: what a heading or a figure means is the caller's to decide.

Inputs:   pages with word boxes (text layer), what headings are wanted, the pattern of a group's title
Outputs:  WordTable (headings, rows of name and cells, pages, box on the first page) or None
Tests:    tests/test_word_table.py; tests/test_peers.py on the layouts RHPs print
Design:   docs/design.md §6, §7.1
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from app.pipeline.s4_extract.text_fields import Box, TextPage

MARKS = r"(?:\s*(?:[*^#@$~†‡&]+|\(\d{1,2}\)|\[\d{1,2}\]))*"
NUMBER = re.compile(rf"^(?:₹|Rs\.?|INR|[*^#@$~†‡&])?\s*(?P<n>\(?-?\d[\d,]*(?:\.\d+)?%?\)?)\s*(?:%|x|times)?{MARKS}$", re.I)
NONE = re.compile(rf"^(?:-+|–|—|\[\s*[●•.]\s*\]|N\.?\s?[AM]\.?|Nil|Negative|Not (?:meaningful|applicable|available)){MARKS}$",
                  re.I)
# "Standalone" or "Consolidated", or as much of it as a narrow column's line holds ("Standalo", "Consolid")
BASIS = re.compile(r"^(?:standal(?:o(?:ne?)?)?|consolid(?:a(?:t(?:ed?)?)?)?)$", re.I)
_BASIS_WORDS = ("standalone", "consolidated")
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|" \
         r"Nov(?:ember)?|Dec(?:ember)?)"
# The financial year each company's figures are of, in a column of its own: "March 31," over "2026", "FY 2026"
_PERIOD = re.compile(rf"^(?:{_MONTH}\.?\s+\d{{1,2}},?(?:\s+\d{{4}})?|\d{{1,2}}\s+{_MONTH},?(?:\s+\d{{4}})?|"
                     r"(?:FY|Fiscal|Financial\s+Year)\s*’?\d{2,4}(?:-\d{2,4})?)$", re.I)
_TITLE_BASIS = re.compile(r"^\W*(?:on\s+(?:an?\s+)?)?(standalone|consolidated)(?:\s+(?:basis|figures|financials?))?\W*$", re.I)
_FOOTNOTE = re.compile(r"^(?:\(\d{1,2}\)|[*^#@$~†‡&]+)[*^#@$~†‡&]*$")
_FRAGMENT = re.compile(r"^(?:[%)\]]{1,2}|[*^#@$~†‡&]+)$")       # what else a figure or a basis may leave for the next line
_NOTE = re.compile(r"^(?:notes?|source)\b|^(?:[*^#@$~†‡&]|\(?(?:\d{1,2}|[ivx]+|[a-z])[.)]\s)", re.I)
FIGURES = 5                                      # the least on a line of figures


@dataclass
class _Cell:
    text: str
    x0: float
    x1: float
    y0: float
    y1: float

    @property
    def mid(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class WordRow:
    name: str
    cells: list[str]
    group: str | None
    page_index: int


@dataclass
class WordTable:
    page_index: int
    pages: list[int]
    heads: list[str]                              # one per column of figures
    rows: list[WordRow]
    bbox: Box                                     # on the first page
    group: str | None = None                      # the last group's title, for rows on the next page
    basis: str | None = None                      # "Standalone" or "Consolidated" on a line of its own over the table
    lead: str = ""                                # above the first row, but no part of it: the rest of a name begun before
    header: str = field(default="", repr=False)   # the whole header's text


def is_figure(text: str) -> bool:
    return bool(NUMBER.match(text) or NONE.match(text))


def _lines(words: Iterable[tuple]) -> list[list[_Cell]]:
    """The printed lines top to bottom, each cut into cells where the space between two words is no word space."""
    rows: list[list[tuple]] = []
    for w in sorted((w for w in words if str(w[4]).strip()), key=lambda w: (w[1] + w[3], w[0])):
        if rows and (w[1] + w[3] - rows[-1][0][1] - rows[-1][0][3]) / 2 < 0.35 * (w[3] - w[1]):
            rows[-1].append(w)
        else:
            rows.append([w])
    out: list[list[_Cell]] = []
    for row in rows:
        cells: list[_Cell] = []
        for w in sorted(row, key=lambda w: w[0]):
            text, last = str(w[4]), cells[-1] if cells else None
            if above := next((c for c in out[-1] if c.x0 - 2 < (w[0] + w[2]) / 2 < c.x1 + 2 and BASIS.match(c.text)
                              and c.text.lower() + text in _BASIS_WORDS), None) if out else None:
                above.text += text                                                       # "Consolid" over "ated"
                continue
            near = last is not None and w[0] - last.x1 < 0.55 * (w[3] - w[1]) and not BASIS.match(text)
            if near and (_FOOTNOTE.match(text) or not (is_figure(last.text) and is_figure(text))):
                cells[-1] = _Cell(f"{last.text} {text}", last.x0, max(last.x1, w[2]), min(last.y0, w[1]), max(last.y1, w[3]))
            else:
                cells.append(_Cell(text, w[0], w[2], w[1], w[3]))
        if cells:
            out.append(cells)
    return out


def _beside_names(c: _Cell, left: float) -> bool:
    """A basis or a financial year in a column between the names and the figures, away from the table's left edge,
    where a company's name may start with such a word."""
    return bool(BASIS.match(c.text) or _PERIOD.match(c.text)) and c.x0 > left + 20


def _paragraph(line: list[_Cell]) -> bool:
    return any(len(c.text.split()) >= 9 for c in line)


def _headings(line: list[_Cell], figures: list[_Cell]) -> bool:
    """A line of headings under a line of figures: three cells or more from where the figures start, none a figure."""
    start = min(c.x0 for c in figures if is_figure(c.text)) - 5
    return sum(c.x0 >= start for c in line) >= 3 and not any(is_figure(c.text) or BASIS.match(c.text) for c in line)


def _top(line: list[_Cell]) -> float:
    return min(c.y0 for c in line)


def _height(line: list[_Cell]) -> float:
    return max(c.y1 - c.y0 for c in line)


def _columns(lines: list[list[_Cell]], left: float) -> list[tuple[float, float]]:
    """Where the figures of the lines stand, left to right, and what stands beside the names. A number at the left
    edge starts a name ("360 One WAM Limited")."""
    out: list[tuple[float, float]] = []
    for x0, x1 in sorted((c.x0, c.x1) for line in lines for c in line
                         if is_figure(c.text) and c.x0 > left + 3 or _beside_names(c, left)):
        if out and x0 < out[-1][1] - 0.5:
            out[-1] = (out[-1][0], max(out[-1][1], x1))
        else:
            out.append((x0, x1))
    return out


def _nearest(cell: _Cell, columns: list[tuple[float, float]]) -> int:
    return min(range(len(columns)), key=lambda k: abs(cell.mid - sum(columns[k]) / 2))


def _page_tables(page: TextPage, group: re.Pattern) -> list[WordTable]:
    lines = _lines(page.words)
    figures = [k for k, line in enumerate(lines) if sum(is_figure(c.text) for c in line) >= FIGURES]
    runs: list[list[int]] = []
    starts: list[int] = []                                                   # the line each table may start from
    for k in figures:
        last = runs[-1][-1] if runs else 0
        heads = next((j for j in range(last + 1, k) if runs and _headings(lines[j], lines[last])), None)
        if runs and heads is None and not any(_paragraph(line) for line in lines[last + 1:k]):
            runs[-1].append(k)
            continue
        runs.append([k])
        starts.append(0 if heads is None else heads - bool(_TITLE_BASIS.match(" ".join(c.text for c in lines[heads - 1]))))
    ends = [*starts[1:], 0][:len(runs)]
    return [_table(page, lines, run, group, start, end or len(lines))
            for run, start, end in zip(runs, starts, ends, strict=True)]


def _table(page: TextPage, lines: list[list[_Cell]], run: list[int], group: re.Pattern, start: int, stop: int) -> WordTable:
    """The table of these lines of figures, between the line it may start from and the line where the next one does."""
    if len(run) > 1 and all(re.fullmatch(r"\d{1,2}\.?", lines[k][0].text) and len(lines[k]) > 1 for k in run):
        lines = [line[1:] if k in run else line for k, line in enumerate(lines)]                # each row's number
    left = min(c.x0 for line in lines[max(run[0] - 1, 0):run[-1] + 2] if not _paragraph(line) for c in line)
    columns = _columns([lines[k] for k in run], left)
    names_right = max((c.x1 for k in run for c in lines[k] if not is_figure(c.text) and c.x1 <= columns[0][0] + 1),
                      default=columns[0][0])
    names_right = max([names_right, *(c.x1 for k in run for line in lines[k + 1:min(k + 3, stop)] for c in line[:1]
                                      if c.x0 < left + 3 and c.x1 <= columns[0][0] + 1)])       # a name's next lines

    def in_names(c: _Cell) -> bool:
        return c.mid <= names_right and c.x0 < columns[0][0] - 2 and not _beside_names(c, left)

    def title(line: list[_Cell]) -> str | None:
        text = " ".join(c.text for c in line)
        return text if group.search(text) and not any(is_figure(c.text) for c in line) else None

    # the header: up from the first line of figures to a paragraph or a wide space
    top = run[0]
    while top > start and not _paragraph(lines[top - 1]) and _top(lines[run[0]]) - _top(lines[top - 1]) < 170 \
            and _top(lines[top]) - _top(lines[top - 1]) < 2.4 * _height(lines[top - 1]):
        top -= 1
    above = lines[top:run[0]]
    body = max((k for k, line in enumerate(above) if any(not in_names(c) for c in line) and not title(line)), default=-1) + 1
    heads: list[list[str]] = [[] for _ in columns]
    for line in above[:body]:
        for c in line:
            if not in_names(c):
                heads[_nearest(c, columns)].append(c.text)
    header = " ".join(c.text for line in above[:body] for c in line)
    basis = next((m[1].capitalize() for line in reversed(lines[max(top - 1, 0):run[0]])
                  if (m := _TITLE_BASIS.match(" ".join(c.text for c in line)))), None)

    # the lines under the last line of figures that still belong to its name
    end, last = run[-1] + 1, lines[run[-1]]
    while end < stop and _top(lines[end]) - _top(last) < 1.8 * _height(last) \
            and (title(lines[end]) or all(in_names(c) or is_figure(c.text) or _beside_names(c, left)
                                          or _FRAGMENT.match(c.text) for c in lines[end])) \
            and not _NOTE.match(lines[end][0].text):
        last = lines[end]
        end += 1
    if end < stop and title(lines[end]) and _top(lines[end]) - _top(last) < 4 * _height(last):
        end += 1

    # part the lines between two lines of figures, then fill the rows
    rows: list[WordRow] = []
    current: str | None = None
    owner: dict[int, int] = {}
    first = top + body
    for a, b in zip([None, *run], [*run, None], strict=True):
        between = list(range(first if a is None else a + 1, end if b is None else b))
        marks = [k for k in between if title(lines[k])]
        if marks:
            cut = marks[-1] if a is None else marks[0]
        elif a is None or b is None:
            cut = first if a is None else end
        else:
            seq = [a, *between, b]
            gaps = [_top(lines[q]) - _top(lines[p]) for p, q in zip(seq, seq[1:], strict=False)]
            cut = seq[max(range(len(gaps)), key=lambda i: (round(gaps[i], 0), i)) + 1]
        for k in between:
            if k not in marks and (who := a if k < cut else b) is not None:
                owner[k] = who
    first_line = {k: min([j for j, who in owner.items() if who == k] + [k]) for k in run}
    lead = ""
    if len(run) > 1 and first_line[run[0]] < run[0] and all(first_line[k] == k for k in run[1:]):
        above = [j for j, who in owner.items() if who == run[0] and j < run[0]]     # the other rows' names start beside
        lead = " ".join(c.text for j in above for c in lines[j] if in_names(c))     # their figures: this is another's
        owner = {j: who for j, who in owner.items() if j not in above}
    groups: dict[int, str | None] = {}
    for k in range(first, end):
        if t := title(lines[k]):
            current = t
        elif k in run:
            groups[k] = current
    for k in run:
        own = sorted([j for j, o in owner.items() if o == k] + [k])
        name = " ".join(c.text for j in own for c in lines[j] if in_names(c))
        cells = ["" for _ in columns]
        for j in own:
            for c in lines[j]:
                if not in_names(c):
                    at = _nearest(c, columns)
                    whole = cells[at] + c.text                                             # "57.5" over "6"
                    cut = not re.search(r"\.\d\d", cells[at]) and re.fullmatch(r"\(?-?\d[\d,]*\.\d\d\)?%?", whole)
                    cells[at] = whole if cut else f"{cells[at]} {c.text}".strip()
        rows.append(WordRow(name, cells, groups[k], page.page_index))
    used = [c for line in lines[top:end] for c in line]
    box = (min(c.x0 for c in used), min(c.y0 for c in used), max(c.x1 for c in used), max(c.y1 for c in used))
    return WordTable(page.page_index, [page.page_index], [" ".join(h) for h in heads], rows, box, current, basis, lead, header)


def find_tables(pages: Iterable[TextPage], wanted: Callable[[WordTable], bool], *, group: re.Pattern) -> list[WordTable]:
    """The tables whose headings are wanted, each with its rows on the next pages."""
    pages = sorted(pages, key=lambda p: p.page_index)
    out: list[WordTable] = []
    for n, page in enumerate(pages):
        on_page = _page_tables(page, group)
        for k, table in enumerate(on_page):
            goes_on = k == 0 and bool(out) and page.page_index in out[-1].pages    # its rows are in the one before
            if goes_on or not wanted(table):
                continue
            for after in pages[n + 1:] if table is on_page[-1] else ():
                if after.page_index != table.pages[-1] + 1:
                    break
                more = next(iter(_page_tables(after, group)), None)
                if more is None or len(more.heads) != len(table.heads) or not (wanted(more) or not any(more.heads)):
                    break
                if more.basis and table.basis and more.basis != table.basis or {r.name for r in more.rows if r.name} & \
                        {r.name for r in table.rows}:
                    break                                                # the same companies on another basis
                if more.lead and not re.search(r"\b(?:Limited|Ltd\.?)\W*$", table.rows[-1].name, re.I):
                    table.rows[-1].name = f"{table.rows[-1].name} {more.lead}"             # "Our" | "Company"
                for row in more.rows:
                    row.group = row.group or table.group
                table.rows += more.rows
                table.pages.append(after.page_index)
                table.group = more.group or table.group
            out.append(table)
    return out
