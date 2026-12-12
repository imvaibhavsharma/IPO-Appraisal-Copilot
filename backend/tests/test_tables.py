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
    _phrases,
    assign_groups,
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
