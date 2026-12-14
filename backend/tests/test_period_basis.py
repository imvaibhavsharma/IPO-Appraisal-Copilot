"""Reporting basis per period from the offer document's own words, and per table column: the header word, the
document's statements (cited by page), or nothing; disagreement gives no basis and a reason, never a pick."""

from datetime import date
from pathlib import Path

import pymupdf
import pytest

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table, extract_tables
from app.pipeline.s4_extract.period_basis import (
    BasisStatement,
    basis_by_period,
    column_bases,
    find_basis_statements,
    header_period_end,
)

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
C, S = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE

AUDITOR = ("We have examined the Restated Consolidated Financial Information as at and for the year ended "
           "March 31, 2024. It is drawn from the audited special purpose interim consolidated financial statements "
           "of the Group as at and for the three months ended June 30, 2026, the audited consolidated financial "
           "statements of the Group as at and for the year ended March 31, 2026, the audited special purpose "
           "consolidated financial statements of the Group as at and for the year ended March 31, 2025, and the "
           "standalone audited financial statements of the Company as at and for the year ended March 31, 2024.")
NOTE = "The Company had no subsidiary until Fiscal 2025. Accordingly, Fiscal 2024 is presented on a standalone basis."


def test_statements_read_from_both_wordings_and_collective_name_skipped():
    found = find_basis_statements([(329, AUDITOR), (342, NOTE)])
    assert {(s.period_end, s.basis, s.page_index) for s in found} == {
        (date(2026, 6, 30), C, 329), (date(2026, 3, 31), C, 329), (date(2025, 3, 31), C, 329),
        (date(2024, 3, 31), S, 329), (date(2024, 3, 31), S, 342)}      # "Restated Consolidated ... 2024" ignored


def test_statements_that_disagree_give_no_basis():
    by = basis_by_period([BasisStatement(date(2024, 3, 31), S, 342, ""),
                          BasisStatement(date(2024, 3, 31), C, 500, "")])
    assert by[date(2024, 3, 31)] == (None, (342, 500))


@pytest.mark.parametrize("header,expected", [
    (("Consolidated", "As at", "March 31, 2026"), date(2026, 3, 31)),
    (("For the three", "months ended", "June 30, 2026"), date(2026, 6, 30)),
    (("As at March 31,", "2025"), date(2025, 3, 31)),
    (("Fiscal 2024",), date(2024, 3, 31)),
    (("FY24",), date(2024, 3, 31)),
    (("Amount",), None),
])
def test_header_period_end(header, expected):
    assert header_period_end(header) == expected


def table(columns, gaps):
    cells = ["1"] * (len(columns) - 1)
    return Table(page_index=331, table_no=0, pages=[331], bbox=(0, 0, 1, 1), columns=columns,
                 header_rows=3, header_gaps=gaps, unit="₹ million", col_edges=[],
                 rows=[Row(page_index=331, label="Total assets", indent=65, cells=cells, boxes=[None] * len(cells))])


TONBO_COLUMNS = [("Particulars",), ("As at", "June 30, 2026"), ("Consolidated", "As at", "March 31, 2026"),
                 ("As at", "March 31, 2025"), ("Standalone", "As at", "March 31, 2024")]


def test_unlabelled_columns_take_the_documents_basis_with_its_pages():
    statements = find_basis_statements([(329, AUDITOR), (342, NOTE)])
    out = {b.col: b for b in column_bases(table(TONBO_COLUMNS, [1, 3]), statements)}
    assert [out[c].basis for c in (1, 2, 3, 4)] == [C, C, C, S]
    assert out[1].source == "document" and out[1].evidence_pages == (329,)
    assert out[2].source == "header+document"
    assert out[4].source == "header+document" and out[4].evidence_pages == (329, 342)


def test_without_document_statements_unlabelled_columns_stay_unknown():
    out = {b.col: b for b in column_bases(table(TONBO_COLUMNS, [1, 3]), [])}
    assert out[1].basis is None and out[1].source == "unknown"
    assert out[2].basis == C and out[2].source == "header"


def test_header_contradicting_the_document_is_a_conflict():
    statements = [BasisStatement(date(2024, 3, 31), C, 100, "")]
    out = {b.col: b for b in column_bases(table(TONBO_COLUMNS, [1, 3]), statements)}
    assert out[4].basis is None and out[4].source == "conflict" and "Standalone" in out[4].reason


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_restated_balance_sheet_columns():
    data = (RAW / "rhp.pdf").read_bytes()
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        statements = find_basis_statements((i, doc[i].get_text()) for i in range(326, 346))
    by = basis_by_period(statements)
    assert by[date(2024, 3, 31)][0] == S and 342 in by[date(2024, 3, 31)][1]
    assert by[date(2025, 3, 31)][0] == by[date(2026, 3, 31)][0] == by[date(2026, 6, 30)][0] == C
    [bs] = [t for t in extract_tables(data, [331, 332]) if t.pages == [331, 332]]
    out = {b.col: b for b in column_bases(bs, statements)}
    assert [(out[c].period_end, out[c].basis) for c in (1, 2, 3, 4)] == [
        (date(2026, 6, 30), C), (date(2026, 3, 31), C), (date(2025, 3, 31), C), (date(2024, 3, 31), S)]
    assert out[3].source == "document"                     # FY2025: no basis word over it, read from the RHP
