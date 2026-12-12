"""Method A table reader (s4_extract/table_reader.py): row labels, column periods and bases, refusals, real RHP."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract.period_basis import BasisStatement
from app.pipeline.s4_extract.table_reader import (
    column_period,
    load_row_labels,
    match_field,
    read_table,
    table_statement,
)

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
C, S = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE
LABELS = load_row_labels()
PL = {k: v for k, v in LABELS.labels.items() if LABELS.statement_of[k] == "profit_and_loss"}
STATEMENTS = [BasisStatement(date(2024, 3, 31), S, 342, "Fiscal 2024 is presented on a standalone basis"),
              BasisStatement(date(2025, 3, 31), C, 329, "audited consolidated financial statements ... 2025"),
              BasisStatement(date(2026, 3, 31), C, 329, "audited consolidated financial statements ... 2026")]


def row(label, *cells, page=5):
    return Row(page, label, 77.0, list(cells), [(10.0 * i, 1.0, 10.0 * i + 8, 9.0) for i in range(len(cells))])


def table(rows, *, unit="₹ million", title="Restated consolidated statement of profit and loss",
          columns=("For the year ended March 31, 2026", "For the year ended March 31, 2025",
                   "For the year ended March 31, 2024")):
    return Table(5, 0, [5], (0, 0, 1, 1), [("Particulars",), *[(c,) for c in columns]], 1, [], unit, [], rows,
                 text_above=title)


@pytest.mark.parametrize("label, key", [
    ("Revenue from Operations", "financial.revenue_from_operations"),
    ("-Revenue  from operations", "financial.revenue_from_operations"),
    ("Diluted earnings per share (face value of ₹ 2 each) (in ₹)", "financial.diluted_eps"),
    ("Diluted Earnings per share of Face Value of Rs. 2 each", "financial.diluted_eps"),
    ("Restated Profit / (Loss) for the period / year, net of tax", "financial.pat"),
    ("Total Comprehensive Income for the period", None),
    ("Revenue from operations growth", None),
])
def test_row_labels_match_exactly_or_before_a_bracket_never_across_words(label, key):
    assert match_field(label, PL, LABELS.suffixes) == key
    assert match_field("Total Equity and Liabilities", LABELS.labels, LABELS.suffixes) is None
    assert match_field("Total Equity", LABELS.labels, LABELS.suffixes) == "financial.total_equity"


@pytest.mark.parametrize("header, label, months", [
    (("For the year ended March 31,", "2026"), "FY26", 12),
    (("Consolidated", "For the year", "ended", "March 31, 2026"), "FY26", 12),
    (("For the three", "months ended", "June 30, 2026"), "3M ended 30-Jun-2026", 3),
    (("For the period", "ended June 30,", "2026"), "3M ended 30-Jun-2026", 3),    # length counted from 1 April
    (("Standalone", "As at", "March 31, 2024"), "As at 31-Mar-2024", None),
    (("Fiscal 2025",), "FY25", 12),
    (("For the year ended March 31,", "2026 2025"), None, None),                 # two columns run together
    (("Particulars",), None, None),
])
def test_column_period_from_the_header_phrase(header, label, months):
    p = column_period(header)
    assert (p.label if p else None) == label
    if p is not None:
        assert p.months == months


def test_statement_from_title_else_marker_rows():
    assert table_statement(table([]), LABELS) == "profit_and_loss"
    cash = table([row("Cash flow from operating activities"), row("Finance costs", "10")], title="")
    assert table_statement(cash, LABELS) == "cash_flow"
    assert table_statement(table([row("Finance costs", "10")], title=""), LABELS) is None


def test_reads_values_into_base_units_with_period_basis_page_and_box():
    t = table([row("Revenue from Operations", "3,626.48", "4,690.80", "4,281.89"),
               row("Exceptional items", "-", "7.76", "NA"),
               row("Diluted earnings per share (in ₹)", "8.88", "12.70", "13.63"),
               row("Other expenses", "309.24", "809.70", "828.80")])
    res = read_table(t, STATEMENTS)
    assert not res.issues
    got = {(c.field_name, c.period.label): c for c in res.candidates}
    rev = got[("financial.revenue_from_operations", "FY25")]
    assert (rev.value, rev.raw_text, rev.unit_as_printed, rev.base_unit) == (D("4690800000"), "4,690.80", "₹ million",
                                                                              "INR")
    assert rev.basis == C and rev.basis_pages == (329,) and rev.page_index == 5 and rev.bbox == (10.0, 1, 18, 9)
    assert rev.header_path == ("Revenue from Operations", "For the year ended March 31, 2025")
    assert got[("financial.revenue_from_operations", "FY24")].basis == S
    assert got[("financial.exceptional_items", "FY26")].value == 0                 # a dash is nil, as printed
    assert ("financial.exceptional_items", "FY24") not in got                       # NA gives nothing, never zero
    eps = got[("financial.diluted_eps", "FY24")]
    assert (eps.value, eps.base_unit, eps.unit_as_printed) == (D("13.63"), "INR_per_share", "₹")
    assert not [k for k in got if k[0] == "financial.other_expenses"]


def test_refusals_are_issues_never_guesses():
    merged = table([row("Revenue from Operations", "3,626.48 4,690.80", "4,281.89")],
                   columns=("For the year ended March 31, 2026 2025", "For the year ended March 31, 2024"))
    res = read_table(merged, STATEMENTS)
    assert [c.period.label for c in res.candidates] == ["FY24"]
    assert "no single period" in res.issues[0].reason and res.issues[0].raw_text == "3,626.48 4,690.80"
    two_numbers = read_table(table([row("Revenue from Operations", "3,626.48 4,690.80", "1", "2")]), STATEMENTS)
    assert "not one number" in two_numbers.issues[0].reason
    no_unit = read_table(table([row("Revenue from Operations", "1", "2", "3")], unit=None), STATEMENTS)
    assert not no_unit.candidates and all("no currency unit" in i.reason for i in no_unit.issues)
    unknown = read_table(table([row("Revenue from Operations", "1", "2", "3")],
                               columns=("For the year ended March 31, 2023",) * 3), STATEMENTS)
    assert not unknown.candidates and "basis of FY23 unknown" in unknown.issues[0].reason
    untitled = read_table(table([row("Finance costs", "1", "2", "3")], title=""), STATEMENTS)
    assert not untitled.candidates and "statement" in untitled.issues[0].reason


def test_a_cash_flow_adjustment_is_not_the_profit_and_loss_line():
    cash = table([row("Cash flow from operating activities"), row("Finance costs", "43.66", "125.61", "53.96"),
                  row("Net Cash from Operating Activities (A)", "(632.16)", "(1,361.19)", "783.33")],
                 title="Summary of restated consolidated statement of cash flows")
    res = read_table(cash, STATEMENTS)
    assert {c.field_name for c in res.candidates} == {"financial.cfo"}
    assert [c.value for c in res.candidates][0] == D("-632160000")


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_summary_statements_match_the_gold_set_with_boxes():
    import pymupdf

    from app.pipeline.s2_parse.tables import extract_tables
    from app.pipeline.s4_extract.period_basis import find_basis_statements
    from app.pipeline.s4_extract.table_reader import read_tables

    data = (RAW / "rhp.pdf").read_bytes()
    with pymupdf.open(stream=data) as doc:
        statements = find_basis_statements((i, p.get_text()) for i, p in enumerate(doc))
    gold = yaml.safe_load((REPO / "data" / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))["financials"]
    labels = {"3M Jun-2026": "3M ended 30-Jun-2026"}
    for pages in (range(90, 96), range(331, 337)):            # summary and full restated statements agree
        res = read_tables(extract_tables(data, pages), statements)
        got = {(c.field_name, c.period.label): c for c in res.candidates}
        assert len(got) == len(res.candidates)                 # one candidate per field and period
        for key in ("financial.revenue_from_operations", "financial.pat", "financial.diluted_eps"):
            for period, v in gold[key]["values"].items():
                c = got[(key, labels.get(period, period))]
                assert c.value == D(v["expected"]) and c.raw_text == v["printed"], (key, period)
                assert c.basis.value.lower() == gold["basis_by_period"][period], (key, period)
                if pages.start == 90:
                    assert c.page_index == gold["source"]["pdf_page_index"]
                    assert all(abs(a - b) < 0.5 for a, b in zip(c.bbox, v["bbox"], strict=True)), (key, period)
        assert got[("financial.finance_cost", "FY25")].value == D("177420000")     # the P&L line, not cash flow


def test_store_candidates_cites_the_page_once_per_cell_and_audits(session, tmp_path):
    import pymupdf
    from sqlalchemy import select

    from app.core.storage import LocalStorage
    from app.models.audit_event import AuditEvent
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.models.field_candidate import FieldCandidate
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document
    from app.pipeline.s4_extract.table_reader import store_candidates

    store = LocalStorage(tmp_path / "storage")
    pdf = pymupdf.open()
    for _ in range(6):
        pdf.new_page(width=595, height=842).insert_text((72, 100), "Restated statement", fontname="helv")
    case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="user:analyst")
    session.add(case)
    doc = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    parse_document(session, store, doc)
    res = read_table(table([row("Revenue from Operations", "3,626.48", "4,690.80", "4,281.89 1.00")]), STATEMENTS)
    added = store_candidates(session, case.id, doc, res)
    assert len(added) == 2 and len(res.issues) == 1
    fy25 = next(c for c in added if c.period_label == "FY25")
    assert fy25.value == D("4690800000") and fy25.method.value == "Parser" and fy25.page_index == 5
    assert fy25.reporting_basis == C and fy25.bbox == [10.0, 1.0, 18.0, 9.0] and fy25.unit_as_printed == "₹ million"
    assert store_candidates(session, case.id, doc, res) == []                    # re-run inserts nothing
    assert len(session.scalars(select(FieldCandidate)).all()) == 2
    events = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.table_fields_read")).all()
    assert events[0].after_value["candidates"] == 2 and events[0].after_value["issues"][0]["raw_text"] == "4,281.89 1.00"
