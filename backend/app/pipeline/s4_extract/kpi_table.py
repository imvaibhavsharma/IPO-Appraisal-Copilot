"""
Reads the offer document's printed key performance indicators that the bank's IC Note quotes as printed: ROE and
ROCE (decision 14 Dec 2026: "ROCE/ROE as printed in RHP"), as cited ratios per period and reporting basis.

- Tables: the KPI tables of the sections that print them under SEBI ICDR (Basis for offer price; Other financial
  information). A table qualifies only with a units column (header "Units" or "Unit"); a row is read only when its
  unit cell is "%", so a ratio is never taken from an amount row.
- Row label: the printed label, which the parser may split over the serial-number column and the label cells
  ("9 | ROCE | %(9)") or print out of order ("%(9) ROCE"); footnote markers "(n)", serial numbers and "%" are
  dropped and what remains must equal a listed label exactly ("roce", "roe", "return on equity", ...).
- Column: the period from the column header (table_reader.column_period) and the reporting basis from the
  document's own statements (period_basis.column_bases; Tonbo: FY2024 standalone, later periods consolidated).
- Value: a percentage, stored as the ratio: "14.54" under unit "%" is 0.1454; "(4.31%)*" is -0.0431, as printed
  (a stub is not annualised; the "*" note is kept). NA gives nothing; a cell that is not one number is an issue.
- Every candidate carries its page index and cell box. The same table printed on two pages gives two candidates,
  so agreement across pages validates the value (resolver basis TWO_PAGES). The LLM is not involved.

Inputs:   parsed Tables of the RHP's pages in those sections; the document's basis statements
Outputs:  table_reader.ReadResult (TableCandidate per value, ReadIssue per refused cell)
Tests:    tests/test_kpi_table.py: split and reordered labels, percent cells, units guard; Tonbo pages 148 and 416
Design:   docs/design.md §4.4, §14.1 (KPIs as printed, 14 Dec 2026)
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable

from app.core.errors import NormalisationError
from app.models.enums import PeriodType
from app.pipeline.s2_parse.tables import Table
from app.pipeline.s4_extract.period_basis import BasisStatement, column_bases
from app.pipeline.s4_extract.table_reader import ReadIssue, ReadResult, TableCandidate, column_period
from app.pipeline.s5_validate.normalise import NumberKind, parse_number

CODE_VERSION = "kpi_table.1"
SECTIONS = frozenset({"Basis for offer price", "Other financial information"})
LABELS = {
    "financial.roe_printed": ("roe", "return on equity", "return on net worth", "ronw"),
    "financial.roce_printed": ("roce", "return on capital employed"),
}
_UNITS_HEADER = re.compile(r"^units?$", re.I)


def _label_text(parts: Iterable[str]) -> str:
    text = " ".join(p for p in parts if p).lower()
    text = re.sub(r"\(\s*\d{1,2}\s*\)", " ", text)          # footnote markers "(9)"
    text = re.sub(r"%|\(x\)|\bin\b", " ", text)
    text = re.sub(r"^\s*\d{1,2}\b", " ", text)              # a serial number run into the label
    return " ".join(text.split())


def _field_for(label: str) -> str | None:
    hits = [k for k, opts in LABELS.items() if label in opts]
    return hits[0] if len(hits) == 1 else None


def read_kpi_table(table: Table, statements: Iterable[BasisStatement]) -> ReadResult:
    out = ReadResult()
    units_col = next((c for c, h in enumerate(table.columns) if len(h) == 1 and _UNITS_HEADER.match(h[0].strip())),
                     None)
    if units_col is None:
        return out
    periods = {c: column_period(h) for c, h in enumerate(table.columns) if c > units_col}
    periods = {c: p for c, p in periods.items() if p is not None}
    if not periods:
        return out
    bases = {cb.col: cb for cb in column_bases(table, list(statements))}
    for row in table.rows:
        cells = [row.label, *row.cells]                       # column 0 is the label column
        label = _label_text(cells[:units_col])
        key = _field_for(label)
        if key is None or units_col >= len(cells) or cells[units_col].strip() != "%":
            continue
        for c, period in sorted(periods.items()):
            raw = cells[c].strip() if c < len(cells) else ""
            if not raw:
                continue
            box = row.boxes[c - 1] if 0 < c <= len(row.boxes) and row.boxes[c - 1] else None
            box = tuple(box) if box else None
            try:
                n = parse_number(raw)
            except NormalisationError:
                out.issues.append(ReadIssue(key, row.page_index, box, raw, f"KPI cell is not one number ({raw!r})"))
                continue
            if n.kind == NumberKind.NOT_AVAILABLE or n.value is None:
                continue
            cb = bases.get(c)
            if cb is None or cb.basis is None:
                out.issues.append(ReadIssue(key, row.page_index, box, raw, f"reporting basis of {period.label} "
                                            f"unknown: {cb.reason if cb else 'no evidence'}"))
                continue
            value = n.value if n.kind == NumberKind.PERCENT else n.value.scaleb(-2)
            notes = tuple(n.notes) + (("not annualised",) if period.type == PeriodType.STUB and "*" in raw else ())
            out.candidates.append(TableCandidate(
                key, value, raw, "%", "ratio", period, cb.basis, row.page_index, box,
                (*row.groups, label, *table.columns[c]), cb.source, tuple(cb.evidence_pages), notes))
    return out


def read_kpi_tables(tables: Iterable[Table], statements: Iterable[BasisStatement]) -> ReadResult:
    statements = list(statements)
    out = ReadResult()
    for t in tables:
        out.extend(read_kpi_table(t, statements))
    return out
