"""Method A table reader (s4_extract/table_reader.py): row labels, column periods and bases, refusals, real RHP."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract import table_reader
from app.pipeline.s4_extract.period_basis import BasisStatement
from app.pipeline.s4_extract.table_reader import (
    another_company,
    column_period,
    column_periods,
    load_row_labels,
    match_field,
    ranked_fields,
    read_table,
    read_tables,
    table_statement,
    title_kind,
)

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
C, S = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE
LABELS = load_row_labels()
PL = {k: v for k, v in LABELS.labels.items() if "profit_and_loss" in LABELS.statement_of[k]}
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
    (("As at March", "31, 2026"), "As at 31-Mar-2026", None), (("As at", "31-Mar-26"), "As at 31-Mar-2026", None),
    (("3 months ended", "30-Jun-26"), "3M ended 30-Jun-2026", 3), (("F.Y. 2025-2026",), "FY26", 12),
    (("As at March 31, 2026", "(Restated)"), "As at 31-Mar-2026", None),
    (("2025-26",), "FY26", 12), (("2025-27",), None, None),                     # how a fiscal year is written (Transrail)
    (("Mar-26",), None, None),                                                  # no word says what it is: not guessed
    (("As at and for the Fiscal ended", "March 31, 2026"), "FY26", 12),
    (("As at and for the", "three months ended June 30, 2026*"), "3M ended 30-Jun-2026", 3),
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


@pytest.mark.parametrize("profit, other, total, owners", [
    ("Restated profit for the year attributable to:", "Other comprehensive income attributable to:",
     "Total comprehensive income attributable to:", "- Owners of the Parent"),
    ("Restated Profit/(Loss)for the period/ year attributable to:", "Restated Other Comprehensive Income attributable to:",
     "XII Restated Total Comprehensive Income/(Loss) for the period/year attributable to:", "Owners of the Company"),
    ("Net Profit attribute to :", "Other Comprehensive income/(loss) attribute to:", "Total Comprehensive income attribute to:",
     "Owners of parent"),
    ("Restated Income / (loss) attributable to:", "Restated Other Comprehensive Income/(loss) attributable to:",
     "Restated Total Comprehensive Income/(loss) attributable to:", "(i) Owner of the Parent Company"),
])
def test_the_owners_profit_is_the_line_below_the_profits_own_heading(profit, other, total, owners):
    figures = {profit: ("12.00", "11.00", "10.00"), other: ("-0.20", "-0.10", "-0.30"), total: ("11.80", "10.90", "9.70")}
    top = [row("Revenue from operations", "900.00", "800.00", "700.00"), row("Total income", "910.00", "810.00", "705.00")]
    headed = [r for head, cells in figures.items()
              for r in (row(head, "", "", ""), row(owners, *cells), row("Non-controlling interests", "1.00", "1.00", "1.00"))]
    run_on = [r for head, cells in figures.items()                  # Nityas: the first item stands on the heading's line
              for r in (row(f"{head.rstrip(' :')} (1) Owners", *cells), row("(2) Non-Controlling Interest", "1.00", "1", "1"))]
    for rows in (headed, run_on):
        res = read_table(table(top + rows), STATEMENTS)
        got = [(c.period.label, c.raw_text) for c in res.candidates if c.field_name == "financial.pat_attributable_to_owners"]
        assert got == [("FY26", "12.00"), ("FY25", "11.00"), ("FY24", "10.00")]


@pytest.mark.parametrize("heads, owners", [
    # Atomberg: "Attributable to:" stands on a line of its own; Krishna Buildspace prints no such words at all
    ([("Restated Profit/(Loss) for the period/year", "Attributable to:"),
      ("Restated Other comprehensive loss for the period / year", "Attributable to:")], "Owners of the holding company"),
    ([("Profit for the period / year",), ("Other comprehensive income",), ("Total comprehensive income",)],
     "(a) Owners of the parent"),
    ([("Profit for the year attributable to:",), ("Something else attributable to:",)], "Owners of the Company")])
def test_the_owners_heading_over_two_lines_or_with_fewer_words(heads, owners):
    rows = [row("Revenue from operations", "900.00", "800.00", "700.00"), row("Profit after tax", "13.00", "12.00", "11.00")]
    for n, lines in enumerate(heads):
        rows += [row(head, "", "", "") for head in lines]
        rows += [row(owners, f"{12 - n}.00", f"{11 - n}.00", f"{10 - n}.00"), row("(b) Non controlling Interests", "1", "1", "1")]
    got = [(c.period.label, c.raw_text) for c in read_table(table(rows), STATEMENTS).candidates
           if c.field_name == "financial.pat_attributable_to_owners"]
    assert got == [("FY26", "12.00"), ("FY25", "11.00"), ("FY24", "10.00")]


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


def test_bare_years_under_a_fiscal_banner_only_when_consecutive():
    """Page 431 of the Tonbo RHP: "Fiscal" is printed once over 2026 | 2025 | 2024."""
    cols = [("Particulars",), (), ("Three months ended June 30,", "2026"),
            ("2026", "(₹ million, unless otherwise stated)"), ("Fiscal", "2025"), ("2024",)]
    got = {c: p.label if p else None for c, p in column_periods(cols).items()}
    assert got == {1: None, 2: "3M ended 30-Jun-2026", 3: "FY26", 4: "FY25", 5: "FY24"}
    odd = [("Particulars",), ("Three months ended June 30,",), ("2025",), ("Fiscal", "2026"), ("2025",)]
    got = {c: p.label if p else None for c, p in column_periods(odd).items()}
    assert got == {1: None, 2: None, 3: "FY26", 4: None}       # 2025 | 2026 | 2025 is not a fiscal run
    assert column_periods([("Particulars",), ("2026",), ("2025",)]) == {1: None, 2: None}   # no banner


def test_a_year_between_two_banners_is_the_period_no_other_column_prints():
    cols = [("KPIs",), ("Three months ended June 30, 2026",), ("Three months ended June 30, 2025",), ("2026",), ("Fiscal 2025",),
            ("2024",)]
    got = {c: p.label if p else None for c, p in column_periods(cols).items()}
    assert got == {1: "3M ended 30-Jun-2026", 2: "3M ended 30-Jun-2025", 3: "FY26", 4: "FY25", 5: "FY24"}
    open_ = [("KPIs",), ("Three months ended June 30, 2025",), ("2026",), ("Fiscal 2025",), ("2024",)]
    got = {c: p.label if p else None for c, p in column_periods(open_).items()}
    assert got == {1: "3M ended 30-Jun-2025", 2: None, 3: "FY25", 4: "FY24"}       # it could be either: not read


def test_a_statement_headed_as_at_a_date_is_the_period_ending_then():
    """A year's revenue has no single day: "As at March 31, 2025" over a profit and loss account is Fiscal 2025."""
    t = table([row("Revenue from Operations", "3,626.48", "4,690.80", "4,281.89")],
              columns=("2026", "As at March 31, 2025", "2024"))
    res = read_table(t, STATEMENTS)
    assert not res.issues and {c.period.label: c.value for c in res.candidates} == {
        "FY26": D("3626480000"), "FY25": D("4690800000"), "FY24": D("4281890000")}
    assert all("headed as at" in " ".join(c.notes) for c in res.candidates)
    sheet = table([row("Total Equity", "10", "20", "30")], title="Restated consolidated statement of assets and liabilities",
                  columns=("2026", "As at March 31, 2025", "2024"))
    assert {c.period.label for c in read_table(sheet, STATEMENTS).candidates} == {
        "As at 31-Mar-2026", "As at 31-Mar-2025", "As at 31-Mar-2024"}


@pytest.mark.parametrize("line, name", [
    ("For Example Breweries Limited", "Example Breweries"),
    ("Sample Peer (India) Limited", "Sample Peer (India)"),
    ("M/s Altra Agro Private Limited (formerly known as Altra Foods)", "Altra Agro"),
    ("ALTRA AGRO LIMITED", "ALTRA AGRO"),
    ("Our Foods Limited", None),                                               # the issuer itself
    ("National Securities Depository Ltd (NSDL). Our Company acquired the membership", None),       # running text
    ("The Company acquired the assets of Altra Agro Limited (AAL) from the Industrial Finance", None),
    ("objection certificates from the Promoter and Altra Park Limited (“APL”)", None),
    ("MARKETS LIMITED, SECURITIES INDIA PRIVATE LIMITED AND WAM LIMITED", None),
    ("of Altra Coal Limited.", None),                                # "a subsidiary / of Coal India Limited." (Central Mine)
])
def test_only_a_line_that_is_a_company_name_heads_another_companys_table(line, name):
    assert another_company(f"Restated statement of profit and loss\n{line}", "Our Foods Limited") == name


def test_other_financial_information_reads_stock_lines_as_at_the_period_end():
    t = table([row("EBITDA (in ₹ million)", "1,046.18", "1,390.64"),
               row("Net Worth (in ₹ million)", "5,531.59", "4,901.38"),
               row("Return on Net Worth (%)", "9.75", "20.20")],
              title="The details of accounting ratios derived from our Restated Consolidated Financial Statements",
              columns=("As at and for the Fiscal ended March 31, 2026", "As at and for the Fiscal ended March 31, 2025"))
    res = read_table(t, STATEMENTS)
    assert not res.issues
    got = {(c.field_name, c.period.label): c.value for c in res.candidates}
    assert got == {("financial.ebitda", "FY26"): D("1046180000"), ("financial.ebitda", "FY25"): D("1390640000"),
                   ("financial.net_worth", "As at 31-Mar-2026"): D("5531590000"),
                   ("financial.net_worth", "As at 31-Mar-2025"): D("4901380000")}
    net_debt = table([row("Net Debt (V = (I + II) – (III + IV))", "774.31", "(237.89)"),
                      row("EBITDA (VI)", "1,046.18", "1,390.64")], title="")
    assert table_statement(net_debt, LABELS) == "other_financial_information"      # markers match like labels


@pytest.mark.parametrize("non_current, reads_current", [
    ("Non-current borrowings (including current maturity and interest accrued and due on borrowings)*", False),
    ("Long term borrowings (including current maturities of long-term debt) (A)", False),
    ("Non-current borrowings", True)])
def test_a_table_that_counts_maturities_as_non_current_does_not_give_the_current_borrowings(non_current, reads_current):
    """The balance sheet has the current maturities in the current borrowings, SEBI's capitalisation statement in the
    non-current ones: comparing the two would report a contradiction the document does not have."""
    t = table([row("Current borrowings*", "8.10", "[●]"), row(non_current, "19.50", "[●]"),
               row("Total Borrowings (A)", "27.60", "[●]")], title="Capitalisation Statement",
              columns=("Pre-Offer as at March 31, 2026", "As adjusted for the Offer"))
    got = {c.field_name: c.value for c in read_table(t, STATEMENTS, only=("other_financial_information",)).candidates}
    assert got["financial.total_borrowings"] == D("27600000")
    assert ("financial.current_borrowings" in got) is reads_current
    t.rows.insert(2, row("- Current maturities of non-current borrowings", "1.00", "[●]"))       # on a line of their own
    got = {c.field_name for c in read_table(t, STATEMENTS, only=("other_financial_information",)).candidates}
    assert "financial.current_borrowings" not in got


@pytest.mark.parametrize("small, others", [
    ("Total outstanding dues of micro, small and medium enterprises",
     "Total outstanding dues of Creditors other than micro, small and medium enterprises"),
    ("- total outstanding dues of MSME; and", "- total outstanding dues of creditors other than MSME"),
    ("iii) Trade payables total outstanding dues of 1) Micro enterprises and small enterprises",
     "2) Other than micro enterprises and small enterprises."),
    ("(iii) Trade Payables: Total outstanding dues of micro enterprises and small enterprises",
     "Total outstanding dues other than micro enterprises and small enterprises"),
    ("(A) total outstanding dues of micro and small enterprises; and",
     "(B) total outstanding dues of creditors other than micro and small enterprises.")])
def test_the_two_lines_of_trade_payables_however_they_are_worded(small, others):
    t = table([row("Total assets", "9,000.00"), row("Current liabilities"), row(small, "741.50"),
               row(others, "15,863.50"), row("Interest due to micro and small enterprises", "3.00"),
               row("Total equity and liabilities", "9,000.00")], columns=("As at March 31, 2026",),
              title="Restated consolidated statement of assets and liabilities")
    got = {c.field_name: c.value for c in read_table(t, STATEMENTS).candidates}
    assert got["financial.trade_payables_msme"] == D("741500000")
    assert got["financial.trade_payables_others"] == D("15863500000")


def test_the_same_dues_under_other_payables_are_not_trade_payables():
    """Some balance sheets print the micro and small enterprises line twice: below trade payables and other payables."""
    small, others = ("Total outstanding dues of micro enterprises and small enterprises",
                     "Total outstanding dues of creditors other than micro enterprises and small enterprises")
    t = table([row("Total assets", "9,000.00"), row("Current liabilities"), row("Trade payables"), row(small, "741.50"),
               row(others, "15,863.50"), row("Other payables"), row(small, "2.00"), row(others, "30.00"),
               row("Total equity and liabilities", "9,000.00")], columns=("As at March 31, 2026",),
              title="Restated consolidated statement of assets and liabilities")
    got = [(c.field_name, c.value) for c in read_table(t, STATEMENTS).candidates if "payables" in c.field_name]
    assert got == [("financial.trade_payables_msme", D("741500000")), ("financial.trade_payables_others", D("15863500000"))]


def test_a_unit_printed_on_the_row_beats_the_tables():
    t = table([row("Revenue from operations (₹ in crore)", "3,626.48"), row("Total income", "3,700.00")],
              columns=("For the year ended March 31, 2026",), unit="₹ million")
    got = {c.field_name: (c.value, c.unit_as_printed) for c in read_table(t, STATEMENTS).candidates}
    assert got["financial.revenue_from_operations"] == (D("36264800000"), "₹ crore")
    assert got["financial.total_income"] == (D("3700000000"), "₹ million")


PNL, BS, CF = "profit_and_loss", "balance_sheet", "cash_flow"
ONE_YEAR = ("For the year ended March 31, 2026",)
AT = ("As at March 31, 2026",)
BS_TITLE, CF_TITLE = "Restated consolidated statement of assets and liabilities", "Restated consolidated statement of cash flows"


@pytest.mark.parametrize("label, statement, keys", [
    ("(a) Revenue from operations (I)", PNL, {"revenue_from_operations": 0}),
    ("I. I Revenue from operations", PNL, {"revenue_from_operations": 0}),
    ("VII. Restated loss before tax (V-VI)", PNL, {"pbt": 0}),
    ("Profit before tax and after exceptional items", PNL, {"pbt": 1}),                 # read where no plainer line is printed
    ("Profit before exceptional items and tax", PNL, {}),
    ("Restated Profit/(Loss)for the period/year (IX = VII-VIII)", PNL, {"pat": 0}),
    ("Profit for the year from continuing operations", PNL, {"pat": 3}),
    ("Total comprehensive income attributable to owners of the Company", PNL, {}),
    ("Add/(Less): Share of loss of associates and joint ventures (net of tax)", PNL, {"share_of_associates": 0}),
    ("Net profit/(loss) after tax attributable to equity shareholders of the parent", PNL, {"pat_attributable_to_owners": 0}),
    ("Total assets (A) = (i)+(ii)", BS, {"total_assets": 0}),
    ("Total equity (excluding non-controlling interests)", BS, {}),
    ("Net cash (used in)/generated from operating activities (A)", CF, {"cfo": 0}),
    ("Cash generated from operations", CF, {}),
    ("Net (decrease)/increase in cash and cash equivalents (A+B+C)", CF, {"net_cash_flow": 0}),
    ("Cash and cash equivalents as at the end of the financial year", CF, {"cash_closing": 0}),
    ("Net cashflows generated from operating activities (A)", CF, {"cfo": 0}),
    ("Net Cash inflow from/ (outflow) from Operating activities (A)", CF, {"cfo": 0}),
    ("Net cash flow from operating activities before tax", CF, {}),
    ("Effect of exchange rate changes on cash and cash equivalents", CF, {"cash_fx_difference": 0}),
    ("Effect of exchange rate changes on cash and cash equivalents Cash and Cash Equivalents at the beginning of the period",
     CF, {"cash_opening": 0}),                                             # the line without figures runs into the next one
    ("Net increase / (decrease) in cash and cash", CF, {"net_cash_flow": 0}),                # cut off by the end of the page
    ("Net Cash flow generated during the Year", CF, {"net_cash_flow": 0}),
    ("III. Total Incomes (I+II)", PNL, {"total_income": 0}),
    ("Less: Exceptional items", PNL, {"exceptional_items": 0}),
    ("i) Basic profit/(loss) per equity share attributable to owners of the Holding Company [In INR]", PNL, {"basic_eps": 0}),
    ("ii) Diluted profit/(loss) per equity share attributable to owners of the Holding Company", PNL, {"diluted_eps": 0}),
    ("Basic earnings per share attributable to non-controlling interests", PNL, {}),
    ("(c) Non controlling interest", BS, {"non_controlling_interests": 0}),
    ("Total outstanding dues of creditors others than micro enterprises and small enterprises", BS,
     {"trade_payables_others": 0}),
    ("C Profit Before Tax", "profit_and_loss", {"pbt": 0}), ("IX Other income", "profit_and_loss", {"other_income": 0}),
    ("Net profit for the year before tax", "profit_and_loss", {"pbt": 0}),
    ("EBITDA (Pre R&D)", "other_financial_information", {}),                 # before a cost: another figure
    ("Exceptional items (pre-tax)", "profit_and_loss", {"exceptional_items": 0}),
    ("Exceptional item - expense/ (income)", "profit_and_loss", {"exceptional_items": 0}),
    ("Profit before exceptional items", "profit_and_loss", {}),
    ("Profit /(Loss) on account of consolidation of Joint Venture", "profit_and_loss", {"share_of_associates": 0}),
    ("Earnings per Equity Shares of par value of ₹ 5/- each Basic and diluted (in ₹ )", "profit_and_loss",
     {"basic_eps": 0, "diluted_eps": 0}),
    ("Cash and cash equivalents (opening)", "cash_flow", {"cash_opening": 0}),
    ("Cash and cash equivalents (closing)", "cash_flow", {"cash_closing": 0}),
    ("Net cash and cash equivalents at the beginning of the year", "cash_flow", {"cash_opening": 0}),
    ("Debt / Total borrowing(5)", "other_financial_information", {"total_borrowings": 0}),
])
def test_a_label_is_known_by_its_words_not_by_its_numbering_or_formula(label, statement, keys):
    assert ranked_fields(label, LABELS, statement) == {f"financial.{k}": n for k, n in keys.items()}


def values(t, **kw):
    return {c.field_name.removeprefix("financial."): c.value for c in read_table(t, STATEMENTS, **kw).candidates}


def reasons(t, **kw):
    return [i.reason for i in read_table(t, STATEMENTS, **kw).issues]


def test_the_same_words_in_two_places_are_told_apart_by_the_heading_above():
    t = table([row("Non-current assets"), row("(a) Trade receivables", "7"),
               row("Current assets"), row("(a) Trade receivables", "50"),
               row("Total assets", "900"), row("Non-current liabilities"), row("(a) Borrowings", "20"),
               row("(b) Trade payables", "4"), row("Total non-current liabilities", "30"),
               row("(c) Borrowings", "999"),                              # below the total that closes its heading: nobody's
               row("Current liabilities"), row("(a) Borrowings", "11"), row("(b) Trade payables", "40"),
               row("Total equity and liabilities", "900")], title=BS_TITLE, columns=AT)
    assert values(t) == {"trade_receivables": D("50000000"), "total_assets": D("900000000"),
                         "non_current_borrowings": D("20000000"), "total_non_current_liabilities": D("30000000"),
                         "current_borrowings": D("11000000"), "trade_payables": D("40000000")}


def test_a_balance_sheet_that_says_only_total_is_read_where_both_sides_agree():
    def sheet(assets, claims):
        return values(table([row("Assets"), row("Inventories", "60"), row("Total", assets), row("Equity and liabilities"),
                             row("Equity share capital", "10"), row("Total", claims)], title=BS_TITLE, columns=AT))
    assert sheet("965.39", "965.38")["total_assets"] == D("965390000")             # the last digit is rounding
    assert "total_assets" not in sheet("965.39", "985.38")


def test_the_cash_flow_statements_closing_lines():
    t = table([row("Net cash generated from operating activities (A)", "30"),
               row("Net cash used in financing activities (C)", "(5)"),
               row("Net increase in cash and cash equivalents (A+B+C)", "10"),
               row("Translation adjustment", "2"),                        # freely worded, known by its place
               row("Net increase in cash and cash equivalents", "12"),     # after that adjustment: the one above is read
               row("Cash and cash equivalents at the beginning of the year", "8"),
               row("Cash and cash equivalents at the end of the year"),
               row("Cash on hand", "1"), row("Balances with banks", "19"),
               row("Total cash and cash equivalents", "20"),
               row("For and on behalf of the Board of Directors"),
               row("Cash and cash equivalents at the end of the year", "77")],    # below the signatures: no part of it
              title=CF_TITLE, columns=ONE_YEAR)
    assert values(t) == {k: D(v) * 10**6 for k, v in {
        "cfo": "30", "net_cash_flow": "10", "cash_fx_difference": "2", "cash_opening": "8", "cash_closing": "20"}.items()}
    # parts that do not add up to the line below them are no total of the heading
    t.rows[8] = row("Balances with banks", "12")
    assert "cash_closing" not in values(t)


def test_a_subtotal_without_words_is_read_only_where_it_adds_up_its_section():
    """Gujarat Victory prints figures alone below the last line of each side of its liabilities."""
    def balance_sheet(non_current, current, *more):
        return table([row("Equity share capital", "674.48"), row("Other equity", "845.55"), row("", "1,520.03"),
                      row("Non-Current Liabilities", ""), row("(i) Borrowings", "6.26"), row("(b) Provisions", "1.67"),
                      row("(c) Deferred Tax Liabilities (Net)", "14.85"), row("(d) Other", "-"), row("", non_current),
                      row("Current Liabilities", ""), row("(i) Borrowings", "387.66"), row("(b) Provisions", "7.57"),
                      row("", current), *more, row("Total equity and liabilities", "1,938.04")], title=BS_TITLE, columns=AT)
    got = values(balance_sheet("22.78", "395.23"))
    assert got["total_non_current_liabilities"] == D("22.78") * 10**6 and got["total_current_liabilities"] == D("395.23") * 10**6
    got = values(balance_sheet("22.87", "395.23", row("Total current liabilities", "395.24")))
    assert "total_non_current_liabilities" not in got and got["total_current_liabilities"] == D("395.24") * 10**6


def test_an_operating_adjustment_is_no_exchange_difference_on_cash():
    """Jio Platforms prints "Effect of Exchange Rate Change" among the adjustments of its operating flow, and closing cash
    without any such line."""
    lines = [row("Effect of Exchange Rate Change", "(4)"), row("Net cash flow from operating activities (A)", "30"),
             row("Net cash used in financing activities (C)", "(5)"),
             row("Net increase in cash and cash equivalents (A+B+C)", "10"),
             row("Opening balance of cash and cash equivalents", "8"), row("Closing balance of cash and cash equivalents", "18")]
    assert "cash_fx_difference" not in values(table(lines, title=CF_TITLE, columns=ONE_YEAR))
    lines.insert(4, row("Effect of exchange rate change", "1"))
    assert values(table(lines, title=CF_TITLE, columns=ONE_YEAR))["cash_fx_difference"] == D(10**6)
    # the rest of the statement on another page: the operating total is enough
    assert "cash_fx_difference" not in values(table(lines[:2], title=CF_TITLE, columns=ONE_YEAR))


@pytest.mark.parametrize("label, taken", [
    ("Opening Cash and cash equivalents of BRL Zambia", True),                      # Gujarat Victory, a subsidiary that left
    ("Cash acquired pursuant to business combination", True),                       # Swara Baby
    ("Transfer on account of scheme", True),                                        # Lohia, an undertaking transferred to it
    ("Less: De-recognition of Subsidiary", True),                                   # Laser Power
    ("Opening cash and cash equivalents of the Company", False)])
def test_the_cash_of_a_business_that_joined_or_left_stands_between_the_flow_and_the_closing_cash(label, taken):
    lines = [row("Net cash used in financing activities (C)", "(5)"),
             row("Net increase in cash and cash equivalents (A+B+C)", "10"),
             row("Cash and cash equivalents at the beginning of the year", "8"), row(label, "(1)"),
             row("Cash and cash equivalents at the end of the year", "17")]
    got = values(table(lines, title=CF_TITLE, columns=ONE_YEAR))
    assert got.get("cash_acquired") == (D(-10**6) if taken else None) and got["cash_opening"] == D(8 * 10**6)


def test_a_bare_total_right_below_the_deferred_tax_is_the_tax():
    lines = [row("Profit before tax", "100"), row("Current tax", "20"), row("Deferred tax", "5"), row("Total", "25")]
    assert values(table(lines, columns=ONE_YEAR))["total_tax_expense"] == D("25000000")
    lines.insert(3, row("Other matters", "3"))
    assert "total_tax_expense" not in values(table(lines, columns=ONE_YEAR))


@pytest.mark.parametrize("label, printed, said", [
    ("Loss before tax", "62.71", "says a loss but the figure is positive"),
    ("Loss/(profit) before tax", "62.71", "prints losses as positive figures"),
    ("Net cash used in operating activities", "62.71", "cash was used but the figure is positive")])
def test_a_figure_whose_sign_the_label_leaves_open_is_an_issue(label, printed, said):
    cash = "cash" in label
    title = CF_TITLE if cash else "Restated consolidated statement of profit and loss"
    t = table([row(label, printed)], columns=ONE_YEAR, title=title)
    assert not values(t) and said in reasons(t)[0]
    t.rows[0] = row(label.replace("Loss/(profit)", "Loss"), "(62.71)")
    assert set(values(t).values()) == {D("-62710000")}


@pytest.mark.parametrize("header, statement, label", [
    ("Three months period ended on June 30, 2026", None, "3M ended 30-Jun-2026"),
    ("For the period ended/ For the year ended June 30, 2026", "flow", "3M ended 30-Jun-2026"),
    ("For the period ended/ For the year ended March 31, 2026", "flow", "FY26"),
    ("April 1, 2026 to June 30, 2026", "flow", "3M ended 30-Jun-2026"),
    ("June 30, 2026 (₹ in million)", "stock", "As at 30-Jun-2026"), ("March 31, 2026", "flow", "FY26"),
    ("As at March 2026", "stock", "As at 31-Mar-2026"), ("FY 2025-26", None, "FY26"),
    ("Year ended June 30, 2026", "flow", None), ("% change in Fiscal 2026", None, None),
    ("Fiscal 2026 Fiscal 2025", None, None), ("As adjusted for the Offer", None, None)])
def test_a_column_heading_in_each_printed_form(header, statement, label):
    period = column_period((header,), statement=statement)
    assert (period.label if period else None) == label


def test_columns_of_other_figures_are_passed_over_without_a_word():
    t = table([row("Total income", "₹ million", "15", "120", "150", "25%")],
              columns=("Units", "Note", "For the year ended March 31, 2026", "Pro forma Fiscal 2026", "CAGR Fiscal 2024-2026"))
    assert values(t) == {"total_income": D("120000000")} and not reasons(t)


def test_a_table_whose_columns_name_no_period_is_one_issue_not_one_for_each_line():
    t = table([row("Revenue from operations", "1", "2"), row("Total income", "3", "4"), row("Profit for the year", "5", "6")],
              columns=("Company", "Group"))
    (said,) = reasons(t)
    assert not values(t) and "no column of this table names a period (Company; Group)" in said


def test_the_statement_named_inside_the_tables_own_frame():
    t = table([row("Total assets", "900")], title="Notes to the restated financial information", columns=AT)
    t.columns[0] = (BS_TITLE, "Particulars")
    assert table_statement(t, LABELS) == BS
    t.columns[0] = ("Notes",)                                             # the header of the note numbers, no title
    assert table_statement(t, LABELS, only=(BS,)) is None


def test_a_section_reads_only_its_own_statements():
    pl = table([row("Revenue from Operations", "1", "2", "3")])
    assert table_statement(pl, LABELS, only=("other_financial_information",)) is None
    res = read_table(pl, STATEMENTS, only=("other_financial_information",))
    assert not res.candidates and not res.issues                # an MD&A P&L is not a second P&L, nor an issue


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_accounting_ratios_reconciliation_and_capitalisation():
    import pymupdf

    from app.pipeline.s2_parse.tables import extract_tables
    from app.pipeline.s4_extract.period_basis import find_basis_statements
    from app.pipeline.s4_extract.table_reader import read_tables

    data = (RAW / "rhp.pdf").read_bytes()
    with pymupdf.open(stream=data) as doc:
        statements = find_basis_statements((i, p.get_text()) for i, p in enumerate(doc))
    res = read_tables(extract_tables(data, [408, 431, 448]), statements, only=("other_financial_information",))
    assert not res.issues
    got: dict = {}
    for c in res.candidates:
        got.setdefault((c.field_name, c.period.label, c.basis), set()).add((c.page_index, c.value))
    ebitda = {"3M ended 30-Jun-2026": ("-130370000", C), "FY26": ("1046180000", C), "FY25": ("1390640000", C),
              "FY24": ("1123240000", S)}
    for period, (v, basis) in ebitda.items():                   # accounting ratios, reconciliation, net debt table
        assert got[("financial.ebitda", period, basis)] == {(408, D(v)), (431, D(v))}
    assert got[("financial.net_worth", "As at 31-Mar-2026", C)] == {(408, D("5531590000"))}
    assert got[("financial.net_worth", "As at 31-Mar-2024", S)] == {(408, D("2301300000"))}
    assert got[("financial.total_borrowings", "As at 30-Jun-2026", C)] == {(448, D("1297160000"))}
    cash = {k[1]: v for k, v in got.items() if k[0] == "financial.cash_and_equivalents"}   # net debt table
    assert cash == {"As at 30-Jun-2026": {(431, D("71400000"))}, "As at 31-Mar-2026": {(431, D("161790000"))},
                    "As at 31-Mar-2025": {(431, D("1009720000"))}, "As at 31-Mar-2024": {(431, D("856740000"))}}


def test_cash_from_operations_printed_without_words_is_read_where_it_adds_up():
    """Hy-Tech Engineers prints a figure alone between the tax paid and the investing activities."""
    def flow(total):
        return values(table([row("Operating profit before working capital changes", "110.00"),
                             row("Cash generated from operations", "100.00"), row("Less: Income taxes paid", "(20.00)"),
                             row("", total), row("Cash flow from investing activities"), row("Purchase of property", "(5.00)")],
                            title=CF_TITLE, columns=ONE_YEAR))
    assert flow("80.00")["cfo"] == D("80000000") and "cfo" not in flow("81.00")


@pytest.mark.parametrize("total, read_as", [("80.00", D("80000000")), ("81.00", None)])
def test_the_operating_total_without_the_word_net_is_read_where_it_adds_up(total, read_as):
    """Laser Power: "Cash generated from Operating Activities (A)" after the tax paid, then the next part's heading with
    its first line run into it. The same words above the tax paid are another figure."""
    lines = [row("Operating profit before working capital changes", "110.00"), row("Cash generated from Operations", "100.00"),
             row("Income Tax Paid (net of refund)", "(20.00)"), row("Cash generated from Operating Activities (A)", total),
             row("B. Cash Flow from Investing Activities Purchase of property", "(5.00)"), row("Interest received", "1.00")]
    assert values(table(lines, title=CF_TITLE, columns=ONE_YEAR)).get("cfo") == read_as


def test_headings_numbered_two_deep_name_their_section():
    """Xtranet: "2.1 NON-CURRENT LIABILITIES", "2.2 CURRENT LIABILITIES" say which borrowings are which."""
    lines = [row("2. LIABILITIES"), row("2.1 NON-CURRENT LIABILITIES"), row("(i) Borrowings", "41"),
             row("TOTAL NON-CURRENT LIABILITIES", "42"), row("2.2 CURRENT LIABILITIES"), row("(i) Borrowings", "43"),
             row("TOTAL CURRENT LIABILITIES", "44")]
    got = values(table(lines, title=BS_TITLE, columns=AT))
    assert (got["non_current_borrowings"], got["current_borrowings"]) == (D("41000000"), D("43000000"))


def test_profit_named_twice_and_an_exceptional_item_above_another_profit_line():
    """Knack: "Profit for the year/Profit After Tax"; its one exceptional line stands above the joint venture's share."""
    lines = [row("Profit before exceptional item and tax", "1,270.81"), row("Exceptional Item"),
             row("Impact of Labour Codes", "10.77"), row("Profit before share of profit of joint venture and tax", "1,260.04"),
             row("Share of profit/(loss) of joint venture, net of tax", "(9.41)"), row("Profit before tax", "1,250.63"),
             row("Total tax expenses", "323.39"), row("Profit for the year/Profit After Tax", "927.24")]
    got = values(table(lines, columns=ONE_YEAR))
    assert (got["exceptional_items"], got["pat"]) == (D("10770000"), D("927240000"))


def test_earnings_per_share_before_the_bonus_shares_are_read_only_where_no_others_are_printed():
    """Behari Lal prints both: the adjusted ones are the statement's own."""
    adjusted = [row("Earnings per equity share (after adjusting for bonus shares)"),
                row("Basic (₹)", "5.10"), row("Diluted (₹)", "5.00")]
    before = [row("Earnings per equity share (without adjusting for bonus shares)"),
              row("Basic (₹)", "51.00"), row("Diluted (₹)", "50.00")]
    for rows, basic in (([*adjusted, *before], "5.10"), ([*before, *adjusted], "5.10"), (before, "51.00")):
        assert values(table(rows, columns=ONE_YEAR))["basic_eps"] == D(basic)
        assert len([c for c in read_table(table(rows, columns=ONE_YEAR), STATEMENTS).candidates if "basic" in c.field_name]) == 1


@pytest.mark.parametrize("heading, owners", [
    ("Of the total comprehensive income above, profit attributable to:", "Owners of the parent company"),      # Symbiotec
    ("Profit is attributable to:", "Owners of ESDS Software Solution Limited"),
    ("Restated profit for the year attributable to :", "Equity Holder Parent"),                                # Shriram Food
])
def test_the_owners_profit_in_the_words_of_other_issuers(heading, owners):
    """On two lines or run together on one; never the owners' part of the comprehensive income printed beside it."""
    other = row("Of the total comprehensive income above, other comprehensive income attributable to:")
    for rows in ([row(heading), row(owners, "9")], [row(f"{heading} {owners}", "9")] if "ESDS" not in owners else []):
        t = table([row("Profit for the year", "12"), *rows, row("Non-controlling interests", "3"), other, row(owners, "1")],
                  columns=ONE_YEAR)
        assert not rows or values(t)["pat_attributable_to_owners"] == D("9000000")


def test_exceptional_items_printed_as_a_heading_give_the_one_line_that_has_a_figure():
    """Symbiotec prints one line below the heading, Sunshine two, with a figure in one of them in each year."""
    before, after = row("Profit before exceptional items and tax", "544", "462", "711"), \
        row("Profit before tax", "541", "463", "711")

    def read(*parts, head=("", "", "")):
        t = table([before, row("Exceptional items (F)", *head), *parts, after])
        return {c.period.label: (c.value / 10**6, c.header_path) for c in read_table(t, STATEMENTS).candidates
                if c.field_name == "financial.exceptional_items"}

    gain, charge = row("Gain on sale of associate", "-", "1.00", "-"), row("Impact of new Labour Code", "(3.00)", "", "")
    got = read(gain, charge)
    assert {k: v for k, (v, _) in got.items()} == {"FY26": D("-3"), "FY25": D("1"), "FY24": D("0")}
    assert "Impact of new Labour Code" in got["FY26"][1] and "Gain on sale of associate" in got["FY25"][1]
    # two lines with a figure: no total is printed, so nothing is read; a heading with its own figures is the line itself
    assert set(read(gain, row("Impact of new Labour Code", "(3.00)", "(4.00)", "-"))) == {"FY26", "FY24"}
    assert {k: v for k, (v, _) in read(gain, head=("5", "6", "7")).items()} == {"FY26": D("5"), "FY25": D("6"), "FY24": D("7")}
    # "net of tax" is part of the sum above the profit before tax (Rays of Belief), another line below it
    of_tax = row("Exceptional item (net of tax)", "4", "4", "4")
    for rows, n in (([before, of_tax, after], 3), ([before, after, of_tax], 0)):
        assert sum(c.field_name == "financial.exceptional_items" for c in read_table(table(rows), STATEMENTS).candidates) == n


def test_a_lettered_part_of_a_note_is_no_statement():
    """Gaja's note 31 opens "A Statement of Profit and Loss:" over the tax charged there and the total with OCI."""
    part = "Tax expense\nThe key components of income tax expense are as follows:\nA Statement of Profit and Loss:"
    assert title_kind("31 " + part, LABELS) == "notes"
    assert title_kind("A. Restated Statement of Profit and Loss:", LABELS) == "profit_and_loss"


def test_a_line_printed_again_with_nothing_but_dashes_says_nothing():
    dashes, figures = row("Cash and cash equivalents at the beginning of the period", "-"), \
        row("Cash and cash equivalents at the beginning of the year", "8")
    assert values(table([dashes, figures], title=CF_TITLE, columns=ONE_YEAR)) == {"cash_opening": D("8000000")}
    assert values(table([dashes], title=CF_TITLE, columns=ONE_YEAR)) == {"cash_opening": D("0")}       # nil, where alone


def test_cash_used_may_be_positive_where_the_line_brackets_its_negative_figures():
    line = "Net cash used in operating activities"
    two = ("For the year ended March 31, 2026", "For the year ended March 31, 2025")
    t = table([row(line, "(5)", "3")], title=CF_TITLE, columns=two)
    assert sorted(c.value for c in read_table(t, STATEMENTS).candidates) == [D("-5000000"), D("3000000")]
    assert reasons(table([row(line, "5", "3")], title=CF_TITLE, columns=two)) != []        # no sign anywhere: not read


def test_the_opening_cash_is_the_line_above_a_business_that_joined():
    t = table([row("Cash and cash equivalents at the beginning of the year", "8"),
               row("Cash and cash equivalents acquired on business combination", "2"),
               row("Cash and cash equivalents at the beginning of the year", "10"),
               row("Cash and cash equivalents at the end of the year", "15")], title=CF_TITLE, columns=ONE_YEAR)
    assert values(t)["cash_opening"] == D("8000000")


@pytest.mark.parametrize("columns, labels", [
    (("2026", "Fiscals", "2025", "2024"), ["FY26", None, "FY25", "FY24"]),              # the banner in a narrow column of its own
    (("As at/for the Fiscals ended 2026", "2025", "2024"), ["FY26", "FY25", "FY24"]),
    (("As at March 31, 2026", "As at March 31, 2025", "March 31, 2024"),
     ["As at 31-Mar-2026", "As at 31-Mar-2025", "As at 31-Mar-2024"]),
    (("For the year ended March 31, 2026", "March 31, 2025"), ["FY26", "FY25"]),
    (("As at March 31, 2026", "For the year ended March 31, 2025", "March 31, 2024"),    # which of the two is not said
     ["As at 31-Mar-2026", "FY25", None]),
    (("As at March 31, 2026", "June 30, 2025"), ["As at 31-Mar-2026", None])])
def test_a_heading_takes_the_words_its_neighbours_share(columns, labels):
    got = column_periods([("Particulars",), *[(c,) for c in columns]])
    assert [p.label if p else None for p in got.values()] == labels


ONLY_OTHER = {"only": ("other_financial_information",)}


def test_the_letters_of_a_formula_and_a_unit_column_are_no_figures():
    """Priority Jewels letters its totals in a column without a heading, Gaja prints each line's unit in one."""
    t = Table(5, 0, [5], (0, 0, 1, 1), [("Particulars",), (), ("Pre-Issue as at March 31, 2026",)], 1, [], "₹ million", [],
              [row("Current borrowings", "", "4"), row("Non-current borrowings", "", "2"), row("Total borrowings", "(A)", "6"),
               row("Total capital", "(C)=(A)+(B)", "9")], text_above="Capitalisation Statement")
    res = read_table(t, STATEMENTS, **ONLY_OTHER)
    assert not res.issues and {c.field_name: c.value for c in res.candidates}["financial.total_borrowings"] == D("6000000")
    t = Table(5, 0, [5], (0, 0, 1, 1), [("KPI",), ("Unit",), ("Fiscal 2026",)], 1, [], None, [],
              [row("EBITDA", "₹ million", "7"), row("Net worth", "₹ in lakhs", "9"), row("Total borrowings", "", "6")])
    res = read_table(t, STATEMENTS, **ONLY_OTHER)
    assert {c.field_name: c.value for c in res.candidates} == {"financial.ebitda": D("7000000"),
                                                               "financial.net_worth": D("900000")}
    assert [i.field_name for i in res.issues] == ["financial.total_borrowings"]            # no unit printed: never assumed


def test_borrowings_are_told_from_a_list_of_bank_facilities():
    """"Total borrowings" alone marks a table only where every column names a period and no line is a bank facility."""
    def read_as(*rows, columns=("As at March 31, 2026", "As at March 31, 2025")):
        return table_statement(table(list(rows), title="", columns=columns), LABELS, ("other_financial_information",))

    total = row("Total borrowings", "9", "8")
    assert read_as(row("Floating rate borrowings", "9", "8"), total) == "other_financial_information"
    assert read_as(row("Term loans", "9", "8"), total, columns=("Sanctioned", "Outstanding as on May 31, 2026")) is None
    assert read_as(row("Fund-based", "5", "5"), row("Non-fund based", "4", "3"), total) is None
    assert read_as(row("Bank guarantees", "4", "3"), total) is None
    # the parts and the total together mark it whatever the columns say
    assert read_as(row("Current borrowings", "4", "3"), row("Non-current borrowings", "5", "5"), total,
                   columns=("Pre-Offer", "As adjusted for the Offer")) == "other_financial_information"


def test_an_eps_line_that_says_what_it_is_computed_on():
    on = "computed on the basis of profit for the year attributable to the equity holders of the parent (₹)"
    t = table([row("Earnings per equity share (face value of ₹ 10 each)"), row(f"Basic, {on}", "9.19", "8.45", "7.40"),
               row(f"Diluted, {on}", "8.88", "8.12", "7.01"), row("Basis of preparation, " + on, "1", "2", "3")])
    got = {(c.field_name, c.period.label): c.value for c in read_table(t, STATEMENTS).candidates}
    assert {k: v for k, v in got.items() if k[1] == "FY26"} == {("financial.basic_eps", "FY26"): D("9.19"),
                                                               ("financial.diluted_eps", "FY26"): D("8.88")}


@pytest.mark.parametrize("label, statement, keys", [
    ("Total Tax Expenses of Continuing Operations", "profit_and_loss", {"total_tax_expense": 1}),
    ("Restated Profit for the period/year from Continuing and Discontinued Operations", "profit_and_loss", {"pat": 1}),
    ("Restated profit for the year from discontinued operations", "profit_and_loss", {"profit_discontinued_operations": 0}),
    ("(7) Profit / (Loss) before tax expense (5+6)", "profit_and_loss", {"pbt": 0}),
    ("Other than dues of micro and small enterprise", "balance_sheet", {"trade_payables_others": 0}),
    ("Cash and cash equivalents (closing balance)", "cash_flow", {"cash_closing": 0}),
    ("Opening balances of cash and cash equivalents", "cash_flow", {"cash_opening": 0}),
    ("Net cash used/generated during the year", "cash_flow", {"net_cash_flow": 0}),
])
def test_wordings_found_in_other_issuers_statements(label, statement, keys):
    assert ranked_fields(label, LABELS, statement) == {f"financial.{k}": n for k, n in keys.items()}


def test_a_total_without_words_below_the_parts_of_a_heading_is_that_heading():
    """Shree Ram prints no label beside its total tax, GK Energy none beside its total equity."""
    tax = [row("Profit before tax", "100"), row("Tax expense:", ""), row("Current tax", "20"), row("Deferred tax", "5"),
           row("", "25"), row("Profit for the year", "75")]
    assert values(table(tax, columns=ONE_YEAR))["total_tax_expense"] == D("25000000")
    tax[4] = row("", "40")                                               # not their sum: whatever it is, it is not read
    assert "total_tax_expense" not in values(table(tax, columns=ONE_YEAR))
    equity = [row("Equity", ""), row("Equity share capital", "13"), row("Other equity", "546.58"), row("", "559.58"),
              row("Total equity and liabilities", "900")]
    assert values(table(equity, title=BS_TITLE, columns=AT))["total_equity"] == D("559580000")


def test_a_heading_without_figures_does_not_stand_in_for_the_total_below_it():
    t = table([row("Tax expense", ""), row("Current tax", "1,000.07"), row("Deferred tax", "398"), row("Total tax", "1,398.07")],
              columns=ONE_YEAR)
    assert values(t)["total_tax_expense"] == D("1398070000")


def test_a_bare_profit_right_below_the_tax_is_the_profit_after_tax():
    t = table(
        [
            row("Restated profit/(loss) before tax", "56.35"),
            row("Total tax expense/(credit)", "(13.03)"),
            row("Restated profit/(loss)", "69.38"),
            row("Restated other comprehensive income, net of tax", "38.79"),
        ],
        columns=ONE_YEAR,
    )
    assert values(t)["pat"] == D("69380000")


def test_earnings_per_share_by_the_parts_of_the_label():
    """The total of all operations goes before the continuing ones, discontinued ones are never read, and a line of the
    block that does not say "basic and diluted" is what the first one says."""
    t = table([row("Earnings per equity share for profit from continuing operations", "(0.40)"), row("(Basic and Diluted)", ""),
               row("Earnings per equity share for profit from discontinued operations", "0.10"),
               row("Earnings per equity share for profit from discontinued & continuing operation", "(0.30)")], columns=ONE_YEAR)
    assert {k: v for k, v in values(t).items() if "eps" in k} == {"basic_eps": D("-0.30"), "diluted_eps": D("-0.30")}
    only = table(
        [
            row("Basic EPS from continuing operations (in ₹)", "4.49"),
            row("Basic EPS from discontinued operations (in ₹)", "(0.20)"),
        ],
        columns=ONE_YEAR,
    )
    assert values(only)["basic_eps"] == D("4.49")


def test_the_owners_share_is_the_one_under_the_profit_whatever_stands_beside_the_headings():
    t = table([row("Restated profit is attributable to:", ""), row("(i) Owners of Example Infosolutions Limited", "855.79"),
               row("(ii) Non-controlling interests", "(2.79)"),
               row("Restated other comprehensive income for the year attributable to:", "853.00"),
               row("(i) Owners of Example Infosolutions Limited", "(1.14)")], columns=ONE_YEAR)
    assert values(t)["pat_attributable_to_owners"] == D("855790000")


def test_bare_years_take_the_words_of_the_run_they_are_in_step_with():
    """Emmvee: "As of June 30," over 2025 and 2024, "As of March 31," over 2025, 2024 and 2023."""
    columns = [
        ("Particulars",),
        ("As of June 30, 2025",),
        ("As of June 30,",),
        ("2024",),
        ("2025",),
        ("As of March 31, 2024",),
        (),
        ("2023",),
    ]
    assert [p.label if p else None for p in column_periods(columns).values()] == [
        "As at 30-Jun-2025", None, "As at 30-Jun-2024", "As at 31-Mar-2025", "As at 31-Mar-2024", None, "As at 31-Mar-2023"]
    # the only period claimed for the bare year is printed over another column: not read twice
    columns = [
        ("Particulars",),
        ("Six months ended September 30, 2025",),
        ("Six months ended September 30, 2024",),
        ("2025",),
        ("Notes to 2024",),
    ]
    assert [p.label if p else None for p in column_periods(columns).values()][2] is None


@pytest.mark.parametrize("header, label", [
    (("(₹ in million, other than share data)", "As at and for the Financial Year ended March 31, 2024"), "FY24"),
    (("(₹ in lakhs, expect per share data or ratios)", "Fiscal 2025"), "FY25"),
    (("(₹ in million, except NAV per equity share)", "Fiscal", "2024"), "FY24"),
    (("Three months June 30,", "2025"), "3M ended 30-Jun-2025"), (("Fiscal Year, ended", "2024"), "FY24"),
    (("As of / For the Year Ended", "2025"), "FY25"), (("Fiscal Year, ended", "2024^"), "FY24"),
    (("As at nine-months period/fiscal ended December 31, 2025*",), "9M ended 31-Dec-2025"),
    (("As at nine-months period/fiscal ended March 31, 2025",), "FY25"),
])
def test_what_a_unit_note_leaves_in_a_heading_is_no_part_of_the_period(header, label):
    period = column_period(header)
    assert period is not None and period.label == label


def test_a_title_over_every_column_that_names_all_their_dates_is_no_columns_period():
    title = "Restated statement for the years ended March 31, 2026 and March 31, 2025"
    columns = [("Particulars",), (title, "March 31, 2026"), (title, "March 31, 2025")]
    assert [p.label for p in column_periods(columns, statement="flow").values()] == ["FY26", "FY25"]


def test_the_net_change_is_read_on_the_page_a_cash_flow_runs_on_to():
    rows = [
        row("Net increase / (decrease) in cash and cash equivalents (a + b + c)", "4.32"),
        row("Cash and cash equivalents at the beginning of the year", "6.84"),
        row("Cash and cash equivalents at the end of the year", "11.16"),
    ]
    assert values(table(rows, title=CF_TITLE, columns=ONE_YEAR))["net_cash_flow"] == D("4320000")
    assert "net_cash_flow" not in values(table([rows[0], rows[2]], title=CF_TITLE, columns=ONE_YEAR))      # a list of balances


PNL_ONLY = {"profit_and_loss"}


def test_a_statement_without_a_unit_takes_it_from_the_same_figures_elsewhere():
    named = table([row("Revenue from operations", "8,070.11"), row("Total income", "8,403.26"), row("Total expenses", "6,679.86"),
                   row("Profit before tax", "1,723.40")], columns=ONE_YEAR)
    bare = table([row("Revenue from operations", "8,070.11"), row("Total income", "8,403.26"), row("Total expenses", "6,679.86"),
                  row("Finance costs", "611.05")], columns=ONE_YEAR, unit=None)
    found = [
        c for c in read_tables([named, bare], STATEMENTS, only=PNL_ONLY).candidates if c.field_name == "financial.finance_cost"
    ]
    assert [c.value for c in found] == [D("611050000")] and any("unit not printed here" in n for n in found[0].notes)
    # two figures in common are no proof: the unit stays unknown and the line is an issue
    bare.rows[2] = row("Total expenses", "6,000.00")
    bare.page_index, bare.pages = 9, [9]                                 # nor does it run on from the other
    out = read_tables([named, bare], STATEMENTS, only=PNL_ONLY)
    assert not [c for c in out.candidates if c.field_name == "financial.finance_cost"]


@pytest.mark.parametrize(
    "line, kind",
    [
        (
            "Restated Consolidated and Standalone Financial Statement of Cash flow "
            "For the year ended 31st March, 2026 and March 2025",
            "cash_flow",
        ),
        ("Restated Consolidated Statement of Asset and Liabilities", "balance_sheet"),
        ("SUMMARY OF RESTATED CONSOLIDATED INFORMATION OF CASH FLOWS", "cash_flow"),
        (
            "Regd. Office: Gat No.11/3, Dist-Pune 410501: CIN U28129PN1979PLC141032 "
            "Annexure III - Restated Statement of Cash Flows",
            "cash_flow",
        ),
        ("The restated financial information of cash flows is given in Annexure III", None),
    ],
)
def test_titles_found_in_other_issuers_documents(line, kind):
    assert title_kind(line, LABELS) == kind


@pytest.mark.parametrize(
    "label, key",
    [
        ("Total - non-current liabilities", "total_non_current_liabilities"),
        ("Total - equity", "total_equity"),
        ("Total: Current liabilities", "total_current_liabilities"),
    ],
)
def test_a_total_set_apart_from_what_it_totals(label, key):
    assert ranked_fields(label, LABELS, "balance_sheet") == {f"financial.{key}": 0}


def test_a_table_that_breaks_the_reader_is_an_issue_and_the_next_one_is_still_read(monkeypatch):
    good = table([row("Revenue from operations", "100")], columns=ONE_YEAR)
    bad = table([row("Total income", "110")], columns=ONE_YEAR)
    real = table_reader.read_table

    def read(t, *args, **kw):
        if t is bad:
            raise IndexError("tuple index out of range")
        return real(t, *args, **kw)

    monkeypatch.setattr(table_reader, "read_table", read)
    out = read_tables([bad, good], STATEMENTS, only=PNL_ONLY)
    assert [c.field_name for c in out.candidates] == ["financial.revenue_from_operations"]
    assert [i.reason for i in out.issues] == ["the table could not be read (IndexError); none of its lines is"]


def test_rows_whose_every_wording_is_beaten_by_a_better_one_carry_no_field():
    """Euro Pratik: a row left with no field at all was still counted as one, and ended the whole read."""
    t = table(
        [row("Net profit after tax for the year from continuing operations", ""), row("Profit for the year", "75")],
        columns=("Sales",),
    )
    assert all(keys for keys in table_reader.row_fields(t.rows, LABELS, "profit_and_loss").values())


def test_a_label_the_heading_of_the_notes_was_run_into():
    assert ranked_fields("- Diluted (INR) Restated accounting policy information", LABELS, "profit_and_loss") \
        == ranked_fields("- Diluted (INR)", LABELS, "profit_and_loss")


def test_a_ratio_table_without_a_unit_takes_it_from_the_statements_read_before():
    """Solarworld's EBITDA table names no unit; its revenue, other income and tax are the profit and loss account's."""
    statement = table(
        [row("Revenue from operations", "5,447.65"), row("Other income", "163.20"), row("Total expenses", "4,544.77")],
        columns=ONE_YEAR,
    )
    first = read_tables([statement], STATEMENTS, only=PNL_ONLY)
    ratios = table([row("Revenue from operations (A)", "5,447.65"), row("Other income (F)", "163.20"),
                    row("Total expenses", "4,544.77"), row("EBITDA (G=B+C+D+E-F)", "1,067.47")], unit=None,
                   title="Reconciliation of EBITDA", columns=ONE_YEAR)
    ratios.page_index, ratios.pages = 377, [377]

    def ebitda(**kw):
        found = read_tables([ratios], STATEMENTS, only={"other_financial_information"}, **kw)
        return [c.value for c in found.candidates if c.field_name == "financial.ebitda"]
    assert ebitda(units=first.units) == [D("1067470000")] and ebitda() == []


@pytest.mark.parametrize("word", ["beginning", "begining", "begaining"])
def test_opening_cash_however_the_rhp_spells_beginning(word):
    """BMW Ventures: "Cash and cash equivalents as at begaining of the Period"."""
    assert ranked_fields(f"Cash and cash equivalents as at {word} of the Period", LABELS, "cash_flow") == {
        "financial.cash_opening": 0
    }


@pytest.mark.parametrize("header, label", [
    (("2023-24",), "FY24"), (("For the Fiscal / period 2024",), "FY24"),
    (("Fiscal 2023 - 2025",), None), (("CAGR", "2023-24"), None),             # a range of years, a growth rate
    (("For the period from 07 April 2022 to 31 March 2023",), "FY23"),        # the first year, from the incorporation
    (("Pertaining to the Restated Consolidated Financial Information", "As at March 31, 2024"), "As at 31-Mar-2024"),
])
def test_fiscal_years_as_ntpc_transrail_and_standard_glass_head_their_columns(header, label):
    p = column_period(header)
    assert (p.label if p else None) == label


@pytest.mark.parametrize(
    "label, statement, fields",
    [
        ("Basic EPS and Diluted EPS", "profit_and_loss", {"financial.basic_eps", "financial.diluted_eps"}),
        ("Profit/(Loss) for the year from operations", "profit_and_loss", {"financial.pat"}),
        ("Total tax (credit)/ expense", "profit_and_loss", {"financial.total_tax_expense"}),
        ("Current tax expense", "profit_and_loss", set()),
        ("(V) Profit from Continued Operations (III-IV)", "profit_and_loss", {"financial.pat"}),
        (
            "Total expenses Profit before share of profits of joint ventures accounted for using equity",
            "profit_and_loss",
            {"financial.total_expenses"},
        ),  # the next line's label run into it
        ("Sub-Total (Equity)", "balance_sheet", {"financial.total_equity"}),
        ("Cash & cash equivalents (Closing balance) (see Note (c) below)", "cash_flow", {"financial.cash_closing"}),
        ("Cash & cash equivalents (Opening balance) (see Note (c) below)", "cash_flow", {"financial.cash_opening"}),
        ("Profit from operations before tax", "profit_and_loss", set()),
        (
            "Total outstanding dues of micro enterprises and small enterprises ; and",
            "balance_sheet",
            {"financial.trade_payables_msme"},
        ),
    ],
)
def test_wordings_of_the_2024_rhps(label, statement, fields):
    assert {k for k in ranked_fields(label, LABELS, statement)} == fields


def test_others_right_under_the_msme_line_are_the_other_trade_payables():
    """Godavari prints "Others" below "Total outstanding dues of micro enterprises ..."; elsewhere the word names no line."""
    msme = "Total outstanding dues of micro enterprises and small enterprises"
    below = table([row(msme, "10"), row("Others", "20")], title="Restated statement of assets and liabilities")
    alone = table([row("Provisions", "10"), row("Others", "20")], title="Restated statement of assets and liabilities")

    def others(t):
        fields = table_reader.row_fields(t.rows, LABELS, "balance_sheet")
        return [r.label for i, r in enumerate(t.rows) if "financial.trade_payables_others" in fields.get(i, ())]
    assert others(below) == ["Others"] and others(alone) == []


def test_a_title_none_of_the_rows_bears_out_gives_way_to_the_rows():
    """Baazar's profit and loss account is headed "Restated Statement of Assets and Liabilities"."""
    wrong = "Restated Statement of Assets and Liabilities"
    pnl = [row("Revenue from operations", "10"), row("Other income", "1"), row("Total income", "11"), row("Total expenses", "8"),
           row("Profit before tax", "3"), row("Profit for the year", "2"), row("Finance costs", "1")]
    assert table_statement(table(pnl, title=wrong), LABELS) == "profit_and_loss"
    # it has some: kept
    assert table_statement(table([*pnl, row("Total assets", "90")], title=wrong), LABELS) == "balance_sheet"
    assert table_statement(table(pnl[:2], title=wrong), LABELS) == "balance_sheet"                               # too few to tell


@pytest.mark.parametrize("above, name", [
    ("2. Indag Rubber Limited", "Indag Rubber"), ("(b) TVS Srichakra Ltd.", "TVS Srichakra"), ("1. Tolins Tyre Limited", None),
    ("2. Loans to Indag Rubber Limited", None)])
def test_a_numbered_peers_table_is_not_the_issuers(above, name):
    """Tolins lists its KPIs and then each listed peer's, numbered: "2. Indag Rubber Limited"."""
    assert table_reader.another_company(above + "\n(₹ in million)\nKey Performance Indicators", "Tolins Tyres Limited") == name


def test_cash_of_a_business_not_taken_over_is_cash_given_up():
    """PNGS Reva, a partnership until 2024: between the net cash flow and the closing cash."""
    rows = [row("Cash flow from financing activities", "", "", ""),
            row("Net cash flows generated from financing activities", "1,732.32", "(0.06)", "(8.04)"),
            row("Net increase in cash and cash equivalents", "528.26", "190.65", "391.43"),
            row("Less: Net Cash and cash equivalent generated for diamond business not taken over", "(150.04)", "(189.33)",
                "(389.20)"),
            row("Cash and cash equivalents at the beginning of the year", "11.98", "10.66", "8.43"),
            row("Cash and cash equivalent at the end of the year", "390.20", "11.98", "10.66")]
    got = read_table(table(rows, title="Restated statement of cash flows"), STATEMENTS).candidates
    assert [c.raw_text for c in got if c.field_name == "financial.cash_acquired"] == ["(150.04)", "(189.33)", "(389.20)"]


def test_the_carved_out_accounts_of_a_business_bought_since_are_not_the_issuers():
    """NTPC Green prints them right after its own, for a year its own accounts cover too."""
    t = table([row("Revenue from operations", "14,497.09")], columns=ONE_YEAR,
              title="SPECIAL PURPOSE CARVED OUT COMBINED STATEMENT OF PROFIT AND LOSS\nfor the years ended 31 March 2023")
    assert not read_tables([t], STATEMENTS, only=PNL_ONLY).candidates


def test_the_operating_cash_flow_is_the_line_after_the_tax_paid():
    """Sai Life gives the line before the tax paid the same name as the one after it."""
    name = "Net cash generated from operating activities"
    t = table(
        [
            row("Cash flow from operating activities"),
            row(name, "2,769.60"),
            row("Income-taxes paid, net", "(138.73)"),
            row(name + " (A)", "2,630.87"),
            row("Cash flow from investing activities"),
            row("Net cash used in investing activities (B)", "(5.00)"),
        ],
        title="Restated consolidated statement of cash flows",
        columns=ONE_YEAR,
    )
    assert [c.value for c in read_tables([t], STATEMENTS, only={"cash_flow"}).candidates if c.field_name == "financial.cfo"] == [
        D("2630870000")
    ]


def test_basic_and_diluted_below_the_number_of_shares_are_no_earnings_per_share():
    """Orient Technologies prints "Basic" and "Diluted" twice: per share, then the shares themselves."""
    eps, shares = ("11.80", "10.94", "9.57"), ("3,51,13,961", "3,50,00,000", "3,50,00,000")
    t = table([row("Earnings per equity share", "", "", ""), row("Basic", *eps), row("Diluted", *eps),
               row("Weighted average number of equity shares", "", "", ""), row("Basic", *shares), row("Diluted", *shares)])
    fields = table_reader.row_fields(t.rows, LABELS, "profit_and_loss")
    assert {i: fields.get(i) for i in range(6) if fields.get(i)} == {1: ("financial.basic_eps",), 2: ("financial.diluted_eps",)}


@pytest.mark.parametrize("label, statement, fields", [
    ("Add: Cash / Cash equivalents at the beginning of the year", "cash_flow", {"financial.cash_opening"}),
    ("Cash / Cash equivalents at the end of the year", "cash_flow", {"financial.cash_closing"}),
    ("Net increase in cash / cash equivalent [A+B+C]", "cash_flow", {"financial.net_cash_flow"}),
    ("Profit before tax (VII+VIII) Tax expenses", "profit_and_loss", {"financial.pbt"}),
    ("Profit before Tax and share of profit / (loss) of associates and joint ventures", "profit_and_loss", set()),
    ("Revenue from contract with customers", "profit_and_loss", {"financial.revenue_from_operations"}),
    ("(ii) Trade payables - Total outstanding dues to small and micro enterprises", "balance_sheet",
     {"financial.trade_payables_msme"}),
    ("- Amount due to micro and small enterprises", "balance_sheet", {"financial.trade_payables_msme"}),
    ("- Amount due to other than micro and small enterprises", "balance_sheet", {"financial.trade_payables_others"}),
])
def test_wordings_of_the_later_2024_rhps(label, statement, fields):
    assert {k for k in ranked_fields(label, LABELS, statement)} == fields


def test_a_subtotal_that_says_only_its_letter_is_the_total_of_its_section():
    """Concord ends each part of its balance sheet with "(B)" or "(C)"; a letter over figures that do not add up is nothing."""
    def rows(total):
        return [row("Non-current liabilities", "", "", ""), row("i) Borrowings", "10.00", "20.00", "30.00"),
                row("Provisions", "1.00", "2.00", "3.00"), row("(B)", total, "22.00", "33.00"),
                row("Current liabilities", "", "", ""), row("Provisions", "4.00", "5.00", "6.00"),
                row("Total equity & liabilities (A+B+C)", "90.00", "91.00", "92.00")]

    def total(first):
        fields = table_reader.row_fields(rows(first), LABELS, "balance_sheet")
        return [i for i, keys in fields.items() if "financial.total_non_current_liabilities" in keys]
    assert total("11.00") == [3] and total("12.00") == []


@pytest.mark.parametrize("header, label", [
    ("As of and for the five-month period ended August 31, 2024(19)", "5M ended 31-Aug-2024"),
    ("As at, or for the financial year ended, March 31, 2024", "FY24"),
    ("Six month ended September 30, 2024", "6M ended 30-Sep-2024"),
    ("For the quarters ended June 30, 2024", "3M ended 30-Jun-2024"),
])
def test_periods_told_in_words(header, label):
    [period] = [p for p in table_reader.column_periods([("Particulars",), (header,)], statement="flow").values() if p]
    assert period.label == label


@pytest.mark.parametrize("above, name", [
    ("Summary of selected Financial Information of Example Renewable Energies Private Limited\n(in ₹ million)\nParticulars",
     "Example Renewable Energies"),
    ("A summary of the financial information of our wholly owned Indian subsidiary, Sample Rubbers Private Limited\nas derived "
     "from the audited financial statements of SRPL are as\nfollows:\nParticulars", "Sample Rubbers"),
    ("Summary of selected Financial Information of Example Digital Limited\n(in ₹ million)\nParticulars", None),
    ("Summary of selected financial information derived from our Restated Consolidated Financial Information", None)])
def test_a_subsidiarys_figures_are_not_the_issuers_though_the_names_share_a_word(above, name):
    assert table_reader.another_company(above, "Example Digital Limited") == name


def test_a_dash_for_the_owners_under_a_profit_is_not_a_nil():
    """Jinkushal splits the profit only in the years it has a subsidiary; a dash for the minority stays a nil."""
    t = table([row("Profit for the year", "191.40", "186.45", "101.17"), row("Profit attributable to:", "", "", ""),
               row("Owners of the Company", "182.91", "186.45", "-"), row("Non-controlling interests", "8.49", "-", "-")])
    got = {(c.field_name, c.period.label) for c in read_tables([t], STATEMENTS, only=PNL_ONLY).candidates}
    assert ("financial.pat", "FY24") in got and ("financial.pat_attributable_to_owners", "FY25") in got
    assert ("financial.pat_attributable_to_owners", "FY24") not in got


def test_a_dash_for_a_shares_earnings_says_none_is_given():
    """PNGS Reva was a partnership until FY24 and prints "-" for its EPS; a printed 0.00 is a figure."""
    t = table([row("Profit for the year", "191.40", "186.45", "101.17"), row("Basic EPS (₹)", "8.10", "0.00", "-"),
               row("Diluted EPS (₹)", "8.10", "0.00", "(-)")])
    got = {(c.field_name, c.period.label): c.value for c in read_tables([t], STATEMENTS, only=PNL_ONLY).candidates}
    assert got[("financial.basic_eps", "FY25")] == 0 and got[("financial.diluted_eps", "FY26")] == D("8.10")
    assert not {("financial.basic_eps", "FY24"), ("financial.diluted_eps", "FY24")} & set(got)


def test_reserves_and_surplus_are_not_all_of_other_equity_where_another_line_stands_beside_them():
    """SEDEMAC: "Other equity", then "Reserves and surplus" and, until FY24, the equity part of preference shares."""
    def read(*rows):
        t = table([row("Equity share capital", "0.28", "0.28", "0.11"), *rows], columns=(
            "As at March 31, 2026", "As at March 31, 2025", "As at March 31, 2024"),
            title="Restated consolidated statement of assets and liabilities")
        out = read_tables([t], STATEMENTS, only={"balance_sheet"})
        return {c.period.end.year: c.value for c in out.candidates if c.field_name == "financial.other_equity"}, out.issues

    split = [row("Other equity", "", "", ""), row("Reserves and surplus", "3,400.10", "3,033.53", "1,240.26"),
             row("Equity component of preference shares", "-", "-", "0.85"),
             row("Total equity", "3,400.38", "3,033.81", "1,241.22")]
    got, issues = read(*split)                             # the total equity proves the sum: added up (decision 1 Jan 2027)
    assert got == {2026: D("3400100000"), 2025: D("3033530000"), 2024: D("1241110000")} and not issues
    got, issues = read(*split[:3], row("Total equity", "3,400.38", "3,033.81", "1,250.00"))        # it does not: refused
    assert got == {2026: D("3400100000"), 2025: D("3033530000")}
    (issue,) = issues
    assert issue.reason.endswith("'Equity component of preference shares' stands beside it under 'Other equity': not the "
                                 "whole of it")
    got, issues = read(row("Reserves and surplus", "3,400.10", "3,033.53", "1,240.26"), split[-1])      # no such heading
    assert set(got) == {2026, 2025, 2024} and not issues
    owners = row("Equity attributable to owners of the company", "3,400.38", "3,033.81", "1,240.37")   # a sum, not a part
    got, issues = read(split[0], split[1], owners, row("Non-controlling interest", "9.10", "8.10", "7.10"))
    assert set(got) == {2026, 2025, 2024} and not issues


def test_the_next_sections_heading_run_into_a_total_heads_its_lines_again():
    """Swara Baby: "Total non-current liabilities Current liabilities", and "Borrowings" stands in both sections."""
    t = table([row("Non-current liabilities", "", "", ""), row("(i) Borrowings", "22.10", "21.10", "20.10"),
               row("Total non-current liabilities Current liabilities", "22.10", "21.10", "20.10"),
               row("(i) Borrowings", "12.10", "11.10", "10.10"), row("Total current liabilities", "12.10", "11.10", "10.10")],
              title="Restated consolidated statement of assets and liabilities",
              columns=("As at March 31, 2026", "As at March 31, 2025", "As at March 31, 2024"))
    got = {c.field_name: c.value for c in read_tables([t], STATEMENTS, only={"balance_sheet"}).candidates
           if c.period.end == date(2026, 3, 31)}
    assert got == {"financial.non_current_borrowings": D("22100000"), "financial.total_non_current_liabilities": D("22100000"),
                   "financial.current_borrowings": D("12100000"), "financial.total_current_liabilities": D("12100000")}


def test_a_total_whose_own_words_name_a_section_stays_one_line():
    rows = [row("Total equity and liabilities", "1.00"), row("Total current liabilities", "2.00"),
            row("Total liabilities", "3.00")]
    assert table_reader._headings_apart(rows, LABELS, "balance_sheet") == rows


@pytest.mark.parametrize("label, statement, fields", [
    ("Earnings per share - Basic (₹) * * adjusted for effect of bonus issue", "profit_and_loss", {"financial.basic_eps"}),
    ("EBITDA (Operational)", "profit_and_loss", set()),
    ("Net decease in cash and cash equivalents", "cash_flow", {"financial.net_cash_flow"}),       # Ajax
    ("Net increase/ decrease in Cash & Bank Balances (A+B+C)", "cash_flow", {"financial.net_cash_flow"}),    # Central Mine
    ("Cash and Cash Equivalents (beginning of the year)", "cash_flow", {"financial.cash_opening"}),
    ("Cash and cash equivalents as at 1st April (Opening Balance)", "cash_flow", {"financial.cash_opening"}),
    ("Cash and cash equivalents as at 31st March (Closing Balance)", "cash_flow", {"financial.cash_closing"}),
    ("Cash and cash equivalents of a subsidiary acquired during the year", "cash_flow", set()),
    ("Net cash utilised in operating activities", "cash_flow", {"financial.cfo"})])       # Anthem
def test_wordings_of_the_2025_rhps(label, statement, fields):
    assert {k for k in ranked_fields(label, LABELS, statement)} == fields


def test_total_liabilities_with_the_figures_of_the_total_assets_is_the_other_side_of_the_sheet():
    """Shanti Gold calls the total of equity and liabilities "TOTAL LIABILITIES"."""
    assets, other = row("TOTAL ASSETS", "4,196.60"), row("TOTAL LIABILITIES", "4,196.60")
    assert "total_liabilities" not in values(table([assets, other], title=BS_TITLE, columns=AT))
    own = values(table([assets, row("TOTAL LIABILITIES", "2,672.10")], title=BS_TITLE, columns=AT))
    assert own["total_liabilities"] == D("2672100000")


def test_a_share_of_associates_inside_the_other_comprehensive_income_is_another_figure():
    lines = [row("Share of profit of associates", "10.00"), row("Profit before tax", "100.00"), row("Total tax expense", "25.00"),
             row("Profit for the year", "75.00"), row("Other Comprehensive Income", ""),
             row("Items that will not be reclassified to profit or loss", ""), row("Share of profit of associates", "0.40")]
    assert values(table(lines, columns=ONE_YEAR))["share_of_associates"] == D("10000000")


def test_a_line_again_among_the_exceptional_items_is_one_of_them():
    """Aditya prints the joint venture's loss above, and once more under "Exceptional items"."""
    lines = [row("Share of loss in joint venture", "(5.00)"), row("Exceptional items", ""),
             row("Share of loss in joint venture", "(3.00)"), row("Gain on fair valuation", "250.00"),
             row("Total exceptional items", "247.00"), row("Profit before tax", "900.00")]
    got = values(table(lines, columns=ONE_YEAR))
    assert (got.get("share_of_associates"), got.get("exceptional_items")) == (D("-5000000"), D("247000000"))


@pytest.mark.parametrize("above, dollars", [
    ("(U.S. dollars in millions, except percentages)", True), ("(in USD million)", True), ("(₹ in million)", False),
    ("Revenue in dollars was high.\n(₹ in million)", False), ("(in millions of Euros)", True)])
def test_figures_translated_into_dollars_are_not_rupees(above, dollars):
    """Hexaware prints a table in US dollars whose columns say nothing of it."""
    t = table([row("Revenue from operations", "1,428.90", "1,253.60", "1,176.80")], unit=None,
              title=f"Restated consolidated statement of profit and loss\n{above}")
    assert table_reader.foreign_currency(t) is dollars
    if dollars:
        assert not read_tables([t], STATEMENTS, only=PNL_ONLY).candidates


def test_as_at_run_into_one_word():
    [period] = [p for p in column_periods([("Particulars",), ("Asat March 31, 2025",)], statement="balance").values() if p]
    assert period.label == "As at 31-Mar-2025"                       # Belrise


@pytest.mark.parametrize("header, label", [
    ("For the year ended March 31st 2022-2023", "FY23"), ("Year ended March 31, 2022-23", "FY23"),           # Vibhor
    ("For the year ended March 31st 2021-2023", None)])                                                       # not one year
def test_a_year_ended_on_a_date_and_named_by_its_two_years(header, label):
    period = column_period((header,), statement="profit_and_loss")
    assert (period.label if period else None) == label


@pytest.mark.parametrize("label, statement, key", [
    ("Revenue From Operation", "profit_and_loss", "revenue_from_operations"),                                 # Rajnandini
    ("-Total outstanding dues of creditor to other than micro enterprises and small enterprises", "balance_sheet",
     "trade_payables_others")])                                                                               # GPT Healthcare
def test_the_same_line_in_an_issuers_own_grammar(label, statement, key):
    assert ranked_fields(label, LABELS, statement) == {f"financial.{key}": 0}
