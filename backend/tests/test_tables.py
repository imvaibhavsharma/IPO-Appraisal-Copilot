"""Tables (design §4.2): ruled tables read cell by cell, each cell with its row label, row groups, column header
path and box; spanning headers reach every column they cover; a header row that labels only some columns is
reported, never guessed; continued tables joined by matching headers; cached per page range and audited."""

import json
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.enums import Confidentiality, DocumentType
from app.pipeline.s1_ingest.service import DocumentMeta, ingest
from app.pipeline.s2_parse.text_layer import page_words
from app.pipeline.s2_parse.tables import (
    Row,
    Table,
    _header_extent,
    _made_whole,
    _phrases,
    _regroup,
    assign_groups,
    build_table,
    extract_tables,
    find_unit,
    is_value,
    join_continued,
    merge_wrapped,
    page_tables,
    parse_tables,
    tables_key,
)

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
EDGES = [60, 260, 340, 420, 500]                       # four columns: label + three periods
ROW_H = 16


def draw_table(page, rows, *, top=100, edges=EDGES, bold_rows=(), spans=None):
    """Draw a fully ruled grid. spans maps a row number to {start_col: end_col} merged cells (no inner line)."""
    spans = spans or {}
    bottom = top + ROW_H * len(rows)
    for r in range(len(rows) + 1):
        page.draw_line((edges[0], top + r * ROW_H), (edges[-1], top + r * ROW_H))
    for r, row in enumerate(rows):
        y0, y1 = top + r * ROW_H, top + (r + 1) * ROW_H
        merged = {c for s, e in spans.get(r, {}).items() for c in range(s + 1, e + 1)}
        for c, x in enumerate(edges):
            if c not in merged:
                page.draw_line((x, y0), (x, y1))
        c = 0
        while c < len(row):
            end = spans.get(r, {}).get(c, c)
            text = row[c]
            if text:
                font = "hebo" if r in bold_rows else "helv"
                width = pymupdf.get_text_length(text, fontname=font, fontsize=8)
                x = (edges[c] + 3) if c == 0 else (edges[end + 1] + edges[c]) / 2 - width / 2
                page.insert_text((x, y1 - 4.5), text, fontname=font, fontsize=8)
            c = end + 1
    return bottom


HEADER = [["Particulars", "As at June 30,", "As at March 31,", ""],
          ["", "2026", "2026", "2025"]]
BODY = [["ASSETS", "", "", ""],
        ["Non-current assets", "", "", ""],
        ["Property, plant and equipment", "243.68", "248.03", "244.84"],
        ["Intangible assets", "1,669.75", "1,627.01", "1,651.92"],
        ["Total non-current assets", "1,913.43", "1,875.04", "1,896.76"],
        ["Current assets", "", "", ""],
        ["Inventories", "(12.50)", "-", "0.03"]]


def statement_pdf(*, continued=False, repeat_header=True, sparse=False) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    header = [["", "Consolidated", "", "Standalone"]] + HEADER if sparse else HEADER
    bold = set(range(len(header)))
    spans = {len(header) - 2: {2: 3}}                     # "As at March 31," spans both March columns
    page.insert_text((60, 92), "(All amounts are in Million of Indian Rupees, unless otherwise stated)",
                     fontname="helv", fontsize=8)
    draw_table(page, header + BODY, bold_rows=bold, spans=spans)
    if continued:
        page2 = doc.new_page(width=595, height=842)
        tail = [["Trade receivables", "512.10", "498.00", "301.55"],
                ["Total current assets", "499.60", "498.00", "301.58"]]
        rows = (header + tail) if repeat_header else tail
        draw_table(page2, rows, top=60, bold_rows=bold if repeat_header else (), spans=spans if repeat_header else {})
    return doc.tobytes()


def by_label(table: Table):
    return {(c.row_label, c.col_header): c for c in table.cells()}


@pytest.mark.parametrize("text,expected", [
    ("1,669.75", True), ("(3.20)", True), ("-", True), ("–", True), ("[●]", True), ("12.5%", True),
    ("62.61*", True), ("Nil", True), ("2026", False), ("March 31,", False), ("Total", False), ("", False)])
def test_is_value(text, expected):
    assert is_value(text) is expected


def test_cells_carry_row_label_groups_column_header_and_box():
    with pymupdf.open(stream=statement_pdf(), filetype="pdf") as doc:
        [table] = page_tables(doc[0], 0)
    assert table.page_index == 0 and table.pages == [0] and len(table.columns) == 4
    assert table.columns[0] == ("Particulars",)
    assert table.columns[1] == ("As at June 30,", "2026")
    cells = by_label(table)
    ppe = cells[("Property, plant and equipment", ("As at June 30,", "2026"))]
    assert ppe.text == "243.68" and ppe.page_index == 0 and ppe.col == 1
    assert ppe.row_groups == ("ASSETS", "Non-current assets")
    x0, y0, x1, y1 = ppe.bbox
    assert 260 < x0 < x1 < 340 and y0 < y1                  # box of the printed value, inside its column
    inv = cells[("Inventories", ("As at March 31,", "2025"))]
    assert inv.text == "0.03" and inv.row_groups == ("ASSETS", "Current assets")   # Total closed the group
    total = cells[("Total non-current assets", ("As at June 30,", "2026"))]
    assert total.row_groups == ("ASSETS",)


def test_spanning_header_reaches_every_column_it_covers():
    with pymupdf.open(stream=statement_pdf(), filetype="pdf") as doc:
        [table] = page_tables(doc[0], 0)
    assert table.columns[2] == ("As at March 31,", "2026")
    assert table.columns[3] == ("As at March 31,", "2025")
    assert table.header_gaps == []


def heads(*columns):
    """Per column {header row: phrase}; a phrase is (height, left, right, text), the same one for all it spans."""
    return [{}, *[{r: p for r, p in enumerate(c) if p} for c in columns]]


JUNE, MARCH = (9, 205, 345, "Three months ended June 30,"), (9, 396, 485, "Fiscal ended March 31,")


def year(x, text):
    return (20, x, x + 18, text)


def test_a_heading_never_holds_the_same_year_twice_the_outer_column_is_its_neighbours():
    """Jio Platforms prints June 2026 and 2025, then March 2026, 2025 and 2024, and the box of the first heading ends
    inside the third column: read by position alone, March 2026 would be a second June 2026."""
    h = heads((JUNE, year(216, "2026")), (JUNE, year(282, "2025")), (JUNE, year(349, "2026")), (MARCH, year(415, "2025")),
              (MARCH, year(480, "2024")))
    assert _regroup(h, [1, 2, 3, 4, 5])
    assert [h[c][0][3] for c in range(1, 6)] == [JUNE[3], JUNE[3], MARCH[3], MARCH[3], MARCH[3]]
    # the other way round: the last June column taken by the March heading
    h = heads((JUNE, year(216, "2026")), (MARCH, year(282, "2025")), (MARCH, year(349, "2026")), (MARCH, year(415, "2025")))
    assert _regroup(h, [1, 2, 3, 4]) and h[2][0] == JUNE


def test_one_year_printed_over_two_columns_stays_one_period():
    """An amount and its percentage share one printed year: nothing is moved, nor where two moves would do."""
    both = year(240, "2026")
    h = heads((JUNE, both), (JUNE, both), (MARCH, year(349, "2025")), (MARCH, year(415, "2024")))
    assert not _regroup(h, [1, 2, 3, 4]) and h[2][0] == JUNE
    first, last = (9, 60, 90, "Quarter"), (9, 500, 560, "Fiscal")
    h = heads((first, year(60, "2023")), (JUNE, year(216, "2026")), (JUNE, year(282, "2026")), (last, year(500, "2024")))
    assert not _regroup(h, [1, 2, 3, 4]) and h[2][0] == h[3][0] == JUNE


def two_dates_in_one_column(*figures):
    """A column the finder left whole, headed with two dates, over lines of the figures given."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    rows = [["Particulars", "", "March 31, 2024"], *([f"Line {n} of the table", "", "7.40"] for n in range(len(figures)))]
    draw_table(page, rows, edges=[60, 220, 420, 500], bold_rows={0})
    for r, line in enumerate([("March 31, 2026", "March 31, 2025"), *figures]):
        for right, text in zip((310, 410), line, strict=False):
            font = "hebo" if r == 0 else "helv"
            page.insert_text((right - pymupdf.get_text_length(text, fontname=font, fontsize=8), 100 + (r + 1) * ROW_H - 4.5),
                             text, fontsize=8, fontname=font)
    return page_tables(doc[0], 0)[0]


def test_two_dates_over_two_figures_on_every_one_of_a_few_lines_are_two_columns():
    t = two_dates_in_one_column(("9.19", "8.45"), ("8.88", "8.12"))
    assert [c[0] for c in t.columns[1:]] == ["March 31, 2026", "March 31, 2025", "March 31, 2024"]
    assert [r.cells for r in t.rows] == [["9.19", "8.45", "7.40"], ["8.88", "8.12", "7.40"]]
    t = two_dates_in_one_column(("9.19", "8.45"), ("8.88",))                  # which year the single figure is of: not known
    assert len(t.columns) == 3


def built(rows, edges=(0, 200, 280, 360), cells=(), **kw):
    """A table from its printed cells; "\\n" in a cell is a line break, "\\t" moves to the cell's second half. Letters are
    4 points wide, nothing is bold."""
    words, bands, y = [], [], 0.0
    for row in rows:
        lines = max(len(c.split("\n")) for c in row)
        bands.append((y, y + 10 * lines + 4))
        for c, text in enumerate(row):
            for n, line in enumerate(text.split("\n")):
                for half, part in enumerate(line.split("\t")):
                    x = edges[c] + 2.0 + half * (edges[c + 1] - edges[c]) / 2
                    for w in part.split():
                        words.append((x, y + 2 + 10 * n, x + 4 * len(w), y + 10 + 10 * n, w))
                        x += 4 * len(w) + 2
        y = bands[-1][1]
    return build_table(bands, list(edges), words, page_index=0, table_no=0, bbox=(0, 0, edges[-1], y), bold=[], cells=cells, **kw)


def read(t):
    return [(r.label, r.cells) for r in t.rows]


def test_a_plain_header_is_known_by_its_words_and_particulars_heads_the_labels():
    t = built([["Particulars", "30", "June, 2026"], ["Total income", "10.00", "20.00"]])
    assert t.header_rows == 1 and t.columns[0] == ("Particulars",) and read(t) == [("Total income", ["10.00", "20.00"])]
    t = built([["Particulars", "As at", "As at"], ["", "March 31, 2026", "March 31, 2025"], ["Total assets", "10.00", "20.00"]])
    assert t.columns[1:] == [("As at", "March 31, 2026"), ("As at", "March 31, 2025")]


def test_a_title_printed_inside_the_frame_stands_above_the_table():
    t = built([["Restated Statement of Assets and Liabilities", "", ""], ["Particulars", "March 31, 2026", "March 31, 2025"],
               ["Total assets", "10.00", "20.00"]])
    assert t.text_above == "Restated Statement of Assets and Liabilities" and t.columns[1] == ("March 31, 2026",)
    assert read(t) == [("Total assets", ["10.00", "20.00"])]


def test_a_running_page_title_inside_the_frame_is_no_heading():
    """Anjali LabTech draws the frame round the page's running title too; its columns are headed three rows further down."""
    t = built([["Example Limited", "CIN:", "U32112GJ2021PLC122609"],
               ["Statement of Cash Flows", "(In INR", "Millions, unless stated)"],
               ["Particulars", "Year ended", "Year ended"], ["", "31 March 2026", "31 March 2025"],
               ["Net cash used", "1.00", "2.00"]])
    assert t.columns[1:] == [("Year ended", "31 March 2026"), ("Year ended", "31 March 2025")] and t.header_rows == 4
    assert t.text_above.split("\n")[1].startswith("Statement of Cash Flows") and read(t) == [("Net cash used", ["1.00", "2.00"])]


def test_a_title_over_a_group_of_rows_is_no_part_of_the_header():
    """Swara Baby prints "Financial Measures" across the columns, right below their dates."""
    dates = ["Measures", "Unit", "For the three months ended June 30, 2026", "Fiscal 2026"]
    body = ["Revenue from operations", "₹ millions", "3,228.84", "11,639.00"]
    assert _header_extent([dates, ["", "", "Financial", "Measures"], ["", "", "GAAP", "Measures"], body],
                          [True, True, True, False]) == (1, [])
    # what a column holds is part of its heading
    assert _header_extent([dates, ["", "", "Proforma", "Restated"], body], [True, True, False]) == (2, [])


def test_serial_numbers_and_labels_indented_into_their_own_column():
    edges = (0, 40, 220, 300, 380)
    t = built([["Sr. No.", "Particulars", "March 31, 2026", "March 31, 2025"], ["1", "Revenue from operations", "10.00", "20.00"],
               ["2", "Other income", "1.00", "2.00"], ["3", "Total income", "11.00", "22.00"]], edges)
    assert [r.label for r in t.rows] == ["Revenue from operations", "Other income", "Total income"]
    assert t.columns[1:] == [("March 31, 2026",), ("March 31, 2025",)]
    t = built([["Particulars", "", "March 31, 2026", "March 31, 2025"], ["Current assets", "", "", ""],
               ["", "Inventories", "1.00", "2.00"], ["", "Trade receivables", "3.00", "4.00"],
               ["", "Other assets", "5.00", "6.00"],
               ["Total current assets", "", "9.00", "12.00"]], (0, 90, 220, 300, 380))
    assert [r.label for r in t.rows] == ["Current assets", "Inventories", "Trade receivables", "Other assets",
                                         "Total current assets"]
    assert t.rows[1].cells == ["1.00", "2.00"]


def test_a_remark_under_the_last_line_is_no_reason_to_take_the_numbers_for_the_labels():
    """Saraswati Saree: "SIGNIFICANT ACCOUNTING POLICIES & NOTES ..." stands inside the frame, across its columns."""
    edges = (0, 40, 220, 300, 380)
    rows = [["Sr. No.", "Particulars", "March 31, 2026", "March 31, 2025"], ["A.", "Inventories", "10.00", "20.00"],
            ["(1)", "Trade receivables", "1.00", "2.00"], ["B.", "Total assets", "11.00", "22.00"]]
    t = built([*rows, ["SCHEDULE D", "TO THE RESTATED FINANCIAL STATEMENTS", "", ""]], edges)
    assert [r.label for r in t.rows][:3] == ["Inventories", "Trade receivables", "Total assets"]
    assert t.rows[0].cells == ["10.00", "20.00"]


def test_a_label_that_runs_over_the_edge_of_the_numbers_column_is_one_label():
    """Krishna Buildspace: "(a)" stands in a narrow column of its own, "Revenue from operations" runs over its edge."""
    def lines(second, *cells):
        return [["", "Particulars", "March 31, 2026", "March 31, 2025"], ["Income", "", "", ""],
                ["Revenue from operations", "", "10.00", "20.00"], ["Other income", "", "1.00", "2.00"],
                ["(a)", "Cost of materials", "5.00", "6.00"], ["(b)", "Other expenses", "2.00", "3.00"],
                [second, *cells, "4.00", "13.00"], ["(a)", "Owners of the parent", "3.00", "9.00"]]
    t = built(lines("Profit for the year", ""), (0, 31, 220, 300, 380))
    assert [r.label for r in t.rows] == ["Income", "Revenue from operations", "Other income", "(a) Cost of materials",
                                         "(b) Other expenses", "Profit for the year", "(a) Owners of the parent"]
    assert t.columns[1:] == [("March 31, 2026",), ("March 31, 2025",)] and t.rows[-1].cells == ["3.00", "9.00"]
    # words of its own beside the next column's words: two columns
    t = built([["Particulars", "Nature", "March 31, 2026", "March 31, 2025"], ["Rent", "Paid to", "1.00", "2.00"],
               ["Fees", "Received", "3.00", "4.00"], ["Loans", "Given to", "5.00", "6.00"]], (0, 90, 220, 300, 380))
    assert [(r.label, r.cells[0]) for r in t.rows][-3:] == [("Rent", "Paid to"), ("Fees", "Received"), ("Loans", "Given to")]


def test_lines_the_finder_left_in_one_row_are_rows_of_their_own():
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"],
               ["Inventories\nTrade receivables\nOther assets", "1.00\n3.00\n5.00", "2.00\n4.00\n6.00"]])
    assert read(t) == [("Inventories", ["1.00", "2.00"]), ("Trade receivables", ["3.00", "4.00"]),
                       ("Other assets", ["5.00", "6.00"])]
    # details in one column, totals in the next (Saraswati's cash flow): the minus sign stands apart from its figure, and
    # the total's letter among the details
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"],
               ["Depreciation\nTrade payables\nCash from operations\nInterest\nTax", "9.78\n-\t136.56\n \n24.68\nA",
                " \n \n-\t85.40\n \n6.31"]])
    assert read(t) == [("Depreciation", ["9.78", ""]), ("Trade payables", ["- 136.56", ""]),
                       ("Cash from operations", ["", "- 85.40"]), ("Interest", ["24.68", ""]), ("Tax", ["A", "6.31"])]
    # a heading and its first line in one cell: the figures belong to the line they stand beside
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"], ["Current assets\n(a) Inventories", "\n1.00", "\n2.00"]])
    assert read(t) == [("Current assets", ["", ""]), ("(a) Inventories", ["1.00", "2.00"])]


def test_a_heading_cut_off_from_its_column_by_a_rule_heads_the_figures_beside_it():
    t = built([["Particulars", "March 31, 2026", "", "March 31, 2025"], ["Inventories", "", "1,000.00", "2,000.00"],
               ["Total assets", "", "9,000.00", "8,000.00"]], (0, 200, 280, 330, 410))
    assert t.columns == [("Particulars",), (), ("March 31, 2026",), ("March 31, 2025",)] and t.header_gaps == []


def test_a_column_that_kept_only_a_part_of_its_heading_gets_all_of_it_from_the_empty_column_beside_it():
    t = built([["Particulars", "AS AT", "AS AT", "AS AT"], ["", "31st March 2026", "", "31st March 2025"],
               ["Inventories", "", "1,000.00", "2,000.00"], ["Total assets", "", "9,000.00", "8,000.00"]],
              (0, 200, 280, 330, 410))
    assert t.columns[1:] == [(), ("AS AT", "31st March 2026"), ("AS AT", "31st March 2025")]


def test_an_empty_column_never_gives_its_date_to_a_column_with_a_date_of_its_own():
    t = built([["Particulars", "As at", "As at", "As at"], ["", "March 31, 2026", "March 31, 2025", "March 31, 2024"],
               ["Inventories", "", "1,000.00", "2,000.00"], ["Total assets", "", "9,000.00", "8,000.00"]],
              (0, 200, 280, 360, 440))
    assert t.columns[1:] == [("As at", "March 31, 2026"), ("As at", "March 31, 2025"), ("As at", "March 31, 2024")]


def test_columns_without_a_rule_between_them_are_parted_with_their_dates():
    t = built([["Particulars", "March 31, 2026\tMarch 31, 2025"], ["Inventories", "1,000.00\t2,000.00"],
               ["Trade receivables", "3,000.00\t4,000.00"], ["Other assets", "5,000.00\t6,000.00"]], (0, 200, 360))
    assert t.columns[1:] == [("March 31, 2026",), ("March 31, 2025",)] and t.header_gaps == []
    assert [r.cells for r in t.rows] == [["1,000.00", "2,000.00"], ["3,000.00", "4,000.00"], ["5,000.00", "6,000.00"]]


def test_header_row_labelling_only_some_columns_is_reported_not_guessed():
    with pymupdf.open(stream=statement_pdf(sparse=True), filetype="pdf") as doc:
        [table] = page_tables(doc[0], 0)
    assert table.columns[1] == ("Consolidated", "As at June 30,", "2026")
    assert table.columns[2] == ("As at March 31,", "2026")         # no basis word given to it by guessing
    assert table.columns[3] == ("Standalone", "As at March 31,", "2025")
    assert table.header_gaps == [2]


def test_body_values_never_read_as_header():
    with pymupdf.open(stream=statement_pdf(), filetype="pdf") as doc:
        [table] = page_tables(doc[0], 0)
    assert table.header_rows == 2
    assert [r.label for r in table.rows][:2] == ["ASSETS", "Non-current assets"]


def test_continued_table_joined_by_matching_headers():
    tables = extract_tables(statement_pdf(continued=True), range(2))
    assert len(tables) == 1
    [table] = tables
    assert table.pages == [0, 1]
    cells = by_label(table)
    tr = cells[("Trade receivables", ("As at June 30,", "2026"))]
    assert tr.text == "512.10" and tr.page_index == 1
    assert tr.row_groups == ("ASSETS", "Current assets")           # groups carry across the page break


@pytest.mark.parametrize("again, joined", [
    (("As at March", "31, 2026"), True),                            # the same words, however they break into lines
    (("AS AT", "MARCH 31, 2026"), True), (("As at", "March 31, 2025"), False)])
def test_a_repeated_heading_may_break_into_lines_differently(again, joined):
    def page(i, heading, label):
        t = built([["Particulars", "March 31, 2026"], [label, "1,000.00"]], (0, 200, 280))
        t.columns, t.page_index, t.pages, t.last_on_page = [("Particulars",), heading], i, [i], True
        for r in t.rows:
            r.page_index = i
        return t

    tables = join_continued([page(4, ("As at", "March 31, 2026"), "Inventories"), page(5, again, "Trade receivables")])
    assert [t.pages for t in tables] == ([[4, 5]] if joined else [[4], [5]])


def test_continued_table_without_repeated_header_joined_on_column_positions():
    [table] = extract_tables(statement_pdf(continued=True, repeat_header=False), range(2))
    assert table.pages == [0, 1]
    assert by_label(table)[("Total current assets", ("As at March 31,", "2025"))].text == "301.58"


def test_tables_with_different_headers_stay_apart():
    a = statement_pdf()
    doc = pymupdf.open(stream=a, filetype="pdf")
    page2 = doc.new_page(width=595, height=842)
    draw_table(page2, [["Name", "Shares", "Percent", "Category"], ["Anchor A", "100", "1.5%", "QIB"]],
               top=60, bold_rows={0})
    tables = extract_tables(doc.tobytes(), range(2))
    assert [t.pages for t in tables] == [[0], [1]]


def test_join_requires_consecutive_pages():
    one = extract_tables(statement_pdf(continued=True), [0])
    two = extract_tables(statement_pdf(continued=True), [1])
    two[0].page_index = two[0].pages[0] = 2
    assert len(join_continued(one + two)) == 2


def test_missing_column_rule_recovered_from_value_alignment():
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    edges = [60, 260, 420, 500]                          # no rule between the June and March columns
    rows = [["Particulars", "", "2025"], ["Net profit before tax", "", "992.65"],
            ["Depreciation", "", "60.12"], ["Finance costs", "", "75.30"], ["Interest income", "", "(10.08)"]]
    draw_table(page, rows, edges=edges, bold_rows={0})
    for r, (a, b) in enumerate([("2026", "FY2026"), ("(237.48)", "699.59"), ("15.20", "58.01"), ("19.75", "70.40"),
                                ("(2.33)", "(9.61)")]):
        y = 100 + (r + 1) * ROW_H - 4.5
        page.insert_text((300 - pymupdf.get_text_length(a, fontsize=8), y), a, fontsize=8,
                         fontname="hebo" if r == 0 else "helv")
        page.insert_text((410 - pymupdf.get_text_length(b, fontsize=8), y), b, fontsize=8,
                         fontname="hebo" if r == 0 else "helv")
    [table] = page_tables(doc[0], 0)
    assert len(table.columns) == 4
    cells = {(c.row_label, c.col): c.text for c in table.cells()}
    assert cells[("Net profit before tax", 1)] == "(237.48)" and cells[("Net profit before tax", 2)] == "699.59"
    assert table.columns[1] == ("2026",) and table.columns[2] == ("FY2026",)


def row(label, *cells, indent=65.0, bold=False, page=0):
    cells = list(cells) or ["", ""]
    return Row(page_index=page, label=label, indent=indent, cells=cells, boxes=[None] * len(cells), bold=bold)


def groups_of(rows):
    assign_groups(rows)
    return {r.label: tuple(r.groups) for r in rows}


def test_group_without_total_ends_when_rows_step_back_out():
    g = groups_of([row("ASSETS", bold=True), row("Non-current assets", bold=True), row("Plant", "1", "2"),
                   row("Financial assets"), row("Investments", "1", "2", indent=82),
                   row("Loans", "1", "2", indent=82), row("Other non-current assets", "1", "2"),
                   row("Total non-current assets", "3", "4", bold=True), row("Total assets", "3", "4", bold=True)])
    assert g["Investments"] == g["Loans"] == ("ASSETS", "Non-current assets", "Financial assets")
    assert g["Other non-current assets"] == ("ASSETS", "Non-current assets")      # stepped out of Financial assets
    assert g["Total non-current assets"] == ("ASSETS",) and g["Total assets"] == ()


def test_cash_flow_groups_closed_by_net_cash_rows_and_bold_subtotals():
    g = groups_of([row("Cash flow from operating activities", bold=True), row("Net profit before tax", "1", "2"),
                   row("Adjustments for:", bold=True), row("Depreciation", "1", "2"),
                   row("Operating profit before working capital changes", "1", "2", bold=True),
                   row("Net cash from operating activities (A)", "1", "2", bold=True),
                   row("Cash flow from investing activities:", bold=True), row("Interest received", "1", "2"),
                   row("Net cash from / (used in) investing activities (B)", "1", "2", bold=True),
                   row("Cash flow from financing activities:", bold=True), row("Finance cost paid", "1", "2"),
                   row("Net cash from / (used in) financing activities (C)", "1", "2", bold=True)])
    assert g["Depreciation"] == ("Cash flow from operating activities", "Adjustments for:")
    assert g["Operating profit before working capital changes"] == ("Cash flow from operating activities",)
    assert g["Net cash from operating activities (A)"] == ()
    assert g["Interest received"] == ("Cash flow from investing activities:",)
    assert g["Finance cost paid"] == ("Cash flow from financing activities:",)


def test_bold_header_without_total_ends_at_the_next_bold_subtotal():
    g = groups_of([row("Tax expense", bold=True), row("Current tax", "1", "2"), row("Deferred tax", "1", "2"),
                   row("Profit for the year", "5", "6", bold=True)])
    assert g["Deferred tax"] == ("Tax expense",) and g["Profit for the year"] == ()


def test_wrapped_labels_joined():
    rows = merge_wrapped([row("Other equity - attributable to owners of the", "", ""), row("Company", "7", "8"),
                          row("- Total outstanding dues of", "", ""), row("creditors other than micro and", "", ""),
                          row("small enterprises", "1", "2"), row("Payments for intangible assets", "3", "4"),
                          row("under development", "", ""), row("Net increase in cash", "", ""), row("(A+B+C)", "9", "9"),
                          row("Financial assets", "", ""), row("Investments", "5", "6")])
    assert [(r.label, r.cells[0]) for r in rows] == [
        ("Other equity - attributable to owners of the Company", "7"),
        ("- Total outstanding dues of creditors other than micro and small enterprises", "1"),
        ("Payments for intangible assets under development", "3"),
        ("Net increase in cash (A+B+C)", "9"),
        ("Financial assets", ""), ("Investments", "5")]                  # a real header is left alone


def test_values_printed_a_line_below_their_label_move_up():
    """As in the Tonbo cash flow: each label is top-aligned and its numbers bottom-aligned in a tall row, so the
    grid puts a value in the band below its label, next to the following label."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    edges, bands = [40, 300, 420], [100, 112, 124, 148, 160]
    for y in bands:
        page.draw_line((edges[0], y), (edges[-1], y))
    for x in edges:
        page.draw_line((x, bands[0]), (x, bands[-1]))
    page.insert_text((42, 109), "Particulars", fontname="hebo", fontsize=8)
    page.insert_text((360, 109), "FY2026", fontname="hebo", fontsize=8)
    page.insert_text((42, 121), "Payments for property", fontsize=8)
    page.insert_text((370, 133), "(8.63)", fontsize=8)                  # value of the row above
    page.insert_text((42, 145), "Interest received and", fontsize=8)
    page.insert_text((42, 157), "dividends", fontsize=8)
    page.insert_text((370, 157), "12.60", fontsize=8)
    [table] = page_tables(doc[0], 0)
    assert {r.label: r.cells[0] for r in table.rows} == {"Payments for property": "(8.63)",
                                                          "Interest received and dividends": "12.60"}


def test_unit_read_from_header_or_caption():
    with pymupdf.open(stream=statement_pdf(), filetype="pdf") as doc:
        [table] = page_tables(doc[0], 0)
    assert table.unit == "₹ million"


def landscape_on_rotated_page() -> bytes:
    """A portrait page turned 90 degrees whose landscape table reads upright on screen, as in RHP annexures."""
    src = pymupdf.open()
    draw_table(src.new_page(width=842, height=595), HEADER + BODY, bold_rows={0, 1}, spans={0: {2: 3}})
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.set_rotation(90)
    page.show_pdf_page(page.rect, src, 0, rotate=90)
    return doc.tobytes()


def test_rotated_page_table_read_and_boxed_in_display_space():
    with pymupdf.open(stream=landscape_on_rotated_page(), filetype="pdf") as doc:
        page = doc[0]
        [table] = page_tables(page, 0)
        [word] = [w for w in page_words(page) if w[4] == "243.68"]
        assert page.rotation == 90 and (page.rect.width, page.rect.height) == (842, 595)
    assert table.columns[1] == ("As at June 30,", "2026")
    ppe = by_label(table)[("Property, plant and equipment", ("As at June 30,", "2026"))]
    assert ppe.text == "243.68" and ppe.bbox == word[:4]      # the same box the viewer highlights


def test_round_trip_through_dict():
    [table] = extract_tables(statement_pdf(continued=True), range(2))
    again = Table.from_dict(json.loads(json.dumps(table.to_dict())))
    assert list(again.cells()) == list(table.cells())


@pytest.fixture
def store(tmp_path):
    return LocalStorage(tmp_path / "storage")


def test_parse_tables_caches_and_audits_once(session, store):
    doc = ingest(session, store, statement_pdf(continued=True),
                 DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC), uploaded_by="analyst").document
    first = parse_tables(session, store, doc, 0, 1)
    again = parse_tables(session, store, doc, 0, 1)
    assert len(first) == 1 and [t.to_dict() for t in again] == [t.to_dict() for t in first]
    assert store.exists(tables_key(doc.checksum, 0, 1))
    events = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.tables_parsed")).all()
    assert len(events) == 1 and events[0].after_value["tables"] == 1


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_restated_balance_sheet_joined_across_pages():
    tables = extract_tables((RAW / "rhp.pdf").read_bytes(), [331, 332])
    [bs] = [t for t in tables if t.pages == [331, 332]]
    cells = {(c.row_label, c.col): c for c in bs.cells()}
    total = cells[("Total Equity and Liabilities", 1)]
    assert total.text == "7,828.65" and total.page_index == 332
    assert bs.columns[1][-1] == "June 30, 2026" or "June 30, 2026" in " ".join(bs.columns[1])
    assert bs.header_gaps                                   # "Consolidated" / "Standalone" label only some years
    ppe = cells[("Property, Plant and Equipment", 4)]
    assert ppe.text == "47.87" and ppe.note == "3"
    assert ppe.row_groups == ("ASSETS", "Non-Current Assets")
    assert cells[("Other Non-Current Assets", 1)].row_groups == ("ASSETS", "Non-Current Assets")
    assert cells[("Investments", 1)].row_groups == ("ASSETS", "Non-Current Assets", "Financial Assets")
    assert cells[("Other Equity - attributable to owners of the Company", 1)].row_groups == (
        "EQUITY AND LIABILITIES", "Equity")


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_cash_flow_missing_column_rule_recovered():
    [cf] = [t for t in extract_tables((RAW / "rhp.pdf").read_bytes(), [335, 336]) if t.pages == [335, 336]]
    pbt = {c.col: c.text for c in cf.cells() if c.row_label == "Net Profit Before Tax"}
    assert pbt[1] == "(237.48)" and pbt[2] == "699.59" and len(cf.columns) == 5
    cells = {(c.row_label, c.col): c for c in cf.cells()}
    ppe = cells[("Payments for purchase of property, plant and equipment", 1)]     # value printed a line lower
    assert ppe.text == "(8.63)" and ppe.row_groups == ("Cash flow from Investing Activities:",)
    assert cells[("Payments for purchase of intangible assets and capital work in progress", 1)].text == "(63.96)"
    assert cells[("Net Cash from Operating Activities (A)", 1)].text == "(146.83)"
    assert cells[("Net Cash from Operating Activities (A)", 1)].row_groups == ()


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_summary_table_spanning_header():
    tables = extract_tables((RAW / "rhp.pdf").read_bytes(), [91, 92])
    [summary] = [t for t in tables if t.pages == [91, 92]]
    assert summary.unit == "₹ million"
    assert summary.columns[3] == ("As at March 31,", "2025")
    assert {c.text for c in summary.cells() if c.row_label == "Total Equity and Liabilities" and c.col == 1} == {
        "7,828.65"}


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_new_statement_title_on_the_next_page_is_not_a_continuation():
    """Summary P&L (index 93) and summary cash flow (index 94) have the same columns; the cash flow's own title
    above its table keeps the two apart. The restated balance sheet repeats its title and is still joined."""
    tables = extract_tables((RAW / "rhp.pdf").read_bytes(), [93, 94])
    assert [t.pages for t in tables] == [[93], [94]]
    assert "cash flows" in tables[1].text_above.lower()
    assert not any(r.label == "Finance costs" for r in tables[0].rows)        # the cash flow adjustment line


@pytest.mark.parametrize("text, unit", [
    ("(₹ in million)", "₹ million"),
    ("(₹ million, unless otherwise stated)", "₹ million"),
    ("(in ₹ lakhs)", "₹ lakh"),
    ("₹ 700 per share", None),
])
def test_unit_note_forms(text, unit):
    assert find_unit(text) == unit


def test_stacked_header_lines_never_merge_backwards():
    """Page 408 of the Tonbo RHP: "2024" ends a header line at x 506 and "2026*", a line lower in the first column,
    starts at x 310; a word starting left of the phrase end begins a new phrase."""
    words = [(478, 359, 504, 369, "March"), (506, 359, 517, 369, "31,"), (488, 369, 506, 379, "2024"),
             (310, 373.5, 331, 383.5, "2026*")]
    assert [p[3] for p in _phrases(words)] == ["March 31,", "2024", "2026*"]


def test_a_raised_footnote_mark_stays_on_its_line():
    """Ujin Pharma, page 460: "Return on capital employed(7)" with the raised mark lifting the box of its word, and
    the unit printed on the label's first line, the figures on its second."""
    from app.pipeline.s2_parse.tables import Row, _text, merge_wrapped

    label = [(80, 100.0, 105, 110, "Return"), (107, 100.0, 117, 110, "on"), (119, 100.0, 145, 110, "capital"),
             (147, 98.2, 190, 109.4, "employed(7)")]
    assert _text(label) == "Return on capital employed(7)"
    rows = [Row(page_index=0, label="Return on", indent=80.0, cells=["%", "", ""], boxes=[(200, 1, 210, 9), None, None]),
            Row(page_index=0, label="capital employed(7)", indent=80.0, cells=["", "8.98", "19.05"],
                boxes=[None, (220, 1, 240, 9), (250, 1, 270, 9)])]
    [row] = merge_wrapped(rows)
    assert row.label == "Return on capital employed(7)" and row.cells == ["%", "8.98", "19.05"]
    assert row.boxes == [(200, 1, 210, 9), (220, 1, 240, 9), (250, 1, 270, 9)]


def test_a_total_without_words_above_the_next_heading_is_a_row_of_its_own():
    """Molbio p296: the figures stand above the words "Current liabilities" in one grid row."""
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"], ["Borrowings", "2,000.00", "1,000.00"],
               ["Provisions", "822.89", "500.00"], ["\nCurrent liabilities", "2,822.89\n", "1,500.00\n"],
               ["Borrowings", "7.00", "8.00"]])
    assert read(t)[2:4] == [("", ["2,822.89", "1,500.00"]), ("Current liabilities", ["", ""])]
    # words that name no heading keep the figures printed beside or above them
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"], ["Provisions", "822.89", "500.00"],
               ["\nOther payables", "2,822.89\n", "1,500.00\n"], ["Borrowings", "7.00", "8.00"]])
    assert ("Other payables", ["2,822.89", "1,500.00"]) in read(t)


def test_headings_of_a_header_an_inferred_edge_cuts_go_to_the_columns_in_order():
    """Encube p337, at its printed positions: FY26's and FY25's headings stand in a drawn column of their own, left of
    their figures, and the edge inferred between the last two columns' figures cuts the last heading."""
    def words_at(y, *placed):
        return [(x, y, x + w, y + 7, text) for x, w, text in placed]

    days = ((262, "30th"), (330, "30th"), (404, "31st"), (473, "31st"), (541, "31st"))
    header = words_at(80, *[(x, 10, day) for x, day in days],
                      *[(x, 16, month) for x, month in ((274, "September"), (342, "September"), (414, "March"), (483, "March"),
                                                        (551, "March"))]) + \
        words_at(88, *[(x, 10, year) for x, year in ((274, "2026"), (342, "2025"), (411, "2026"), (479, "2025"), (548, "2024"))])
    body, bands = [], [(79, 86), (86, 94)]
    for n, label in enumerate(("Depreciation", "Amortisation", "Interest", "Provisions")):
        y = 95 + 8 * n
        body += words_at(y, (33, 40, label), *[(right - 14, 14, text) for right, text in (
            (310, "403"), (379, "356"), (447, "722"), (516, "649"), (584, "505"))])
        bands.append((y - 1, y + 7))
    t = build_table(bands, [25, 242, 321, 392, 431, 461, 500, 586], header + body, page_index=0, table_no=0,
                    bbox=(25, 79, 586, 128), bold=[])
    held = [h for c, h in enumerate(t.columns) if c and any(r.cells[c - 1] for r in t.rows)]
    assert held == [("30th September", "2026"), ("30th September", "2025"), ("31st March", "2026"), ("31st March", "2025"),
                    ("31st March", "2024")]


def test_a_unit_note_that_runs_across_the_cells_belongs_to_the_header():
    """Gaja p72 prints "(All amounts are in ₹ million, except share data)" over two lines across three columns."""
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"],
               ["", "(All amounts are\nexcept share data", "in ₹ million,\nand as stated)"],
               ["Total income", "10.00", "20.00"]])
    assert t.unit == "₹ million" and t.header_rows == 2 and read(t) == [("Total income", ["10.00", "20.00"])]
    assert t.columns[1:] == [("March 31, 2026",), ("March 31, 2025",)]


def test_a_word_a_narrow_heading_broke_is_made_whole():
    assert _made_whole("Fiscal 2026 (Consolidat ed)") == "Fiscal 2026 (Consolidated)"
    assert _made_whole("(Standalo ne)") == "(Standalone)" and _made_whole("Total of") == "Total of"


@pytest.mark.parametrize("again, joined", [(("As at Fiscal 2026",), True), (("As at Fiscal 2025",), False)])
def test_a_repeated_heading_may_be_shorter(again, joined):
    """Sunshine Pictures heads the first page "As At Fiscal 2026 Standalone" and the next "As At Fiscal 2026"."""
    def page(i, heading, label):
        t = built([["Particulars", "March 31, 2026"], [label, "1,000.00"]], (0, 200, 280))
        t.columns, t.page_index, t.pages, t.last_on_page = [("Particulars",), heading], i, [i], True
        for r in t.rows:
            r.page_index = i
        return t

    tables = join_continued([page(4, ("As At Fiscal 2026", "Standalone"), "Inventories"), page(5, again, "Trade receivables")])
    assert [t.pages for t in tables] == ([[4, 5]] if joined else [[4], [5]])


@pytest.mark.parametrize("title, kept", [("CAPITALISATION STATEMENT", True), ("Example Limited", False)])
def test_a_statement_named_at_the_very_top_of_the_page_is_no_running_header(title, kept):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 30), title, fontname="hebo", fontsize=8)
    page.insert_text((60, 80), "derived from our Restated Consolidated Financial Information", fontsize=8)
    draw_table(page, [["Particulars", "Pre-Issue as at", "Adjusted", ""], ["Total borrowings", "3,714.02", "1.00", "2.00"]],
               bold_rows={0})
    [table] = page_tables(doc[0], 0)
    assert (title in table.text_above) is kept and "derived from" in table.text_above


@pytest.mark.parametrize("text, unit", [
    ("(All amounts in Indian Rupees (₹) millions, unless otherwise stated)", "₹ million"),
    ("(₹ (in million))", "₹ million"),
    ("(₹ in lakhs, except where stated otherwise)", "₹ lakh"),
])
def test_unit_notes_that_name_the_currency_twice_or_carry_an_exception(text, unit):
    assert find_unit(text) == unit


def test_numbers_with_a_few_labels_run_into_them_belong_to_the_labels():
    """KSH International numbers its lines in a column of their own, and "I Revenue" runs into it."""
    t = built(
        [
            ["", "Particulars", "March 31, 2026", "March 31, 2025"],
            ["I", "Revenue from operations", "10.00", "20.00"],
            ["II", "Other income", "1.00", "2.00"],
            ["III Total", "income", "11.00", "22.00"],
            ["IV", "Expenses", "", ""],
            ["VII Total", "expenses", "9.00", "12.00"],
            ["VI", "Profit before tax", "2.00", "10.00"],
        ],
        (0, 36.5, 220, 300, 380),
    )
    assert t.columns[1:] == [("March 31, 2026",), ("March 31, 2025",)]
    assert [r.label for r in t.rows if any(r.cells)][2] == "III Total income"


def test_figures_beside_the_first_line_of_a_label_keep_its_next_lines():
    """Rubicon sets the figures beside the first line of a wrapped label; the lines that go on belong to it."""
    t = built([["Particulars", "March 31, 2026", "March 31, 2025"], ["Total income", "10.00", "20.00"],
               ["Net cash flow used in operating\nactivities (A)", "39.46", "28.10"], ["Purchase of plant", "4.00", "5.00"]])
    assert ("Net cash flow used in operating activities (A)", ["39.46", "28.10"]) in read(t)


def test_a_bracket_that_closes_on_the_next_line_goes_back_to_the_line_it_opened_on():
    rows = merge_wrapped([row("Restated profit used in calculating diluted EPS (Rs.", "855.79"),
                          row("In Mn) Weighted average number of equity shares", "53,539,880"),
                          row("(a) Inventories", "4"), row("b) Trade receivables", "5")])
    assert [r.label for r in rows] == ["Restated profit used in calculating diluted EPS (Rs. In Mn)",
                                       "Weighted average number of equity shares", "(a) Inventories", "b) Trade receivables"]


def test_a_unit_note_across_the_dates_is_no_part_of_any_columns_heading():
    """Euro Pratik prints "(₹ million, except where stated otherwise)" as a line of its own under the dates, across them."""
    t = built([["Particulars", "For the year ended,", "For the year ended,", "For the year ended,"],
               ["", "March 31, 2025\n(₹ million,", "March 31, 2024\nexcept where stated", "March 31, 2023\notherwise)"],
               ["Net profit before tax", "993.68", "850.36", "801.49"]], (0, 200, 290, 380, 470))
    assert t.unit == "₹ million" and t.columns[1:] == [("For the year ended,", f"March 31, {y}") for y in (2025, 2024, 2023)]
    assert read(t) == [("Net profit before tax", ["993.68", "850.36", "801.49"])]


def test_a_page_title_inside_the_frame_above_a_row_of_dates_with_no_particulars():
    """KSH International's frame starts at the page's running title, cut up into the columns under it."""
    t = built([["", "Example International", "Limited Annexure I", "Restated Statement of Cash Flows"],
               ["", "Note no.", "As at March 31, 2025", "As at March 31, 2024"], ["Inventories", "6", "2,110.19", "1,328.95"]],
              (0, 200, 300, 400, 560))
    assert t.header_rows == 2 and t.columns[1:] == [("Note no.",), ("As at March 31, 2025",), ("As at March 31, 2024",)]
    assert t.text_above == "Example International Limited Annexure I Restated Statement of Cash Flows"


def test_a_note_that_names_only_the_currency_above_the_headings():
    """WeWork prints "(in ₹, unless otherwise stated)" in the frame's first row, over the last two columns."""
    t = built(
        [
            ["", "", "(in ₹, unless", "otherwise stated)"],
            ["Particulars", "As at March 31,", "As at March 31,", "As at March 31,"],
            ["", "2025", "2024^", "2023"],
            ["Net worth (₹ million)", "1,996.98", "(4,374.53)", "(2,921.11)"],
        ],
        (0, 200, 300, 400, 500),
    )
    assert t.columns[1:] == [("As at March 31,", "2025"), ("As at March 31,", "2024^"), ("As at March 31,", "2023")]
    assert read(t) == [("Net worth (₹ million)", ["1,996.98", "(4,374.53)", "(2,921.11)"])]


def test_headings_that_run_together_are_cut_where_the_next_one_starts():
    """Park Medi: "For the period ended For the year ended" in one merged cell, each over its own column."""
    t = built([["Particulars", "For the period ended", "For the year ended", "For the year ended"],
               ["", "June 30, 2025", "March 31, 2025", "March 31, 2024"], ["Total income", "10.00", "20.00", "30.00"]],
              (0, 200, 282, 356, 430), cells=[(200, 0, 430, 14)])
    assert t.columns[1:] == [("For the period ended", "June 30, 2025"), ("For the year ended", "March 31, 2025"),
                             ("For the year ended", "March 31, 2024")]


def test_a_figure_that_runs_over_its_column_is_one_figure_again():
    """Afcons prints "1,32,674.9" above "5"; two figures on two lines stay two."""
    lines = [["Particulars", "March 31, 2024", "March 31, 2023"], ["Revenue", "1,32,674.9\n5", "1,26,373.8\n2"],
             *[[f"Line {k}", "10.25", "20.50"] for k in range(4)]]
    assert read(built(lines, (0, 200, 280, 360)))[0] == ("Revenue", ["1,32,674.95", "1,26,373.82"])
    whole = [lines[0], ["Revenue\nOther income", "1,32,674.95\n5.10", "1,26,373.82\n6.20"], *lines[2:]]
    assert read(built(whole, (0, 200, 280, 360)))[:2] == [("Revenue", ["1,32,674.95", "1,26,373.82"]),
                                                          ("Other income", ["5.10", "6.20"])]


def test_a_date_whose_year_stands_in_the_next_column_heads_that_column():
    """Carraro cuts "As at March 31, 2022" by a rule: the year alone stands over the figures."""
    t = built([["Particulars", "As at March 31,", "As at March 31,", "As at March 31,", ""], ["", "2024", "2023", "", "2022"],
               ["Inventories", "10.00", "15.00", "", "20.00"], ["Trade receivables", "30.00", "35.00", "", "40.00"]],
              (0, 200, 280, 360, 440, 520))
    assert [r.cells[-1] for r in t.rows] == ["20.00", "40.00"] and t.columns[-1] == ("As at March 31,", "2022")
