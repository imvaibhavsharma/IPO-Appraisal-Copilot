"""
Table extraction for ruled tables; header paths per cell; joins tables continued on the next page.

Detection uses PyMuPDF's table finder (strategy "lines", a port of pdfplumber's algorithm) on the page that is
already open, so the RHP is not parsed twice; scanned tables come from OCR (Textract) later. The grid gives rows
and columns; the text of every cell is rebuilt from the page's words (by word centre) so it carries a box.

- Header rows are the leading rows with no values whose text is bold (a units row may be plain). Each header
  phrase heads every column it overlaps, so "As at March 31," printed across three year columns heads all
  three; a phrase lying almost wholly inside one column heads only that one. A header row that labels only some
  body columns (e.g. "Consolidated" over one year, "Standalone" over another, with the span shown only by an
  underline) is reported in header_gaps and never filled in from the layout: s4_extract/period_basis fills it
  from what the document says about each period, or leaves the column uncertain. Spacer columns are not counted.
- Each body row has its label (first column, joined when printed over several lines), any note reference (when
  the first column's header says Notes), and its row groups: label-only rows such as "ASSETS" > "Non-current
  assets", each spanning to its "Total ..." (or "Net cash ...") row or, without one, as far as its indented rows
  go or to the next bold subtotal. Values printed a line below their label are moved up to it.
- A column rule the finder missed (most value cells of one column holding two numbers with a clear gap between
  them) is added at that gap, and header phrases are not joined across it.
- The unit ("₹ million") is read from the header or the caption just above the table.
- A table that starts a page continues the previous page's last table when the column count matches and either
  the repeated header matches or, with no header, the column edges line up, unless the new page prints a different
  title above the table ("Summary of restated consolidated statement of cash flows" after "... profit and loss"
  starts a new table even with the same columns; the same title repeated, no title, or "(continued)" does not).
  Joined rows keep their own page.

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
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field

import pymupdf
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage, check_key
from app.models.document import Document
from app.pipeline.s2_parse.text_layer import page_words

ACTOR = "system:s2_parse"
_NUM = re.compile(r"^\(?\s*[-–—]?\s*(?:₹|rs\.?)?\s*\d+(?:,\d{2,3})*(?:\.\d+)?\s*\)?\s*%?\s*[*#^†]*$", re.I)
_NIL = {"-", "–", "—", "[●]", "nil", "na", "n.a.", "n.a", "not applicable"}
_YEAR = re.compile(r"^(?:19|20)\d\d$")
_UNIT = re.compile(r"(?:in\s+(?:₹|rs\.?|inr)\s*|(?:₹|rs\.?|inr)\s+in\s+|in\s+|\(\s*(?:₹|rs\.?|inr)\s*)"
                   r"(million|lakh|crore)s?"
                   r"(?:\s+of\s+(?:indian\s+)?rupees)?", re.I)
_NOTE = re.compile(r"^(.*\S)\s+(\d{1,2}(?:\.\d{1,2})?(?:\s*\(?[a-z]\)?)?)$")
_PHRASE_GAP = 3.5          # pt between words of one header phrase
_OVERLAP = 2.0             # pt a header phrase must overlap a column to head it
_INSIDE = 0.75             # share of a header phrase inside one column that makes it head only that column
_MAX_HEADER_ROWS = 6
_CAPTION_ABOVE = 40.0      # pt above the table searched for a units caption
_TOP_MARGIN = 0.06         # running header band, fraction of page height
CODE_VERSION = "v3"         # in the cache key: a change to what is parsed invalidates cached tables
_EDGE_TOL = 3.0            # pt column edges may differ between a table and its continuation

Box = tuple[float, float, float, float]


def is_value(text: str) -> bool:
    """A printed amount, ratio or nil marker; a bare year is a header, not a value."""
    t = text.strip()
    if not t or _YEAR.match(t):
        return False
    return t.lower() in _NIL or bool(_NUM.match(t))


def find_unit(text: str) -> str | None:
    m = _UNIT.search(text)
    return f"₹ {m.group(1).lower()}" if m else None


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
    text_above: str = ""                 # first table on a page: text printed above it (below the top margin)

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
def _bold_boxes(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Boxes of bold text spans, in display coordinates."""
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["text"].strip() and (span["flags"] & 16 or "bold" in span["font"].lower()):
                    r = pymupdf.Rect(span["bbox"])
                    if page.rotation:
                        r = r * page.rotation_matrix
                        r.normalize()
                    out.append(r)
    return out


def _column_edges(tb) -> list[float]:
    xs = sorted({round(c[0], 1) for c in tb.cells if c} | {round(max(c[2] for c in tb.cells if c), 1)})
    edges: list[float] = []
    for x in xs:
        if not edges or x - edges[-1] > 2:
            edges.append(x)
    return edges


def _union(boxes: list[Box]) -> Box | None:
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _phrases(words: list[tuple], breaks: list[float] = ()) -> list[tuple[float, float, float, str]]:
    """Words grouped into phrases on one text line: (y_centre, x0, x1, text). A phrase never crosses a break, and
    a word that starts left of the phrase's end (the next line of a stacked header) starts a new one."""
    out: list[list] = []
    for w in sorted(words, key=lambda w: (round((w[1] + w[3]) / 2), w[0])):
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


def _missing_edges(grid, col_edges) -> list[float]:
    """Column rules the finder missed: most value cells of a column hold two numbers, cleanly apart."""
    extra = []
    for c in range(1, len(col_edges) - 1):
        firsts, seconds, singles = [], [], 0
        for row in grid:
            tokens = _phrases(row[c])
            if not tokens or not all(is_value(t[3]) for t in tokens) or len({round(t[0]) for t in tokens}) > 1:
                continue
            if len(tokens) == 2:
                firsts.append(tokens[0][2])
                seconds.append(tokens[1][1])
            elif len(tokens) == 1:
                singles += 1
        if len(firsts) >= 3 and len(firsts) >= 2 * singles and max(firsts) < min(seconds):
            extra.append(round((max(firsts) + min(seconds)) / 2, 1))
    return extra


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


def build_table(row_bands: list[tuple[float, float]], col_edges: list[float], words: list[tuple], *,
                page_index: int, table_no: int, bbox: Box, bold: list[pymupdf.Rect] | None = None,
                caption: str = "") -> Table:
    """Assemble a Table from a grid (row y-bands, column x-edges) and the words inside it (display space)."""
    grid = _cell_words(row_bands, col_edges, words)
    split = _missing_edges(grid, col_edges)
    if split:
        col_edges = sorted(col_edges + split)
        grid = _cell_words(row_bands, col_edges, words)
    n_cols = len(col_edges) - 1

    def text(ws: list[tuple]) -> str:
        return " ".join(w[4] for w in sorted(ws, key=lambda w: (round((w[1] + w[3]) / 2), w[0])))

    def is_bold(w: tuple) -> bool:
        return bold is None or any(b.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)) for b in bold)

    unit = find_unit(caption)
    header_rows = 0
    for r, cells in enumerate(grid[:_MAX_HEADER_ROWS]):
        texts = [text(ws) for ws in cells]
        row_words = [w for ws in cells for w in ws]
        if not row_words:
            continue
        if find_unit(" ".join(texts)) and len(" ".join(texts)) < 80 and not any(is_value(t) for t in texts[1:]):
            header_rows = r + 1                         # units row, bold or not
            continue
        if any(is_value(t) for t in texts[1:]) or (texts[0] and not any(texts[1:])):
            break
        if not all(is_bold(w) for w in row_words):
            break
        header_rows = r + 1

    columns: list[list[str]] = [[] for _ in range(n_cols)]
    gaps: set[int] = set()
    for r in range(header_rows):
        labelled: set[int] = set()
        per_col: list[list[tuple]] = [[] for _ in range(n_cols)]
        for p in _phrases([w for ws in grid[r] for w in ws], breaks=split):
            if find_unit(p[3]):
                unit = unit or find_unit(p[3])
                continue
            overlaps = [min(p[2], col_edges[c + 1]) - max(p[1], col_edges[c]) for c in range(n_cols)]
            width = max(p[2] - p[1], 0.1)
            inside = [c for c in range(n_cols) if overlaps[c] >= _INSIDE * width]
            for c in inside or [c for c in range(n_cols) if overlaps[c] > _OVERLAP]:
                per_col[c].append(p)
                labelled.add(c)
        for c in range(n_cols):
            if per_col[c]:
                columns[c].append(" ".join(p[3] for p in sorted(per_col[c], key=lambda p: (round(p[0]), p[1]))))
        body_labelled = labelled - {0}
        if body_labelled:
            gaps |= set(range(1, n_cols)) - body_labelled
    if unit is None:
        unit = find_unit(" ".join(text(ws) for row in grid[:header_rows] for ws in row))

    notes = n_cols > 0 and any("note" in h.lower() for h in columns[0])
    _realign(grid, header_rows)
    rows: list[Row] = []
    for r in range(header_rows, len(grid)):
        cells = grid[r]
        texts = [text(ws) for ws in cells]
        if not any(texts):
            continue
        label, note = texts[0], None
        if notes and (m := _NOTE.match(label)):
            label, note = m.group(1), m.group(2)
        label_words = [w for w in cells[0] if not (note and w[4] in note.split())]
        rows.append(Row(
            page_index=page_index, label=label, note=note,
            indent=round(min((w[0] for w in cells[0]), default=col_edges[0]), 1),
            cells=texts[1:], bold=bool(label_words) and bold is not None and all(is_bold(w) for w in label_words),
            boxes=[_union([w[:4] for w in ws]) for ws in cells[1:]],
            label_bbox=_union([w[:4] for w in cells[0]])))

    rows = merge_wrapped(rows)
    used = {c for row in rows for c, t in enumerate(row.cells, start=1) if t}
    gaps &= used                                        # empty spacer columns are not unlabelled data columns
    assign_groups(rows)
    return Table(page_index=page_index, table_no=table_no, pages=[page_index],
                 bbox=tuple(round(v, 2) for v in bbox),
                 columns=[tuple(c) for c in columns], header_rows=header_rows, header_gaps=sorted(gaps), unit=unit,
                 col_edges=[round(x, 1) for x in col_edges], rows=rows)


def page_tables(page: pymupdf.Page, page_index: int) -> list[Table]:
    found = [tb for tb in page.find_tables(strategy="lines").tables if tb.row_count >= 2 and tb.col_count >= 2]
    if not found:
        return []
    words = page_words(page)
    bold = _bold_boxes(page)
    out = []
    for n, tb in enumerate(found):
        x0, y0, x1, y1 = tb.bbox
        caption = " ".join(w[4] for w in words if y0 - _CAPTION_ABOVE <= w[3] <= y0 + 1 and w[2] > x0 and w[0] < x1)
        bands = [(r.bbox[1], r.bbox[3]) for r in tb.rows]
        inside = [w for w in words if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
        out.append(build_table(bands, _column_edges(tb), inside, page_index=page_index, table_no=n,
                               bbox=tuple(tb.bbox), bold=bold, caption=caption))
    for t in out[:-1]:
        t.last_on_page = False
    top = page.rect.height * _TOP_MARGIN
    out[0].text_above = " ".join(w[4] for w in words if w[1] >= top and w[3] <= found[0].bbox[1] + 1)
    return out


# --- across pages --------------------------------------------------------------------------------------------
def _continues(prev: Table, t: Table) -> bool:
    if t.page_index != prev.pages[-1] + 1 or t.table_no != 0 or not prev.last_on_page:
        return False
    if len(t.columns) != len(prev.columns):
        return False
    if t.text_above and _norm(t.text_above) != _norm(prev.text_above) and "continued" not in t.text_above.lower():
        return False                                    # a new title on the new page starts a new statement
    if t.header_rows:
        return [tuple(_norm(h) for h in c) for c in t.columns[1:]] == [
            tuple(_norm(h) for h in c) for c in prev.columns[1:]]
    return all(abs(a - b) <= _EDGE_TOL for a, b in zip(t.col_edges, prev.col_edges, strict=True))


_CONNECTOR = re.compile(r"(?:\b(?:of|the|and|or|to|for|in|on|by|with|from|at|than|under)|[-–,&/(])\s*$", re.I)
_TOTAL = re.compile(r"^total\b", re.I)
_FORMULA = re.compile(r"^\([A-Z0-9+\-=\s]{1,12}\)$")              # "(A+B+C)" printed under its label


def _starts_lower(text: str) -> bool:
    first = next((ch for ch in text if ch.isalpha()), "")
    return first.islower()


def merge_wrapped(rows: list[Row]) -> list[Row]:
    """Join a label printed over several lines (one grid row per line) into one row.

    A label-only line continues into the next line on the same page when it stops on a connecting word ("of the",
    "and", a dash), the next line starts in lower case, or the next line is only a formula such as "(A+B+C)"; a
    lower-case label-only line after a row with values finishes that row's label."""
    out: list[Row] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        while (row.label_only and i + 1 < len(rows) and rows[i + 1].page_index == row.page_index and rows[i + 1].label
               and (_starts_lower(rows[i + 1].label) or _CONNECTOR.search(row.label)
                    or _FORMULA.match(rows[i + 1].label))):
            nxt = rows[i + 1]
            row = Row(page_index=row.page_index, label=f"{row.label} {nxt.label}", indent=row.indent,
                      cells=nxt.cells, boxes=nxt.boxes, note=nxt.note or row.note, bold=row.bold and nxt.bold,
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
    return out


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
        if prev is not None and _continues(prev, t):
            prev.rows.extend(t.rows)
            prev.pages.append(t.page_index)
            prev.header_gaps = sorted(set(prev.header_gaps) | set(t.header_gaps))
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
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for i in sorted(set(page_indexes)):
            if 0 <= i < doc.page_count:
                tables.extend(page_tables(doc.load_page(i), i))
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
