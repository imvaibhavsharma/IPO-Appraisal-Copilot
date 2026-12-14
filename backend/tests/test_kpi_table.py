"""Printed KPI reader (s4_extract/kpi_table.py): ROE and ROCE as printed, labels, units guard, real RHP."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract.kpi_table import read_kpi_table, read_kpi_tables
from app.pipeline.s4_extract.period_basis import BasisStatement

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
C, S = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE
STATEMENTS = [BasisStatement(date(2024, 3, 31), S, 342, "Fiscal 2024 is presented on a standalone basis"),
              BasisStatement(date(2025, 3, 31), C, 329, "audited consolidated financial statements ... 2025"),
              BasisStatement(date(2026, 3, 31), C, 329, "audited consolidated financial statements ... 2026")]
COLUMNS = ("Fiscal 2026", "Fiscal 2025", "Fiscal 2024")


def row(label, *cells, page=7):
    return Row(page, label, 50.0, list(cells), [(10.0 * i, 1.0, 10.0 * i + 8, 9.0) for i in range(len(cells))])


def table(rows, *, units=("Sr. No.", "Particulars", "Units")):
    """Column 0 is the label column; the units column precedes the periods."""
    cols = [(h,) for h in units] + [(c,) for c in COLUMNS]
    return Table(7, 0, [7], (0, 0, 1, 1), cols, 1, [], None, [], rows)


def test_split_and_reordered_labels_read_as_ratios_per_period_and_basis():
    res = read_kpi_table(table([
        row("9", "ROCE(9)", "%", "27.41", "14.54", "67.76"),       # label split over serial and label cells
        row("10", "%(10) RoE", "%", "20.20", "9.75", "52.72"),       # unit printed into the label cell
        row("11", "Revenue from operations", "₹ million", "1,000", "800", "600"),
    ]), STATEMENTS)
    got = {(c.field_name, c.period.label, c.basis): c.value for c in res.candidates}
    assert got == {("financial.roce_printed", "FY26", C): D("0.2741"), ("financial.roce_printed", "FY25", C): D("0.1454"),
                   ("financial.roce_printed", "FY24", S): D("0.6776"), ("financial.roe_printed", "FY26", C): D("0.2020"),
                   ("financial.roe_printed", "FY25", C): D("0.0975"), ("financial.roe_printed", "FY24", S): D("0.5272")}
    assert not res.issues and all(c.bbox and c.page_index == 7 for c in res.candidates)


def test_a_ratio_is_never_taken_from_an_amount_row_or_a_table_without_a_units_column():
    amount = read_kpi_table(table([row("9", "ROCE", "₹ million", "27.41", "14.54", "67.76")]), STATEMENTS)
    assert not amount.candidates
    no_units = read_kpi_table(table([row("9", "ROCE", "27.41", "14.54", "67.76", "1")],
                                    units=("Sr. No.", "Particulars", "Notes")), STATEMENTS)
    assert not no_units.candidates
    near = read_kpi_table(table([row("9", "Adjusted ROCE", "%", "27.41", "14.54", "67.76")]), STATEMENTS)
    assert not near.candidates                                       # exact label only


def test_a_cell_that_is_not_one_number_is_an_issue_and_na_gives_nothing():
    res = read_kpi_table(table([row("9", "ROCE", "%", "27.41 / 28", "NA", "67.76")]), STATEMENTS)
    assert [c.period.label for c in res.candidates] == ["FY24"]
    assert len(res.issues) == 1 and "not one number" in res.issues[0].reason


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_kpi_tables_agree_on_both_pages_with_boxes():
    import pymupdf

    from app.pipeline.s2_parse.tables import extract_tables
    from app.pipeline.s4_extract.period_basis import find_basis_statements

    data = (RAW / "rhp.pdf").read_bytes()
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        statements = find_basis_statements((i, p.get_text()) for i, p in enumerate(doc))
    res = read_kpi_tables(extract_tables(data, [148, 416]), statements)
    assert not res.issues
    by = {}
    for c in res.candidates:
        by.setdefault((c.field_name, c.period.label, c.basis), set()).add((c.value, c.page_index))
    for key, want in {("financial.roce_printed", "FY26", C): D("0.1454"), ("financial.roe_printed", "FY26", C): D("0.0975"),
                      ("financial.roce_printed", "FY24", S): D("0.6776"), ("financial.roe_printed", "FY24", S): D("0.5272"),
                      ("financial.roce_printed", "FY25", C): D("0.2741"), ("financial.roe_printed", "FY25", C): D("0.2020"),
                      ("financial.roce_printed", "3M ended 30-Jun-2026", C): D("-0.0431")}.items():
        assert {v for v, _ in by[key]} == {want} and {p for _, p in by[key]} == {148, 416}, key
    assert all(c.bbox for c in res.candidates)
    stub = next(c for c in res.candidates if c.period.label == "3M ended 30-Jun-2026")
    assert "not annualised" in stub.notes                            # printed "(4.31%)*": a stub, as printed
