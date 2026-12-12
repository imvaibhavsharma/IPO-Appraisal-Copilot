"""
Which reporting basis (consolidated or standalone) each financial period is on, from the offer document's own words.

A restated statement can mix bases across its columns: in the Tonbo RHP, June 2026, FY2026 and FY2025 are
consolidated and FY2024 is standalone, yet the column headers print "Consolidated" and "Standalone" over one
column each, with nothing on the page showing which columns each word covers (tables.header_gaps). The RHP says
it in words instead, and that is what is read here:
- "Fiscal 2024 is presented on a standalone basis";
- "the audited consolidated financial statements of the Group as at and for the year ended March 31, 2026" (the
  auditor's list of the financial statements the restated information is drawn from). The collective name
  "Restated Consolidated Financial Information" is skipped: it covers every period whatever its basis.

column_bases gives each body column of a table its basis with its evidence: the column's own header word, the
document's statements for that period end (cited by page), or nothing. A header that contradicts the document,
or statements that disagree with each other, give no basis and a reason: the reader puts such a column to
Manual review, never picks one. The LLM is not involved.

Inputs:   page texts (page index, text); a parsed Table
Outputs:  BasisStatement list; ColumnBasis per body column
Tests:    tests/test_period_basis.py: Tonbo FY2024 standalone, other periods consolidated, columns resolved
Design:   docs/design.md §4.4, §4.5 (reporting basis)
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Table
from app.pipeline.s5_validate.normalise import parse_date

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE = rf"((?:{_MONTHS})\s+\d{{1,2}},?\s+\d{{4}})"
_PRESENTED = re.compile(
    r"(?:fiscal|financial year|fy)\s*(\d{4})\s+(?:is|are|has been|have been|was|were)\s+(?:presented|prepared)\s+"
    r"on\s+an?\s+(standalone|consolidated)\s+basis", re.I)
_AUDITED = re.compile(
    rf"(?<!restated )\b(standalone|consolidated)\b(?:(?!\bstandalone\b|\bconsolidated\b)[^.;]){{0,120}}?"
    rf"\bas at and for the (?:year|period|(?:three|six|nine) months)(?: period)? ended {_DATE}", re.I)
_HEADER_FY = re.compile(r"\b(?:fiscal|fy|financial year)\s*'?(\d{4}|\d{2})\b", re.I)
_BASIS = {"consolidated": ReportingBasis.CONSOLIDATED, "standalone": ReportingBasis.STANDALONE}
FY_END_MONTH, FY_END_DAY = 3, 31


@dataclass(frozen=True)
class BasisStatement:
    period_end: date
    basis: ReportingBasis
    page_index: int
    quote: str


@dataclass(frozen=True)
class ColumnBasis:
    col: int
    period_end: date | None
    basis: ReportingBasis | None
    source: str                          # header | document | header+document | conflict | unknown
    evidence_pages: tuple[int, ...]
    reason: str


def _date(text: str) -> date:
    return parse_date(re.sub(r"\s*,\s*", ", ", re.sub(r"\s+", " ", text.strip())))


def find_basis_statements(pages: Iterable[tuple[int, str]]) -> list[BasisStatement]:
    out = []
    for page_index, raw in pages:
        text = " ".join(raw.split())
        for m in _PRESENTED.finditer(text):
            out.append(BasisStatement(date(int(m.group(1)), FY_END_MONTH, FY_END_DAY), _BASIS[m.group(2).lower()],
                                      page_index, m.group(0)))
        for m in _AUDITED.finditer(text):
            out.append(BasisStatement(_date(m.group(2)), _BASIS[m.group(1).lower()], page_index, m.group(0)))
    return out


def basis_by_period(statements: Iterable[BasisStatement]) -> dict[date, tuple[ReportingBasis | None, tuple[int, ...]]]:
    """Period end -> (basis, pages); basis None when the document's statements disagree."""
    seen: dict[date, dict[ReportingBasis, set[int]]] = {}
    for s in statements:
        seen.setdefault(s.period_end, {}).setdefault(s.basis, set()).add(s.page_index)
    out = {}
    for end, by_basis in seen.items():
        pages = tuple(sorted(set().union(*by_basis.values())))
        out[end] = (next(iter(by_basis)) if len(by_basis) == 1 else None, pages)
    return out


def header_period_end(header: Iterable[str]) -> date | None:
    """The period end a column header names: the last date printed, or Fiscal/FY year (31 March)."""
    text = " ".join(header)
    dates = re.findall(_DATE, text, re.I)
    if dates:
        try:
            return _date(dates[-1])
        except ValueError:
            return None
    m = _HEADER_FY.search(text)
    if m:
        year = int(m.group(1)) if len(m.group(1)) == 4 else 2000 + int(m.group(1))
        return date(year, FY_END_MONTH, FY_END_DAY)
    return None


def _header_basis(header: Iterable[str]) -> ReportingBasis | None:
    words = {w for w in re.findall(r"[a-z]+", " ".join(header).lower()) if w in _BASIS}
    return _BASIS[words.pop()] if len(words) == 1 else None


def column_bases(table: Table, statements: Iterable[BasisStatement],
                 ends: dict[int, date] | None = None) -> list[ColumnBasis]:
    """Basis of every body column that holds values, with its evidence. `ends`: period ends the caller read for
    columns whose header prints none of its own (a bare year under a "Fiscal" banner)."""
    by_period = basis_by_period(statements)
    used = sorted({c.col for c in table.cells()})
    out = []
    for c in used:
        header = table.columns[c] if c < len(table.columns) else ()
        end = header_period_end(header) or (ends or {}).get(c)
        printed = None if c in table.header_gaps else _header_basis(header)
        doc_basis, pages = by_period.get(end, (None, ())) if end else (None, ())
        if end and end in by_period and doc_basis is None:
            out.append(ColumnBasis(c, end, None, "conflict", pages,
                                   f"the document states both bases for the period ended {end:%d %b %Y}"))
        elif printed and doc_basis and printed != doc_basis:
            out.append(ColumnBasis(c, end, None, "conflict", pages,
                                   f"header says {printed}, the document says {doc_basis} for {end:%d %b %Y}"))
        elif printed:
            out.append(ColumnBasis(c, end, printed, "header+document" if doc_basis else "header", pages,
                                   "printed in the column header"))
        elif doc_basis:
            out.append(ColumnBasis(c, end, doc_basis, "document", pages,
                                   f"the document states the period ended {end:%d %b %Y} is {doc_basis}"))
        else:
            why = "no period end in the header" if end is None else f"no basis stated for {end:%d %b %Y}"
            out.append(ColumnBasis(c, end, None, "unknown", (), why))
    return out
