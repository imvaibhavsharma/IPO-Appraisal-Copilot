"""
Method B: a vision model reads the page image independently of the text layer, and code maps what it read to the
same fields, periods and bases as the table parser (design §4.4).

- What is read: the offer document's pages on which method A (table_reader) read financial cells, rendered at a
  fixed resolution (RENDER_DPI) so the request, and its cache key, is the same on every run. The model sees only
  the image, never the text layer or the parser's values; it transcribes every table (title, unit note, column
  headers, row labels and cells as printed strings) and is told never to compute, convert or infer.
- What code does with it: each transcribed table becomes a tables.Table and goes through table_reader.read_table,
  the same row labels (catalogue/row_labels.yaml), column periods, basis statements, unit note and number parsing
  as method A. Values are parsed from the printed strings into Decimal; the model's text is never a number.
  Because the two methods read different representations (image and text layer), a shared misread is unlikely; the
  resolver gives two agreeing methods the High band (two_methods) and raises a Conflicting value when they differ.
- Citation: the page, and the box of the same printed string on that page's text layer, found on the row label's
  line (the n-th figure of the line for the n-th filled cell: a blank Notes cell prints nothing). Where it cannot
  be placed without doubt the candidate has
  no box and says so; the resolved record cites the parser's candidate first (resolver method order).
- Errors: a refused or failed call (no fixture in mock mode, a Confidential document on Groq, invalid JSON after the
  adapter's retry) reads nothing on that page and is reported; it never stops the case. Vision issues (a row the
  model read that maps to no period or basis) are audited, not raised: method A's own issues already are.
- Public documents only on Groq/OpenAI (llm/router.py); the request carries the document's confidentiality.

Inputs:   the offer document's bytes, its text pages (word boxes), basis statements, the parser's pages
Outputs:  ReadResult of TableCandidates; stored as Field Candidates (method Vision, code version vision_reader.1,
          audit action document.vision_read); per page notes
Tests:    tests/test_vision_reader.py: transcription to candidates, boxes on the text layer, refusal and bad JSON
Design:   docs/design.md §4.4, §9.3
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import pymupdf

from app.llm.adapter import LLMError, LLMRequest, call_llm
from app.pipeline.s2_parse.tables import Row, Table, find_unit
from app.pipeline.s4_extract import table_reader
from app.pipeline.s4_extract.period_basis import BasisStatement

CODE_VERSION = "vision_reader.1"
PROMPT = ("vision_read_table", "v1")
RENDER_DPI = 150
SCHEMA = {"type": "object", "required": ["tables"], "properties": {
    "tables": {"type": "array", "maxItems": 6, "items": {
        "type": "object", "required": ["columns", "rows"], "properties": {
            "title": {"type": "string"}, "unit_note": {"type": "string"},
            "columns": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            "rows": {"type": "array", "items": {
                "type": "object", "required": ["label", "cells"], "properties": {
                    "label": {"type": "string"},
                    "cells": {"type": "array", "items": {"type": "string"}}}}}}}}}}
_NUMBERISH = re.compile(r"^\(?-?[\d,]*\.?\d+\)?$|^-$|^–$")


@dataclass
class PageRead:
    page_index: int
    result: table_reader.ReadResult = field(default_factory=table_reader.ReadResult)
    note: str | None = None
    log: dict[str, Any] = field(default_factory=dict)
    request: LLMRequest | None = None           # kept so a real answer can be recorded as the mock's fixture
    raw: Any = None                             # the adapter's LLMResult


def render(data: bytes, page_index: int, dpi: int = RENDER_DPI) -> bytes:
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return pdf[page_index].get_pixmap(dpi=dpi).tobytes("png")


def request(image: bytes, page_index: int, confidentiality: str) -> LLMRequest:
    return LLMRequest(PROMPT[0], PROMPT[1], [f"PDF page index {page_index} of the offer document."], [image], SCHEMA,
                      confidentiality, task="Transcribe every table of figures on this page image.")


# --- placing a figure on the text layer ---------------------------------------------------------------------
def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"\s+", table_reader.normalise_label(text)) if t]


def _label_lines(words: Sequence[tuple], label: str) -> list[tuple[float, float]]:
    """(top, bottom) of every place the label's first words start on the page (case and spacing ignored)."""
    want = _tokens(label)[:4]
    if not want:
        return []
    low = [str(w[4]).lower().strip(":") for w in words]
    spans = []
    for i in range(len(words) - len(want) + 1):
        if all(low[i + k] == want[k] for k in range(len(want))):
            spans.append((min(w[1] for w in words[i:i + len(want)]), max(w[3] for w in words[i:i + len(want)])))
    return spans


def locate(words: Sequence[tuple], label: str, raw: str, column: int) -> tuple[float, float, float, float] | None:
    """The box of `raw` on the label's line: the column-th figure of that line (1-based), if it reads `raw`."""
    found = []
    for top, bottom in _label_lines(words, label):
        height = max(bottom - top, 1.0)
        line = sorted((w for w in words if top - height * 0.6 <= (w[1] + w[3]) / 2 <= bottom + height * 0.6
                       and _NUMBERISH.match(str(w[4]))), key=lambda w: w[0])
        if 0 < column <= len(line) and str(line[column - 1][4]) == raw.strip():
            found.append(tuple(float(v) for v in line[column - 1][:4]))
    return found[0] if len(set(found)) == 1 else None


# --- transcription to tables --------------------------------------------------------------------------------
def to_tables(data: dict[str, Any], page_index: int) -> list[Table]:
    out = []
    for n, t in enumerate(data.get("tables") or []):
        columns = [tuple(str(h) for h in col) for col in t.get("columns") or []]
        rows = []
        for r in t.get("rows") or []:
            cells = [str(c).strip() for c in (r.get("cells") or [])]
            if len(cells) != len(columns):                      # a ragged row is never re-aligned by guess
                continue
            rows.append(Row(page_index, " ".join(str(r.get("label", "")).split()), 0.0, cells, [None] * len(cells)))
        unit = find_unit(f"{t.get('unit_note', '')} {t.get('title', '')}")
        out.append(Table(page_index, n, [page_index], (0, 0, 0, 0), [("",), *columns], 1, [], unit, [], rows,
                         text_above=str(t.get("title", ""))))
    return out


def read_page(data: dict[str, Any], page_index: int, words: Sequence[tuple], statements: Iterable[BasisStatement],
              only: Iterable[str] | None = None) -> table_reader.ReadResult:
    """The model's transcription of one page through method A's mapping; boxes placed on the text layer."""
    statements = list(statements)
    out = table_reader.ReadResult()
    for table in to_tables(data, page_index):
        read = table_reader.read_table(table, statements, only=only)
        rows = {row.label: row for row in table.rows}
        for c in read.candidates:
            label, header = c.header_path[0], tuple(c.header_path[1:])    # vision rows have no groups
            row = rows.get(label)
            col = table.columns.index(header) if header in table.columns else 0     # columns[0]: the labels
            # the text layer prints only the filled cells: the figure's place among them on the label's line
            nth = sum(1 for cell in row.cells[:col] if cell) if row and col else 0
            box = locate(words, label, c.raw_text, nth) if nth else None
            notes = c.notes if box else (*c.notes, "citation box not placed on the text layer")
            out.candidates.append(table_reader.TableCandidate(
                c.field_name, c.value, c.raw_text, c.unit_as_printed, c.base_unit, c.period, c.basis, c.page_index,
                box, c.header_path, c.basis_source, c.basis_pages, notes))
        out.issues += read.issues
    return out


def read_document(data: bytes, page_indexes: Iterable[int], words_by_page: dict[int, Sequence[tuple]],
                  statements: Iterable[BasisStatement], *, confidentiality: str, only_by_page: dict[int, Any],
                  provider: Any = None, cache: Any = None) -> list[PageRead]:
    statements = list(statements)
    out = []
    for i in sorted(set(page_indexes)):
        page = PageRead(i, request=request(render(data, i), i, confidentiality))
        try:
            result = call_llm(page.request, provider=provider, cache=cache)
        except LLMError as e:
            page.note = f"{type(e).__name__}: {e}"
            out.append(page)
            continue
        page.log, page.raw = result.log(), result
        page.result = read_page(result.data, i, words_by_page.get(i, []), statements, only=only_by_page.get(i))
        out.append(page)
    return out
