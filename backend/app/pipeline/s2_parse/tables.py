"""
Table extraction for ruled tables; header paths per cell; joins tables continued on the next page.

Detection uses PyMuPDF's table finder (strategy "lines", a port of pdfplumber's algorithm) on the page that is
already open, so the RHP is not parsed twice; scanned tables come from OCR (Textract) later. For a whole document the
finder runs in a helper process (ruled_grids.py), because some pages crash it. The grid gives rows
and columns; the text of every cell is rebuilt from the page's words (by word centre) so it carries a box.

- Columns are the ones the body rows draw. A table exported from a word processor splits its header into slivers
  (cell padding drawn as cells) and merges them back in the body, so the cells of most rows that print values are
  the real columns. The label column is the first one of words: empty or numbering columns ("I.", "(a)") before it
  are skipped, and a label indented into the next column is still a label.
- Header rows are the leading rows with no values whose text is bold or only header words ("As at", a date, a
  basis, a unit); a units row may be plain, and a title printed across the grid above them is a title. A phrase
  centred in a merged cell heads exactly the columns that cell covers ("As at" over three year columns). Any other
  phrase heads every column it overlaps, or only the one it lies almost wholly inside. A header row that labels
  only some body columns (e.g. "Consolidated" over one year, "Standalone" over another, with the span shown only by
  an underline) is reported in header_gaps and never filled in from the layout: s4_extract/period_basis fills it
  from what the document says about each period, or leaves the column uncertain. Spacer columns are not counted.
  One heading never covers the same year twice: where a heading's box ends inside a column and seems to, the
  outermost column goes to the heading beside it, only when exactly one such move solves it. Dates of neighbouring
  columns that run together are taken apart, and a heading cut off from its column by a rule heads the figures
  beside it. Where an edge inferred from the figures cuts a heading, a line of as many headings as there are columns
  of figures gives one to each, in order. A word broken inside a narrow heading ("Consolidat ed") is made whole.
- Each body row has its label (joined when printed over several lines, or across a merged row), any note reference
  (when the first column's header says Notes), and its row groups: label-only rows such as "ASSETS" > "Non-current
  assets", each spanning to its "Total ..." (or "Net cash ...") row or, without one, as far as its indented rows
  go or to the next bold subtotal. Values printed a line below their label are moved up to it. A grid row that
  stacks several lines of numbers (a row rule the finder missed) is read as that many rows, a label cell that
  prints a heading above its first line ("Current assets", "(a) Inventories") as two, and so is a total without words
  printed above the next heading ("Current liabilities") in one grid row.
- Column rules the finder missed (most lines of one column holding two or more numbers, apart down the page) are
  added at the white gaps, and header phrases are not joined across them.
- The unit ("₹ million") is read from the header, the caption just above the table, or else the nearest line above
  it that names one. A note naming two different units gives none.
- text_above holds the lines printed between the table and the one before it (or the top of the page), without the
  running header, unless that line names a financial statement: some issuers print the title there.
- A table that starts a page continues the previous page's last table when its columns line up with it and either
  the repeated header matches or it has no header, unless the new page prints a different title above the table
  ("Summary of restated consolidated statement of cash flows" after "... profit and loss" starts a new table even
  with the same columns; the same title repeated, no title, a unit note, or "(continued)" does not). A table with no
  header of its own directly below another on the same page continues it in the same way (assets, then equity and
  liabilities). Joined rows keep their own page.

Everything is in display coordinates: PyMuPDF finds tables on the page as shown, and words come from
text_layer.page_words, so a landscape table on a rotated page reads in its own rows and highlights correctly.
parse_tables caches one JSON per page range and code version (tables/<sha[:2]>/<sha>/<version>/<first>-<last>.json)
and audits once.
Pages are read one at a time. About 0.35 s a page, so callers pass a section's page range, not the whole RHP.

Inputs:   Document pages (PDF bytes from storage)
Outputs:  tables with cells, header paths, boxes
Tests:    tests/test_tables.py: continued table joined by matching headers
Design:   docs/design.md §4.2
Status:   done (see docs/file-ownership.md)
"""

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from itertools import groupby

import pymupdf
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage, check_key
from app.models.document import Document
from app.pipeline.s2_parse.ruled_grids import Grid, RuledGrids, find_grids
from app.pipeline.s2_parse.text_layer import page_words
from app.pipeline.s5_validate.normalise import DATE_PATTERN

ACTOR = "system:s2_parse"
_NUM = re.compile(r"^\(?\s*[-–—]?\s*(?:₹|rs\.?)?\s*\d+(?:,\d{2,3})*(?:\.\d+)?\s*\)?\s*%?\s*[*#^†]*$", re.I)
_NIL = {"-", "–", "—", "--", "[●]", "nil", "na", "n.a.", "n.a", "not applicable"}
_YEAR = re.compile(r"^(?:19|20)\d\d\s*[*#^†‡@]*$")
_DAY_YEAR = re.compile(r"^(?:[1-9]|[12]\d|3[01])\s*,\s*(?:19|20)\d\d$")     # "March" over "31, 2023" (Exicom)
_CUR = r"(?:₹|`|\brs\.?|\binr\b|\b(?:indian\s+)?rupees?\b)"
_CURS = rf"{_CUR}(?:\s*\(\s*{_CUR}\s*\))?"                 # "Indian Rupees (₹) millions"
_UNIT = re.compile(rf"(?:\bin\s+(?:{_CURS}\s*)?|{_CURS}\s*(?:\(?in\s+)?)"
                   r"(millions?|mns?|lakhs?|lacs?|crores?|crs?|billions?|bns?|thousands?)\b"
                   r"(?:\s+of\s+(?:indian\s+)?rupees)?", re.I)
_SCALE = {"m": "million", "l": "lakh", "c": "crore", "b": "billion", "t": "thousand"}
_NOTE = re.compile(r"^(.*\S)\s+(\d{1,2}(?:\.\d{1,2})?(?:\s*\(?[a-z]\)?)?)$")
_PHRASE_GAP = 3.5          # pt between words of one header phrase
_OVERLAP = 2.0             # pt a header phrase must overlap a column to head it
_INSIDE = 0.75             # share of a header phrase inside one column that makes it head only that column
_CENTRED = 0.08            # how far from a merged cell's centre its phrase may sit, as a share of the cell
_CLUSTER_GAP = 10.0        # pt between the words of one heading in a merged cell (justified text is wide)
_MAX_HEADER_ROWS = 12
_CAPTION_ABOVE = 40.0      # pt above the table searched for a units caption
_TOP_MARGIN = 0.06         # running header band, fraction of page height
CODE_VERSION = "v16"         # in the cache key: a change to what is parsed invalidates cached tables
STATEMENT_TITLE = re.compile(
    r"balance sheet|statements? of (?:the )?(?:assets|profit|cash|financial position)|cash flows?\b"
    r"|profit (?:and|&) loss|assets (?:and|&) liabilities", re.I)
_TOP_TITLE = re.compile(                            # printed at the very top of a page, one of these is no running header
    rf"{STATEMENT_TITLE.pattern}|capitali[sz]ation statement|statement of capitali[sz]ation|accounting ratios", re.I)
_NUMBERING = re.compile(r"^\(?(?:[ivxlc]{1,6}|[a-z]|\d{1,2}(?:\.\d{1,2})*)\s*[.):]{0,2}$", re.I)
_SERIAL = re.compile(r"^(?:s|sr|sl|serial)\.?\s*(?:no|nos|number)?\.?$", re.I)
HEADER_WORDS = frozenset("""as at on of for the and to from year years period periods month months monthly quarter half
    nine six three twelve ended ending end fiscal fiscals financial fy january february march april may june july august
    september october november december jan feb mar apr jun jul aug sep sept oct nov dec st nd rd th note notes no nos ref
    refer annexure schedule particulars consolidated standalone restated audited unaudited in rs inr million millions mn
    lakh lakhs lac lacs crore crores billion thousand amount amounts rupees indian""".split())

Box = tuple[float, float, float, float]


def is_value(text: str) -> bool:
    """A printed amount, ratio or nil marker; a bare year is a header, not a value."""
    t = text.strip()
    if not t or _YEAR.match(t):
        return False
    return t.lower() in _NIL or bool(_NUM.match(t))


def find_unit(text: str) -> str | None:
    """The currency unit a note names ("₹ in million", "INR Mn", "Rs. in lacs"); None for none or for two."""
    found = {_SCALE[m.group(1)[0].lower()] for m in _UNIT.finditer(text)}
    return f"₹ {found.pop()}" if len(found) == 1 else None


_UNIT_NOISE = re.compile(
    r"\b(?:unless|except)\s+(?:(?:as|where|if)\s+)?(?:otherwise\s+)?(?:stated|indicated|specified|mentioned)(?:\s+otherwise)?\b"
    r"|\bexcept\s+(?:for\s+)?(?:the\s+)?(?:share|shares|per\s+share|number\s+of\s+shares|earnings?\s+per\s+(?:equity\s+)?share|eps)\b"
    r"[^()|]*|\b(?:all\s+)?(?:the\s+)?(?:amounts?|figures?)\b(?:\s+(?:are|is))?(?:\s+(?:in|stated\s+in|expressed\s+in))?", re.I)


def without_unit(text: str) -> str:
    """A header phrase without its unit note and what goes with it ("All amounts in ₹ lakhs, unless otherwise
    stated"); "" when nothing else is printed. A phrase with no unit note is left as printed, boilerplate aside."""
    rest = _UNIT_NOISE.sub(" ", _UNIT.sub(" ", text))
    if rest == text:
        return text
    rest = re.sub(r"\s+", " ", re.sub(r"\(\s*[,;:\s]*\)|\[\s*[,;:\s]*\]", " ", rest)).strip(" ,;:-–")
    return rest if re.search(r"[^\W_]", rest) and not re.fullmatch(r"\(?\s*(?:in|rs\.?|inr)?\s*\)?", rest, re.I) else ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


@dataclass
class Row:
    page_index: int
    label: str
    indent: float
    cells: list[str]
    boxes: list[Box | None]
    label_bbox: Box | None = None
    note: str | None = None
    groups: list[str] = field(default_factory=list)
    bold: bool = False                   # every word of the label is bold (headers and subtotals)

    @property
    def label_only(self) -> bool:
        return bool(self.label) and not any(self.cells)


@dataclass(frozen=True)
class Cell:
    page_index: int
    row: int
    col: int
    text: str
    bbox: Box | None
    row_label: str
    row_groups: tuple[str, ...]
    note: str | None
    col_header: tuple[str, ...]


@dataclass
class Table:
    page_index: int                      # first page
    table_no: int                        # position on the first page
    pages: list[int]
    bbox: Box                            # on the first page, display coordinates
    columns: list[tuple[str, ...]]       # header path per column; column 0 heads the row labels
    header_rows: int
    header_gaps: list[int]               # body columns left unlabelled by a partly filled header row
    unit: str | None
    col_edges: list[float]               # x edges, for joining continuations
    rows: list[Row]
    last_on_page: bool = True
    text_above: str = ""                 # lines printed above it, back to the table before it, one per line

    @property
    def heading(self) -> str:
        """Everything printed over the row labels: the lines above the table and the label column's own header, where
        a title printed inside the table's frame ends up."""
        return "\n".join([self.text_above, *(self.columns[0] if self.columns else ())]).strip("\n")

    def cells(self) -> Iterator[Cell]:
        for r, row in enumerate(self.rows):
            for c, text in enumerate(row.cells, start=1):
                if text:
                    yield Cell(row.page_index, r, c, text, row.boxes[c - 1], row.label, tuple(row.groups), row.note,
                               self.columns[c] if c < len(self.columns) else ())

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Table":
        rows = [Row(**{**r, "boxes": [tuple(b) if b else None for b in r["boxes"]],
                       "label_bbox": tuple(r["label_bbox"]) if r["label_bbox"] else None}) for r in d["rows"]]
        return cls(**{**d, "rows": rows, "bbox": tuple(d["bbox"]), "columns": [tuple(c) for c in d["columns"]]})


# --- one page ------------------------------------------------------------------------------------------------
def _bold_boxes(page: pymupdf.Page) -> list[Box]:
    """Boxes of bold text spans, in display coordinates."""
    out = []
    matrix = page.rotation_matrix if page.rotation else None        # looked up once: it is slow per span
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["text"].strip() and (span["flags"] & 16 or "bold" in span["font"].lower()):
                    r = pymupdf.Rect(span["bbox"])
                    if matrix is not None:
                        r = r * matrix
                        r.normalize()
                    out.append(tuple(r))
    return out


def _column_edges(cells: list[Box]) -> list[float]:
    xs = sorted({round(c[0], 1) for c in cells} | {round(max(c[2] for c in cells), 1)})
    edges: list[float] = []
    for x in xs:
        if not edges or x - edges[-1] > 2:
            edges.append(x)
    return edges


def _lines_of(words: list[tuple], within: float = 0.5) -> list[list[tuple]]:
    """Words grouped into printed lines, top to bottom; a word may sit `within` of its height off its line."""
    out: list[tuple[float, list[tuple]]] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if out and abs(out[-1][0] - yc) < (w[3] - w[1]) * within:
            out[-1][1].append(w)
        else:
            out.append((yc, [w]))
    return [ws for _, ws in out]


def _reading_order(words: list[tuple]) -> list[tuple]:
    """Line by line, left to right. A raised footnote mark ("employed(7)") lifts its word a little and still belongs
    to its line; the next line of a stacked header, set closer than usual, doesn't."""
    return [w for line in _lines_of(words, within=0.35) for w in sorted(line, key=lambda w: w[0])]


def _text(ws: list[tuple]) -> str:
    return " ".join(w[4] for w in _reading_order(ws))


def _body_edges(cells: list[Box], bands: list[tuple[float, float]], words: list[tuple]) -> list[float]:
    """Column edges as most rows that print values draw them (their merged cells), else every edge of the grid."""
    edges = _column_edges(cells)
    grid = _cell_words(bands, edges, words)
    nearest = lambda x: min(range(len(edges)), key=lambda i: abs(edges[i] - x))         # noqa: E731
    votes: Counter[tuple[tuple[int, int], ...]] = Counter()
    for (y0, y1), row in zip(bands, grid, strict=True):
        yc = (y0 + y1) / 2
        spans = sorted({(nearest(c[0]), nearest(c[2])) for c in cells if c[1] <= yc <= c[3]})
        tiled = spans and spans[0][0] == 0 and spans[-1][1] == len(edges) - 1 and all(
            a[1] == b[0] for a, b in zip(spans, spans[1:], strict=False))
        if not tiled:
            continue
        held = [[p[3] for p in _phrases([w for ws in row[a:b] for w in ws])] for a, b in spans]
        run_in = sum(map(is_value, held[0])) and len(held[0]) > 1         # values printed in the label's cell
        if not run_in and any(len(h) == 1 and is_value(h[0]) for h in held[1:]) \
                and all(sum(map(is_value, h)) < 2 for h in held):
            votes[tuple(spans)] += 1
    if not votes:
        return edges
    spans = max(votes, key=lambda k: (votes[k], len(k)))
    return [edges[a] for a, _ in spans] + [edges[spans[-1][1]]]


def _runs_over(row: list[list[tuple]]) -> bool:
    """Whether a sentence starts in the row's first column and goes on over its edge into the next."""
    for line in _lines_of([w for ws in row[:2] for w in ws]):
        left, right = [w for w in line if w in row[0]], [w for w in line if w in row[1]]
        if left and right and len(line) >= 4 and min(w[0] for w in right) - max(w[2] for w in left) <= _PHRASE_GAP:
            return True
    return False


def _label_columns(grid) -> tuple[int, int]:
    """(first, last) column of the row labels: the first column of words, after empty or numbering columns, and the
    columns after it that hold a label only where it has none (labels indented into their own column) or nothing but
    the item's number ("(a)" beside "Owners of the parent"). A column of numbers in which a few labels start, printed
    across both ("I Revenue" above "Revenue from operations", KSH International), goes with the labels beside it."""
    grid = list(grid)
    while len(grid) > 2 and not any(is_value(_text(ws)) for ws in grid[-1]) and _runs_over(grid[-1]):
        grid.pop()                                      # a remark under the last line, printed from edge to edge
    texts = [[_text(ws) for ws in row] for row in grid]
    n = len(texts[0])
    filled = [[t[c] for t in texts if t[c]] for c in range(n)]
    worded = [sum(len(re.findall(r"[^\W\d_]", t)) >= 3 and not is_value(t) for t in col) for col in filled]

    def skipped(c: int) -> bool:
        """Numbering only, line by line, below the column's own heading ("Sr. No."): a title may stand above it."""
        top = next((r + 1 for r, t in enumerate(texts) if _SERIAL.match(t[c])), 0)
        return all(_NUMBERING.match(_text(line)) for row in grid[top:] for line in _lines_of(row[c]))

    first = 0
    while first < n - 2 and skipped(first):
        first += 1
    numbers = sum(bool(_NUMBERING.match(t)) for t in filled[first])
    beside = numbers >= max(2, worded[first]) and worded[first] + numbers >= 0.9 * len(filled[first])
    if not beside and (worded[first] < 2 or worded[first] < len(filled[first]) / 2):
        return 0, 0                                     # no such column: the first one, as printed
    last = first

    def labelled_twice(row: list[list[tuple]]) -> bool:
        """Words on one line in both columns, apart: a label that runs on over the edge ("Revenue | from operations")
        is one label."""
        edge = min((w[0] for w in row[last + 1]), default=None)
        for line in _lines_of([w for ws in row[first:last + 2] for w in ws]) if edge is not None else []:
            right = [w for w in line if w in row[last + 1]]
            left = [w for w in line if w not in right]
            if left and right and not _NUMBERING.match(_text(left)) \
                    and min(w[0] for w in right) - max(w[2] for w in left) > _PHRASE_GAP:
                return True
        return False

    while last < n - 2 and worded[last + 1] >= 3 and worded[last + 1] > 0.8 * len(filled[last + 1]):
        both = sum(map(labelled_twice, grid))
        if both > 0.1 * len(filled[last + 1]):
            break
        last += 1
    return (first, last) if last > first or not beside else (0, 0)


def _union(boxes: list[Box]) -> Box | None:
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _phrases(words: list[tuple], breaks: list[float] = ()) -> list[tuple[float, float, float, str]]:
    """Words grouped into phrases on one text line: (y_centre, x0, x1, text). A phrase never crosses a break, and
    a word that starts left of the phrase's end (the next line of a stacked header) starts a new one."""
    out: list[list] = []
    for w in _reading_order(words):
        yc = (w[1] + w[3]) / 2
        if (out and abs(out[-1][0] - yc) < (w[3] - w[1]) / 2 and -1.0 <= w[0] - out[-1][2] <= _PHRASE_GAP
                and not any(out[-1][2] <= x <= w[0] for x in breaks)):
            out[-1][2] = max(out[-1][2], w[2])
            out[-1][3] += " " + w[4]
        else:
            out.append([yc, w[0], w[2], w[4]])
    return [tuple(p) for p in out]


def _cell_words(row_bands, col_edges, words) -> list[list[list[tuple]]]:
    n_cols = len(col_edges) - 1
    grid: list[list[list[tuple]]] = [[[] for _ in range(n_cols)] for _ in row_bands]
    for w in words:
        xc, yc = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        r = next((i for i, (y0, y1) in enumerate(row_bands) if y0 <= yc <= y1), None)
        c = next((i for i in range(n_cols) if col_edges[i] <= xc <= col_edges[i + 1]), None)
        if r is not None and c is not None:
            grid[r][c].append(w)
    return grid


def _wide_labels(grid, bands, col_edges, cells: list[Box]) -> None:
    """A label printed across a merged cell ("CASH FLOW FROM OPERATING ACTIVITIES" over the whole row) is one label:
    its words do not belong to the value columns it runs over. A merged cell that prints a value is left alone."""
    if len(col_edges) < 3:
        return
    reach = (col_edges[1] + col_edges[2]) / 2
    wide = [c for c in cells if c[0] < col_edges[1] - 2 and c[2] >= reach]
    for (y0, y1), row in zip(bands, grid, strict=True):
        yc = (y0 + y1) / 2
        for x0, top, x1, bottom in wide:
            if not top <= yc <= bottom:
                continue
            inside = [[w for w in ws if x0 <= (w[0] + w[2]) / 2 <= x1] for ws in row]
            moved = [w for ws in inside[1:] for w in ws]
            text = _text([w for ws in inside for w in ws])
            if moved and inside[0] and not (_is_header_text([text]) and len(re.findall(r"\b(?:19|20)\d\d\b", text)) > 1) \
                    and not any(is_value(p[3]) for p in _phrases([w for ws in inside for w in ws])):
                row[0] = row[0] + moved
                for c in range(1, len(row)):
                    row[c] = [w for w in row[c] if w not in moved]


def _is_header_text(cells: list[str]) -> bool:
    """Only header words: a period, a basis, a unit, "Notes". Tells a plain (not bold) header from a body row."""
    words = [w for t in cells for w in re.findall(r"[^\W\d_]+", t.lower().replace("(s)", ""))]           # "No(s)"
    return any(cells) and all(w in HEADER_WORDS for w in words) and (
        bool(words) or all(_YEAR.match(t.strip()) or _DAY_YEAR.match(t.strip()) for t in cells if t))


_HEAD_LABEL = re.compile(r"^particulars?\b", re.I)            # the label column's own heading


def _is_heading_row(row: list[str], whole: str = "") -> bool:
    """A row headed "Particulars": part of the header whatever its other cells split into ("30 | June, 2026"). `whole`:
    the other cells' words line by line, for a unit note that runs across them."""
    return bool(_HEAD_LABEL.match(row[0])) and (all(
        not t or _is_header_text([t]) or find_unit(t) or re.fullmatch(r"[1-9]|[12]\d|3[01]", t.strip()) for t in row[1:])
        or bool(find_unit(whole)) and _is_header_text([without_unit(whole)]))


_GROUP_TITLE = re.compile(r"^(?:[a-z&/-]+\s+){1,4}(?:measures?|metrics|kpis?|indicators?|parameters?|ratios?)\s*:?$", re.I)


_CURRENCY_ONLY = re.compile(r"₹|\b(?:in|rs|inr|indian|rupees?|all|amounts?|figures?|are)\b", re.I)


def _names_only_the_currency(text: str) -> bool:
    """"(in ₹, unless otherwise stated)" above a header: no scale, and nothing of a heading either."""
    return bool(re.search(r"₹|\b(?:rs|inr|rupees?)\b", text, re.I)) and not re.search(
        r"[^\W_]", _CURRENCY_ONLY.sub(" ", _UNIT_NOISE.sub(" ", text)))


def _unit_lines(grid: list[list[list[tuple]]]) -> str | None:
    """Takes a unit note printed as a line of its own across the headings ("(₹ million, except where stated otherwise)" below
    the dates, Euro Pratik) out of the cells it is cut up into. The unit it names."""
    unit = None
    for row in grid[:_MAX_HEADER_ROWS]:
        if any(is_value(_text(ws)) for ws in row[1:]):
            break
        lines = _lines_of([w for ws in row for w in ws])
        if not any(_text(ws) for ws in row[:1]) and _names_only_the_currency(_text([w for ws in row for w in ws])):
            row[:] = [[] for _ in row]
            continue
        for line in lines if len(lines) > 1 else []:
            named, rest = find_unit(text := _text(line)), _text([w for ws in row for w in ws if w not in line])
            if named and not without_unit(text) and len(re.findall(r"\b(?:19|20)\d\d\b", rest)) > 1 \
                    and sum(any(w in ws for w in line) for ws in row) > 1:
                unit = unit or named
                for c, ws in enumerate(row):
                    row[c] = [w for w in ws if w not in line]
    return unit


def _header_extent(texts: list[list[str]], bold: list[bool], wholes: list[str] = ()) -> tuple[int, list[int]]:
    """(header rows, those of them that print a title across the grid above the column headings). A frame drawn round
    the page's running title too ("Anjali LabTech Limited | CIN: ...") has titles above the row headed "Particulars";
    a title over a group of rows ("Financial Measures"), printed below the dates, is no part of the header."""
    end, titles, seen = 0, [], False
    wholes = wholes or [""] * len(texts)
    headed = next((r for r, row in enumerate(texts[:_MAX_HEADER_ROWS]) if _is_heading_row(row, wholes[r])), None)
    unheaded = headed is None
    if unheaded:                                            # or the first row of dates, over labels with no heading
        headed = next((r for r, row in enumerate(texts[:_MAX_HEADER_ROWS]) if not row[0] and _is_header_text(row[1:])
                       and sum(bool(re.search(r"\b(?:19|20)\d\d\b", t)) for t in row[1:]) > 1), 0)
        headed = 0 if any(_HEAD_LABEL.match(t) for row in texts[:headed] for t in row) else headed
    dated: set[int] = set()
    for r, row in enumerate(texts[:_MAX_HEADER_ROWS]):
        joined = " ".join(t for t in row if t)
        if not joined:
            continue
        if seen and not row[0] and len(dated) > 1 and _GROUP_TITLE.match(joined):
            break
        dated |= {c for c, t in enumerate(row) if c and re.search(r"\b(?:19|20)\d\d\b", t)}
        if _is_heading_row(row, wholes[r]):
            end, seen = r + 1, True
            continue
        valued = any(is_value(t) for t in row[1:])
        if (
            r < headed
            and not (bold[r] if unheaded else not row[0])
            and any(row[1:])
            and not valued
            and not _is_header_text(row[1:])
        ):
            titles.append(r)
            continue
        if (find_unit(joined) or find_unit(wholes[r])) and not valued and (
                len(joined) < 80 or not without_unit(wholes[r] or joined)):
            end = r + 1                                 # units row, bold or not
        elif valued:
            break
        elif row[0] and not any(row[1:]):
            if seen:
                break                                   # the first row label
            titles.append(r)                            # a title, if column headings follow
        elif bold[r] or _is_header_text(row[1:]):
            end, seen = r + 1, True
        else:
            break
    return end, [r for r in titles if r < end]


_DATE = re.compile(DATE_PATTERN, re.I)
_RUN_TOGETHER = re.compile(rf"(?:{DATE_PATTERN})\s+(?:(?:{DATE_PATTERN})|\d{{1,2}}(?:st|nd|rd|th)?$)", re.I)


_NEXT_HEADING = re.compile(r"end(?:ed|ing) for|(?:at|on|of) as", re.I)


def _headings_in(line: list[tuple]) -> list[list[tuple]]:
    """A line of headings printed so close that they run together ("For the period ended For the year ended", Park Medi), cut
    where the next one starts."""
    line = sorted(line, key=lambda w: w[0])
    pairs = [(a[4].lower().strip(",:"), b[4].lower()) for a, b in zip(line, line[1:], strict=False)]
    at = [i + 1 for i, pair in enumerate(pairs) if _NEXT_HEADING.fullmatch(" ".join(pair))]
    return [line[a:b] for a, b in zip([0, *at], [*at, len(line)], strict=True)]


def _header_phrases(words: list[tuple], breaks: list[float] = ()) -> list[tuple[float, float, float, str]]:
    """The phrases of a header row. Where the dates of neighbouring columns run together, or an inferred column edge
    cuts one ("31 | March, 2024"), every full date is a phrase of its own."""
    repeated = [line for line in _lines_of(words, within=0.35) if len(_headings_in(line)) > 1]
    if repeated:
        rest = [w for w in words if not any(w in line for line in repeated)]
        return sorted([p for line in repeated for part in _headings_in(line) for p in _phrases(part)]
                      + (_header_phrases(rest, breaks) if rest else []), key=lambda p: (round(p[0]), p[1]))
    phrases = _phrases(words, breaks)

    def dates_in(ps) -> int:
        return sum(len(_DATE.findall(p[3])) for p in ps)

    cut = bool(breaks) and dates_in(_phrases(words)) > dates_in(phrases)
    if not cut and not any(_RUN_TOGETHER.search(p[3]) for p in phrases):
        return phrases
    dates, rest = [], []
    for line in _lines_of(words, within=0.35):
        line = sorted(line, key=lambda w: w[0])
        i = 0
        while i < len(line):
            n = next((n for n in (4, 3, 2) if i + n <= len(line)
                      and _DATE.fullmatch(" ".join(w[4] for w in line[i:i + n]))), 0)
            if n:
                part = line[i:i + n]
                dates.append(((part[0][1] + part[0][3]) / 2, part[0][0], part[-1][2], " ".join(w[4] for w in part)))
            else:
                rest.append(line[i])
            i += n or 1
    return sorted(_phrases(rest, breaks) + dates, key=lambda p: (round(p[0]), p[1]))


_NOTES_HEAD = re.compile(r"^(?:notes?|annexure|schedule|ref(?:erence)?)\b", re.I)


def _in_order(rows: dict[int, list[tuple]], breaks: list[float],
              used: list[int]) -> dict[int, tuple[dict[tuple, int], list[tuple]]]:
    """Per header row, the phrases of the lines that print as many headings as there are columns of figures, each with
    the column it heads, in order, and the words of those lines; only where an inferred column edge runs through one of
    them ("For the year ended March | For the | year ended March"), and then for the header's other lines of as many
    too ("31st March" over "2025")."""
    full = {r: [(line, whole) for line in _lines_of(words, within=0.35)
                if len(whole := _phrases(line)) > 1 and len(whole) == len(used)] for r, words in rows.items()}
    if not any(p[1] < x < p[2] for lines in full.values() for _, whole in lines for p in whole for x in breaks):
        return {}
    return {r: ({p: c for _, whole in lines for p, c in zip(whole, used, strict=True)},
                [w for line, _ in lines for w in line]) for r, lines in full.items()}


_BROKEN = re.compile(r"\b([^\W\d_]{3,}) ([^\W\d_]{1,4})\b")


def _made_whole(text: str) -> str:
    """A heading with the words a narrow column broke joined again: "(Consolidat ed)", "(Standalo ne)"."""
    def join(m: re.Match) -> str:
        a, b = m.group(1).lower(), m.group(2).lower()
        return m.group(1) + m.group(2) if a + b in HEADER_WORDS and a not in HEADER_WORDS else m.group(0)

    return _BROKEN.sub(join, text)


def _heads(p: tuple, phrases: list[tuple], col_edges: list[float], cells: list[Box]) -> list[int]:
    """The columns a header phrase heads: those of the merged cell it is centred in, else those it overlaps."""
    yc, x0, x1, _ = p
    n_cols = len(col_edges) - 1
    holding = [c for c in cells if c[0] <= (x0 + x1) / 2 <= c[2] and c[1] <= yc <= c[3]]
    if holding:
        cell = min(holding, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
        covered = [c for c in range(n_cols) if min(cell[2], col_edges[c + 1]) - max(cell[0], col_edges[c])
                   >= 0.5 * (col_edges[c + 1] - col_edges[c])]
        line = sorted((q for q in phrases if abs(q[0] - yc) < 3 and cell[0] <= (q[1] + q[2]) / 2 <= cell[2]),
                      key=lambda q: q[1])
        one = all(b[1] - a[2] <= _CLUSTER_GAP and not re.search(rf"\b(?:{_NEXT_HEADING.pattern})\b", f"{a[3]} {b[3]}", re.I)
                  for a, b in zip(line, line[1:], strict=False))
        off = abs((line[0][1] + line[-1][2]) / 2 - (cell[0] + cell[2]) / 2) if line else 0.0
        if len(covered) > 1 and 0 not in covered and one and off <= max(6.0, _CENTRED * (cell[2] - cell[0])):
            return covered
    overlaps = [min(x1, col_edges[c + 1]) - max(x0, col_edges[c]) for c in range(n_cols)]
    inside = [c for c in range(n_cols) if overlaps[c] >= _INSIDE * max(x1 - x0, 0.1)]
    return inside or [c for c in range(n_cols) if overlaps[c] > _OVERLAP]


def value_tokens(words: list[tuple]) -> list[tuple[float, float, float, str]]:
    """Printed figures on their lines: (y_centre, x0, x1, text). A bracket, sign or percent mark printed as a word of
    its own is joined to its number; two figures side by side stay two."""
    out: list[list] = []
    for w in _reading_order(words):
        yc = (w[1] + w[3]) / 2
        prev = out[-1] if out else None
        if (prev and abs(prev[0] - yc) < (w[3] - w[1]) / 2 and -1.0 <= w[0] - prev[2] <= _PHRASE_GAP
                and (re.search(r"(?:^|[\s(])[(₹-]$", prev[3]) or w[4] in (")", "%", ")%", "%)"))
                and is_value((prev[3] + w[4]).strip("()₹-% ") or "x")):
            prev[2], prev[3] = w[2], prev[3] + w[4]
        else:
            out.append([yc, w[0], w[2], w[4]])
    return [tuple(t) for t in out]


def _missing_edges(grid, col_edges) -> list[float]:
    """Column rules the finder missed: a column that prints two or more figures on most of its lines, cleanly apart
    down the page, or on every one of a few lines below as many dates. The edges are the white gaps between them."""
    extra = []
    for c in range(1, len(col_edges) - 1):
        lines: list[list[tuple]] = []
        singles = 0
        dates = max((len(_DATE.findall(_text(line))) for row in grid[:_MAX_HEADER_ROWS] for line in _lines_of(row[c])),
                    default=0)
        for row in grid:
            for _, group in groupby(value_tokens(row[c]), key=lambda t: round(t[0])):
                tokens = list(group)
                if not all(is_value(t[3]) for t in tokens):
                    continue
                if len(tokens) > 1:
                    lines.append(tokens)
                else:
                    singles += 1
        below_dates = bool(lines) and not singles and all(len(line) == dates for line in lines)
        if not below_dates and (len(lines) < 3 or len(lines) < 2 * singles):
            continue
        spans: list[list[float]] = []
        for _, x0, x1, _ in sorted((t for line in lines for t in line), key=lambda t: t[1]):
            if spans and x0 <= spans[-1][1] + 1.0:
                spans[-1][1] = max(spans[-1][1], x1)
            else:
                spans.append([x0, x1])
        apart = all(len({i for i, sp in enumerate(spans) if sp[0] - 1 <= (t[1] + t[2]) / 2 <= sp[1] + 1}) == 1
                    for line in lines for t in line)
        usual, times = Counter(len(line) for line in lines).most_common(1)[0]        # "(0 00)" is one figure in two pieces
        if len(spans) == usual and times >= 0.8 * len(lines) and apart:
            extra += [round((p[1] + q[0]) / 2, 1) for p, q in zip(spans, spans[1:], strict=False)]
    return extra


_LETTER = re.compile(r"\(?[A-Z]\)?")
_SPLIT_FIGURE = re.compile(r"(?<=\d)\s+(?=,\d{2,3}(?:[,.)]|$))")       # "9 ,907.93" (Sagility)
_GROUPED = r"\(?-?\d{1,3}(?:,\d{2,3})*"


def _join_wrapped_figures(grid, start: int) -> None:
    """A figure too wide for its column runs over ("1,32,674.9" above "5", Afcons): one figure again, where the two lines
    together are well formed with the decimals this table prints and the first alone is not. Every cell of the row that
    holds more than one line must be such a figure, else the lines are rows of their own."""
    lines = {(r, c): _lines_of(grid[r][c]) for r in range(start, len(grid)) for c in range(1, len(grid[r]))}
    single = [_text(ls[0]) for ls in lines.values() if len(ls) == 1 and is_value(_text(ls[0]))]
    decimals = Counter(len(m.group(1)) for t in single if (m := re.search(r"\.(\d+)\)?$", t)))
    usual, times = max(decimals.items(), key=lambda kv: kv[1], default=(0, 0))
    if times < 5 or times < 0.8 * sum(decimals.values()):
        return
    whole = re.compile(rf"{_GROUPED}\.\d{{{usual}}}\)?")

    def closed(text: str) -> bool:
        return whole.fullmatch(text) is not None and text.startswith("(") == text.endswith(")")

    for r in range(start, len(grid)):
        wrapped = {c: ls for c in range(1, len(grid[r])) if len(ls := lines[r, c]) > 1}
        if wrapped and all(len(ls) == 2 and len(ls[0]) == len(ls[1]) == 1 and closed(ls[0][0][4] + ls[1][0][4])
                           and not closed(ls[0][0][4]) and "," in ls[0][0][4] for ls in wrapped.values()):
            for c, ((top,), (tail,)) in wrapped.items():
                grid[r][c] = [(*top[:3], top[3], top[4] + tail[4], *top[5:])]


def _realign(grid, start: int) -> None:
    """Values printed a line below their label (label top-aligned, numbers bottom-aligned in a tall row) land in
    the next grid row. When a row's values sit wholly above its own label line and the row above has a label
    but no values, the values belong to the row above."""
    for r in range(start + 1, len(grid)):
        label, prev_label = grid[r][0], grid[r - 1][0]
        values = [w for ws in grid[r][1:] for w in ws]
        if not (label and prev_label and values) or any(grid[r - 1][1:]):
            continue
        if (max(w[3] for w in values) <= min(w[1] for w in label) + 1
                and min(w[1] for w in values) >= min(w[1] for w in prev_label) - 1):
            for c in range(1, len(grid[r])):
                grid[r - 1][c], grid[r][c] = grid[r][c], []


# "(ia) Lease liabilities" is Schedule III's own number
ITEM = re.compile(r"^\(?(?:[ivx]{1,5}|i[a-c]|[a-z]|\d{1,2})\s*[.)]\s*\(?(?=[A-Z])"
                  r"|^[IVX]{1,5}\s*[.)]\s*(?=\S)|^[A-Z][.)]\s+(?=[A-Z])"
                  r"|^\(?(?:[ivx]{1,5}|[a-z])\)\s*(?=[a-z]{3})")             # "ii) total outstanding dues of ..."
GROUP_HEADING = re.compile(
    r"^(?:\(?[a-z\d]{1,4}[.)]\s*)?(?:(?:non\s?-?\s?)?current (?:assets|liabilities)|financial (?:assets|liabilities)|assets"
    r"|liabilities|equity(?: and liabilities)?|income|expenses|tax expenses?)\s*:?$", re.I)


def _split_stacked(grid, start: int) -> list[list[list[tuple]]]:
    """Grid rows that hold several printed lines (the finder missed a row rule): when a value column stacks two or
    more numbers, each line of numbers is its own row, and a label line goes with the numbers beside or below it. The
    sign of a negative figure may stand at the left edge of its cell, apart from it ("-    85.40", Saraswati Saree), and a
    column beside the totals may print the letter of a total ("A") among its figures."""
    out = grid[:start]
    for row in grid[start:]:
        stacks = []
        for ws in row[1:]:
            lines = [(_middle(line), _text(line)) for line in _lines_of(ws)]
            figures = [y for y, text in lines if is_value(text)]
            if len(figures) > 1 and len({round(y) for y in figures}) == len(figures) == sum(
                    1 for _, text in lines if not _LETTER.fullmatch(text)):
                stacks.append(figures)
        if not stacks:
            out.append(row)
            continue
        height = max(w[3] - w[1] for ws in row for w in ws)
        at = []
        for y in sorted(y for ys in stacks for y in ys):
            if not at or y - at[-1] > height * 0.45:
                at.append(y)
        rows: list[list[list[tuple]]] = [[[] for _ in row] for _ in at]
        for c, ws in enumerate(row):
            for w in ws:
                yc = (w[1] + w[3]) / 2
                i = next((i for i, y in enumerate(at) if yc <= y + height * 0.45), len(at) - 1)
                rows[i][c].append(w)
        _back_to_its_label(rows, at, height)
        out += rows
    return out


def _back_to_its_label(rows: list[list[list[tuple]]], at: list[float], height: float) -> None:
    """Figures printed beside the first line of a label that runs on ("Net cash flow used in operating 439.46" above
    "activities (A)", Rubicon): the lines that go on with it belong to it, not to the figures below. A line goes on
    where it starts in lower case, is only a formula, or is set in from both the line above and the line below it."""
    for i in range(1, len(rows)):
        lines = _lines_of(rows[i][0])
        above = _lines_of(rows[i - 1][0])
        if not above or abs(_middle(above[-1]) - at[i - 1]) > height * 0.45:
            continue                                       # the figures above do not stand beside their label's last line
        k = 0
        while k < len(lines) and _middle(lines[k]) < at[i] - height * 0.45:
            text, x = _text(lines[k]), min(w[0] for w in lines[k])
            set_in = k + 1 < len(lines) and x > min(w[0] for w in above[-1]) + 6 and min(w[0] for w in lines[k + 1]) < x - 6
            if not (
                _starts_lower(text) and not text.startswith(("-", "–", "•")) or _ONLY_FORMULA.match(text) or k == 0 and set_in
            ):
                break
            k += 1
        if k:
            rows[i - 1][0] = rows[i - 1][0] + [w for line in lines[:k] for w in line]
            rows[i][0] = [w for line in lines[k:] for w in line]


_ONLY_FORMULA = re.compile(r"^\(?[A-Z]\)?(?:\s*[+\-]\s*\(?[A-Z]\)?)*\s*$")       # "(A)", "(A)+(B)+(C)"


def _middle(line: list[tuple]) -> float:
    return (min(w[1] for w in line) + max(w[3] for w in line)) / 2


def _split_items(grid, start: int) -> list[list[list[tuple]]]:
    """A label cell that prints a heading and its first line ("Current assets" above "(a) Inventories"), or two
    numbered lines, is that many rows. The figures go with the line they are printed beside; figures wholly above a
    heading are the total, without words, of what stands before it."""
    out = grid[:start]
    for row in grid[start:]:
        lines = _lines_of(row[0])
        figures = [w for ws in row[1:] for w in ws]
        if figures and GROUP_HEADING.match(_text(row[0])) and max(w[3] for w in figures) <= min(w[1] for w in row[0]) + 1:
            out += [[[], *row[1:]], [row[0], *([] for _ in row[1:])]]
            continue
        starts = [k for k in range(1, len(lines)) if ITEM.match(_text(lines[k])) or GROUP_HEADING.match(_text(lines[k - 1]))]
        if not starts:
            out.append(row)
            continue
        parts = [[w for line in lines[a:b] for w in line]
                 for a, b in zip([0, *starts], [*starts, len(lines)], strict=True)]
        values = [w for ws in row[1:] for w in ws]
        owner = len(parts) - 1
        if values:
            y = sum((w[1] + w[3]) / 2 for w in values) / len(values)
            owner = max((k for k, ws in enumerate(parts) if min(w[1] for w in ws) <= y), default=0)
        for k, ws in enumerate(parts):
            out.append([ws, *(row[1:] if k == owner else [[] for _ in row[1:]])])
    return out


def _regroup(heads: list[dict[int, tuple]], used: list[int]) -> bool:
    """One heading cannot have two separately printed "2026" columns below it. Where the columns seem to say so, the
    box of a heading ends inside a column (Jio Platforms p452) and the outermost of the two belongs to the heading
    next to it. `heads`: per column, {header row: phrase}. Nothing is moved unless exactly one move solves it."""
    def said(c: int, row: int | None = None, phrase: tuple | None = None) -> tuple:
        return tuple((r, phrase[3] if r == row else p[3]) for r, p in sorted(heads[c].items()))

    moved = False
    for i, a in enumerate(used):
        for k in range(i + 1, len(used)):
            b = used[k]
            if len(heads[a]) < 2 or said(a) != said(b):
                continue
            shared = [r for r in heads[a] if heads[a][r] == heads[b][r]]
            apart = [r for r in heads[a] if heads[a][r] != heads[b][r]]
            if not shared or not apart or min(shared) > min(apart):
                continue
            row, taken, options = min(shared), {said(c) for c in used}, []
            for c, beside in ((b, used[k + 1:k + 2]), (a, used[max(i - 1, 0):i])):
                other = heads[beside[0]].get(row) if beside else None
                if other and other != heads[c][row] and said(c, row, other) not in taken:
                    options.append((c, other))
            if len(options) == 1:
                heads[options[0][0]][row] = options[0][1]
                moved = True
    return moved


def build_table(row_bands: list[tuple[float, float]], col_edges: list[float], words: list[tuple], *,
                page_index: int, table_no: int, bbox: Box, bold: list[Box] | None = None,
                caption: str = "", cells: Iterable[Box] = ()) -> Table:
    """Assemble a Table from a grid (row y-bands, column x-edges) and the words inside it (display space). `cells`:
    the grid's own cells, merged ones included; they say what a label or a heading spans."""
    cells = list(cells)
    grid = _cell_words(row_bands, col_edges, words)
    split = _missing_edges(grid, col_edges)
    if split:
        col_edges = sorted(col_edges + split)
        grid = _cell_words(row_bands, col_edges, words)
    first, last = _label_columns(grid)
    if last:
        label_from = col_edges[first]
        col_edges = col_edges[:1] + col_edges[last + 1:]
        grid = _cell_words(row_bands, col_edges, words)
        for row in grid:                                # "I.", "(a)" in their own column are not part of the label
            left = [w for w in row[0] if (w[0] + w[2]) / 2 < label_from]
            if all(_NUMBERING.match(_text(line)) for line in _lines_of(left)) or _SERIAL.match(_text(left)):
                row[0] = [w for w in row[0] if w not in left] or row[0]
    _wide_labels(grid, row_bands, col_edges, cells)
    n_cols = len(col_edges) - 1

    def is_bold(w: tuple) -> bool:
        x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        return bold is None or any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in bold)

    noted_unit = _unit_lines(grid)
    head = grid[:_MAX_HEADER_ROWS]
    header_rows, titles = _header_extent([[_text(ws) for ws in row] for row in head],
                                         [all(is_bold(w) for ws in row for w in ws) for row in head],
                                         [_text([w for ws in (row if not row[0] else row[1:]) for w in ws]) for row in head])
    unit = find_unit(caption) or noted_unit
    columns: list[list[str]] = [[] for _ in range(n_cols)]
    heads: list[dict[int, tuple]] = [{} for _ in range(n_cols)]
    gaps: set[int] = set()
    printed = [c for c in range(1, n_cols) if any(is_value(_text(row[c])) for row in grid[header_rows:])]
    noted = {c for c in range(1, n_cols) if any(_NOTES_HEAD.match(_text(row[c])) for row in grid[:header_rows])}
    lined = _in_order({r: [w for c in range(1, n_cols) if c not in noted for w in grid[r][c]]
                       for r in range(header_rows) if r not in titles}, split, [c for c in printed if c not in noted])
    for r in range(header_rows):
        labelled: set[int] = set()
        per_col: list[list[tuple]] = [[] for _ in range(n_cols)]
        whole = _text([w for ws in grid[r] for w in ws])
        if find_unit(whole) and not without_unit(whole):
            unit = unit or find_unit(whole)             # "(All amounts are in ₹ million, except ...)" across the grid
            continue
        ordered, taken = lined.get(r, ({}, []))
        phrases = [*ordered, *_header_phrases([w for ws in grid[r] for w in ws if w not in taken], breaks=split)]
        for p in phrases:
            unit = unit or find_unit(p[3])
            rest = without_unit(p[3])
            if not rest:
                continue
            mine = [ordered[p]] if p in ordered else None
            p = (*p[:3], rest)
            for c in [0] if r in titles else mine or _heads(p, phrases, col_edges, cells):
                per_col[c].append(p)
                labelled.add(c)
        for c in range(n_cols):
            if per_col[c]:
                parts = sorted(per_col[c], key=lambda p: (round(p[0]), p[1]))
                heads[c][r] = (*parts[0][:3], " ".join(p[3] for p in parts))
        body_labelled = labelled - {0}
        if body_labelled:
            gaps |= set(range(1, n_cols)) - body_labelled
    _regroup(heads, printed)
    columns = [[_made_whole(p[3]) for _, p in sorted(by_row.items())] for by_row in heads]
    if unit is None:
        unit = find_unit(" ".join(_text(ws) for row in grid[:header_rows] for ws in row))

    notes = n_cols > 0 and any("note" in h.lower() for h in columns[0])
    _join_wrapped_figures(grid, header_rows)
    _realign(grid, header_rows)
    grid = _split_items(_split_stacked(grid, header_rows), header_rows)
    rows: list[Row] = []
    for r in range(header_rows, len(grid)):
        row = grid[r]
        texts = [_text(row[0]), *(_SPLIT_FIGURE.sub("", _text(ws)) for ws in row[1:])]
        if not any(texts):
            continue
        label, note = texts[0], None
        if notes and (m := _NOTE.match(label)):
            label, note = m.group(1), m.group(2)
        label_words = [w for w in row[0] if not (note and w[4] in note.split())]
        rows.append(Row(
            page_index=page_index, label=label, note=note,
            indent=round(min((w[0] for w in row[0]), default=col_edges[0]), 1),
            cells=texts[1:], bold=bool(label_words) and bold is not None and all(is_bold(w) for w in label_words),
            boxes=[_union([w[:4] for w in ws]) for ws in row[1:]],
            label_bbox=_union([w[:4] for w in row[0]])))

    rows = merge_wrapped(rows)
    used = {c for row in rows for c, t in enumerate(row.cells, start=1) if t}
    valued = {c for row in rows for c, t in enumerate(row.cells, start=1) if is_value(t)}
    for c in range(1, n_cols):                          # a heading beside its column: a rule drawn between the two,
        if columns[c] and c not in valued:              # which may keep a part of it ("AS AT" of "AS AT 30th June 2026")
            beside = [k for k in (c - 1, c + 1) if 0 < k < n_cols and set(columns[k]) < set(columns[c])
                      and _holds_amounts(rows, k)]
            if len(beside) == 1:
                columns[beside[0]], columns[c] = columns[c], []
                gaps.discard(beside[0])
            elif not beside and not re.search(r"\b(?:19|20)\d\d\b", " ".join(columns[c])):
                years = [k for k in (c - 1, c + 1) if 0 < k < n_cols and len(columns[k]) == 1 and _YEAR.match(columns[k][0])
                         and _holds_amounts(rows, k)]      # "As at March 31," | "2022"
                if len(years) == 1:
                    columns[years[0]], columns[c] = [*columns[c], *columns[years[0]]], []
    gaps &= used                                        # empty spacer columns are not unlabelled data columns
    assign_groups(rows)
    return Table(page_index=page_index, table_no=table_no, pages=[page_index],
                 bbox=tuple(round(v, 2) for v in bbox),
                 columns=[tuple(c) for c in columns], header_rows=header_rows, header_gaps=sorted(gaps), unit=unit,
                 col_edges=[round(x, 1) for x in col_edges], rows=rows,
                 text_above="\n".join(_text([w for ws in grid[r] for w in ws]) for r in titles))


def _holds_amounts(rows: list[Row], c: int) -> bool:
    """Whether a column prints amounts rather than note numbers ("3.1", "12, 13"): thousands or two decimals."""
    held = [row.cells[c - 1] for row in rows if row.cells[c - 1] and any(ch.isdigit() for ch in row.cells[c - 1])]
    amounts = sum(bool(re.search(r"\d,\d{3}\b|\d\d\.\d\d\b", t)) for t in held)
    return amounts >= 2 and amounts >= len(held) / 4 or len(held) > 1 and all(re.fullmatch(r"\(?\d+\.\d\d\)?", t) for t in held)


def text_lines(words: list[tuple]) -> list[tuple[float, float, str]]:
    """Printed lines top to bottom: (y0, y1, text)."""
    lines: list[tuple[float, list[tuple]]] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if lines and abs(lines[-1][0] - yc) < (w[3] - w[1]) / 2:
            lines[-1][1].append(w)
        else:
            lines.append((yc, [w]))
    return [(min(w[1] for w in ws), max(w[3] for w in ws), " ".join(w[4] for w in sorted(ws, key=lambda w: w[0])))
            for _, ws in lines]


def page_tables(page: pymupdf.Page, page_index: int, grids: list[Grid] | None = None) -> list[Table]:
    """The page's tables, from its ruled grids if the caller has found them already."""
    found = [tb for tb in (find_grids(page) if grids is None else grids) if tb.row_count >= 2 and tb.col_count >= 2]
    if not found:
        return []
    words = page_words(page)
    bold = _bold_boxes(page)
    out = []
    lines, top, prev_end = text_lines(words), page.rect.height * _TOP_MARGIN, 0.0
    for n, tb in enumerate(found):
        x0, y0, x1, y1 = tb.bbox
        caption = " ".join(w[4] for w in words if y0 - _CAPTION_ABOVE <= w[3] <= y0 + 1 and w[2] > x0 and w[0] < x1)
        bands = [(r.bbox[1], r.bbox[3]) for r in tb.rows]
        cells = [tuple(c) for c in tb.cells if c]
        inside = [w for w in words if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
        t = build_table(bands, _body_edges(cells, bands, inside), inside, page_index=page_index, table_no=n,
                        bbox=tuple(tb.bbox), bold=bold, caption=caption, cells=cells)
        above = [text for a, b, text in lines
                 if b <= y0 + 1 and a >= prev_end - 1 and (a >= top or _TOP_TITLE.search(text))]
        t.text_above = "\n".join([*above, *([t.text_above] if t.text_above else [])])
        t.unit = t.unit or next((u for text in reversed(above) if (u := find_unit(text))), None)
        out.append(t)
        prev_end = y1
    for t in out[:-1]:
        t.last_on_page = False
    return out


# --- across pages --------------------------------------------------------------------------------------------
def _new_title(prev: Table, t: Table) -> bool:
    """Whether text above the table starts something new: not the previous table's own lines, a unit note or a
    "(continued)"."""
    if "continued" in t.text_above.lower() or "contd" in t.text_above.lower():
        return False
    seen = {_norm(x) for x in (*prev.text_above.split("\n"), *(h for column in prev.columns for h in column))}
    return any(x.strip() and _norm(x) not in seen and not (find_unit(x) and len(x) < 120)
               for x in t.text_above.split("\n"))


def _used(t: Table) -> list[int]:
    """Body columns that print something (spacers are left out)."""
    return sorted({c for row in t.rows for c, text in enumerate(row.cells, start=1) if text})


def _aligned(prev: Table, t: Table) -> dict[int, int] | None:
    """Each body column of t that prints something -> the column of prev it lines up with, in order; else None."""
    out: dict[int, int] = {}
    wanted = _used(prev)
    for c in _used(t):
        a0, a1 = t.col_edges[c], t.col_edges[c + 1]
        hits = [k for k in wanted if min(a1, prev.col_edges[k + 1]) - max(a0, prev.col_edges[k])
                >= 0.6 * min(a1 - a0, prev.col_edges[k + 1] - prev.col_edges[k])]
        if len(hits) != 1 or hits[0] <= max(out.values(), default=0):
            return None
        out[c] = hits[0]
    return out or None


# The auditors' and directors' signatures stand below a statement's last line.
SIGNED = re.compile(r"^(?:chartered\s+accountants?\b|for\s+and\s+on\s+behalf\s+of\b|firm(?:'?s|’s)?\s+reg"
                    r"|(?:as\s+per|in\s+terms\s+of)\s+our\s+.*\breport\b|mem(?:bership)?\.?\s+no\b)", re.I)


def _continues(prev: Table, t: Table) -> dict[int, int] | None:
    """How t's columns map onto prev's when t carries prev on (the next page's first table, or a table with no
    header of its own directly below prev), else None."""
    if any(SIGNED.match(row.label) for row in prev.rows):
        return None                                     # signed off: the statement has ended
    below = t.page_index == prev.pages[-1] and not t.header_rows and bool(prev.header_rows)
    if not below and (t.page_index != prev.pages[-1] + 1 or t.table_no != 0 or not prev.last_on_page):
        return None
    if _new_title(prev, t):
        return None                                     # a new title starts a new statement
    columns = _aligned(prev, t)
    if columns is None:
        return None
    headed = t.header_rows and any(t.columns[1:])       # a units line alone is no header
    pairs = [(_norm(" ".join(t.columns[c])), _norm(" ".join(prev.columns[k]))) for c, k in columns.items()]
    if headed and any(a != b for a, b in pairs) and not all(a and f"{b} ".startswith(f"{a} ") for a, b in pairs):
        return None                                     # the same words, however they break into lines, or the first of
    return columns                                      # them in every column ("Fiscal 2026" for "Fiscal 2026 Standalone")


def _onto(row: Row, columns: dict[int, int], n_cols: int) -> Row:
    """A row of a continuation, its cells moved to the columns of the table it continues."""
    texts, boxes = [""] * (n_cols - 1), [None] * (n_cols - 1)
    for c, k in columns.items():
        texts[k - 1], boxes[k - 1] = row.cells[c - 1], row.boxes[c - 1]
    row.cells, row.boxes = texts, boxes
    return row


_CONNECTOR = re.compile(r"(?:\b(?:of|the|and|or|to|for|in|on|by|with|from|at|than|under)|[-–,&/(])\s*$", re.I)
_TOTAL = re.compile(r"^total\b", re.I)
_FORMULA = re.compile(r"^\([A-Z0-9+\-=\s]{1,12}\)$")              # "(A+B+C)" printed under its label


def _starts_lower(text: str) -> bool:
    """A label going on from the line above. "(a) Inventories" is a new item, not a continuation."""
    first = next((ch for ch in text if ch.isalpha()), "")
    return first.islower() and not ITEM.match(text)


def _unit_only(row: Row) -> bool:
    """A label line whose figures are printed with its next line: beside it stands only the unit ("Return on | %")."""
    beside = [c for c in row.cells if c]
    return bool(beside) and all(c.strip() in ("%", "₹") or find_unit(c) or re.fullmatch(r"(?i)in\s*%|times|in times|x", c)
                                for c in beside)


_GOES_ON = re.compile(r"(?:and|or|of|than|to|for|from|in|on|by|with)\b(?! (?:the )?(?:year|period)s?\b)")


def _figures_one_line_low(rows: list[Row]) -> None:
    """Figures set at the foot of their cells (Zinka): "Total outstanding dues of micro and small enterprises" has none,
    the first line of "... creditors other than micro | and small enterprises" has them, and its second line has figures
    too. One label cannot carry two lines of figures: the first belong to the line above, which has none."""
    for a, b, c in zip(rows, rows[1:], rows[2:], strict=False):
        held = [{k for k, x in enumerate(r.cells) if is_value(x)} for r in (a, b, c)]
        if a.page_index == c.page_index and a.label and any(a.cells) and not held[0] and held[1] and held[1] == held[2] \
                and not _starts_lower(b.label) and _GOES_ON.match(c.label):
            for k in held[1]:
                a.cells[k], a.boxes[k] = b.cells[k], b.boxes[k]
                b.cells[k], b.boxes[k] = "", None


def _note_only(row: Row) -> bool:
    """A label line beside which stands only the number of its note ("36(a)")."""
    beside = [c for c in row.cells if c]
    return beside == row.cells[:1] and bool(re.fullmatch(r"\d{1,2}(?:\.\d{1,2})?\s?\([a-z]\)", beside[0])) if beside else False


def merge_wrapped(rows: list[Row]) -> list[Row]:
    """Join a label printed over several lines (one grid row per line) into one row.

    A label-only line continues into the next line on the same page when it stops on a connecting word ("of the",
    "and", a dash), the next line starts in lower case, or the next line is only a formula such as "(A+B+C)"; a
    lower-case label-only line after a row with values finishes that row's label. A line with nothing but its unit
    beside it continues the same way, and keeps the unit."""
    _figures_one_line_low(rows)
    out: list[Row] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        while (i + 1 < len(rows) and rows[i + 1].page_index == row.page_index and rows[i + 1].label
               and (row.label_only and (_starts_lower(rows[i + 1].label) or _CONNECTOR.search(row.label)
                                        or _FORMULA.match(rows[i + 1].label))
                    or (_unit_only(row) or _note_only(row)) and _starts_lower(rows[i + 1].label)
                    and not any(a and b for a, b in zip(row.cells, rows[i + 1].cells, strict=False)))):
            nxt = rows[i + 1]
            keep = row.cells if any(row.cells) and len(row.cells) == len(nxt.cells) else [""] * len(nxt.cells)
            row = Row(page_index=row.page_index, label=f"{row.label} {nxt.label}", indent=row.indent,
                      cells=[a or b for a, b in zip(keep, nxt.cells, strict=True)],
                      boxes=[row.boxes[k] if a else b for k, (a, b) in enumerate(zip(keep, nxt.boxes, strict=True))],
                      note=nxt.note or row.note, bold=row.bold and nxt.bold,
                      label_bbox=_union([b for b in (row.label_bbox, nxt.label_bbox) if b]))
            i += 1
        prev = out[-1] if out else None
        if (row.label_only and _starts_lower(row.label) and prev is not None and not prev.label_only
                and prev.page_index == row.page_index):
            prev.label = f"{prev.label} {row.label}"
            prev.label_bbox = _union([b for b in (prev.label_bbox, row.label_bbox) if b])
        else:
            out.append(row)
        i += 1
    for above, row in zip(out, out[1:], strict=False):     # "... diluted EPS (Rs." and "In Mn) Weighted average ..."
        tail = _BRACKET_TAIL.match(row.label)
        if tail and above.page_index == row.page_index and above.label.rfind("(") > above.label.rfind(")") \
                and not ITEM.match(row.label):
            above.label, row.label = f"{above.label} {tail.group(1)}", row.label[tail.end():]
    return out


_BRACKET_TAIL = re.compile(r"([^()]{1,20}\))\s+(?=[A-Z])")
_STOP = {"cash", "flow", "flows", "from", "for", "of", "the", "and", "in", "used", "generated", "to", "on", "by"}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z-]*", text.lower()))


def _closes(header: str, label: str) -> bool:
    """'Total <header>', or a 'Net ...' row naming the header's key words ('Net cash from operating activities'
    closes 'Cash flow from operating activities')."""
    h, r = _norm(header).rstrip(" :"), _norm(label)
    if r == f"total {h}":
        return True
    key = _words(h) - _STOP
    return bool(re.match(r"net\b", r)) and bool(key) and key <= _words(r)


def _rank(row: Row) -> int:
    return 2 * row.bold + row.label.isupper()


def assign_groups(rows: list[Row]) -> None:
    """Row groups from label-only rows (headers), as spans of rows.

    A header with a closing row ("Total <header>", or "Net cash from ..." for "Cash flow from ...") spans to it;
    the closing row itself sits outside. Otherwise, when the rows under it are indented, it spans while they stay
    indented; when they sit at its own indent, it spans to the next header of the same or greater weight (bold,
    capitals) at its level or, for a bold header, to the next bold subtotal; when they step out, it has no rows.
    A span never leaves the span of a header containing it. Each row's groups are the headers whose spans contain
    it, outermost first."""
    n = len(rows)
    total = [bool(_TOTAL.match(r.label)) for r in rows]
    headers = [i for i, r in enumerate(rows) if r.label_only]
    spans: dict[int, int] = {}
    closer: dict[int, int] = {}
    for g in headers:
        for j in range(g + 1, n):
            if rows[j].label_only and _norm(rows[j].label) == _norm(rows[g].label):
                break                                   # a header of the same name starts again
            if not rows[j].label_only and _closes(rows[g].label, rows[j].label):
                spans[g], closer[j] = j, g
                break
    for g in headers:
        if g in spans:
            continue
        limit = min((end for start, end in spans.items() if start < g <= end), default=n - 1)
        head, end = rows[g], g
        if g + 1 <= limit:
            first = rows[g + 1].indent
            j = g + 1
            if first > head.indent + 1:
                while j <= limit and rows[j].indent >= first - 1 and not total[j]:
                    j += 1
            elif abs(first - head.indent) <= 1:
                while j <= limit:
                    r = rows[j]
                    if j > g + 1 and r.indent <= head.indent + 1 and (
                            (r.label_only and _rank(r) >= _rank(head))
                            or (not r.label_only and r.bold and head.bold)):
                        break
                    j += 1
            end = j - 1
        spans[g] = end
    for i, row in enumerate(rows):
        row.groups = [rows[g].label for g in sorted(spans) if g < i <= spans[g] and closer.get(i) != g]


def join_continued(tables: list[Table]) -> list[Table]:
    out: list[Table] = []
    for t in sorted(tables, key=lambda t: (t.page_index, t.table_no)):
        prev = out[-1] if out else None
        columns = _continues(prev, t) if prev is not None else None
        if columns:
            prev.rows.extend(_onto(row, columns, len(prev.columns)) for row in t.rows)
            if t.page_index != prev.pages[-1]:
                prev.pages.append(t.page_index)
            prev.header_gaps = sorted(set(prev.header_gaps) | {columns[c] for c in t.header_gaps if c in columns})
            prev.unit = prev.unit or t.unit
            prev.last_on_page = t.last_on_page
        else:
            out.append(t)
    for t in out:
        assign_groups(t.rows)
    return out


def extract_tables(data: bytes, page_indexes: Iterable[int]) -> list[Table]:
    """Tables on the given pages (read one page at a time), continuations joined."""
    tables: list[Table] = []
    with pymupdf.open(stream=data, filetype="pdf") as doc, RuledGrids(data) as grids:
        for i in sorted(set(page_indexes)):
            if 0 <= i < doc.page_count:
                tables.extend(page_tables(doc.load_page(i), i, grids.on_page(i)))
    return join_continued(tables)


def tables_key(checksum: str, first: int, last: int) -> str:
    return check_key(f"tables/{checksum[:2]}/{checksum}/{CODE_VERSION}/{first:04d}-{last:04d}.json")


def parse_tables(session: Session, storage: Storage, document: Document, first: int, last: int) -> list[Table]:
    """Tables on pages first..last (inclusive) of a PDF document; cached, audited the first time."""
    if document.mime_type != "application/pdf":
        return []
    key = tables_key(document.checksum, first, last)
    if storage.exists(key):
        return [Table.from_dict(d) for d in json.loads(storage.get(key))["tables"]]
    tables = extract_tables(storage.get(document.storage_path), range(first, last + 1))
    body = {"document_checksum": document.checksum, "pages": [first, last], "tables": [t.to_dict() for t in tables]}
    storage.put(key, json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    append_event(session, actor=ACTOR, action="document.tables_parsed", record_type="document",
                 record_id=document.id, source_document_id=document.id,
                 after_value={"pages": [first, last], "tables": len(tables),
                              "cells": sum(1 for t in tables for _ in t.cells()),
                              "header_gaps": sum(bool(t.header_gaps) for t in tables)})
    return tables
