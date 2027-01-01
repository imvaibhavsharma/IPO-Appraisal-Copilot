"""Totals a statement does not print (s4_extract/added_up.py) and lines printed under another name: each labelled."""

from datetime import date
from decimal import Decimal

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract.period_basis import BasisStatement
from app.pipeline.s4_extract.table_reader import read_table

D = Decimal
C = ReportingBasis.CONSOLIDATED
STATEMENTS = [BasisStatement(date(y, 3, 31), C, 9, "restated consolidated financial information") for y in (2025, 2026)]
BALANCE = "Restated consolidated statement of assets and liabilities"


def row(label, *cells, page=5):
    return Row(page, label, 77.0, list(cells), [(10.0 * i, 1.0, 10.0 * i + 8, 9.0) for i in range(len(cells))])


def table(rows, title="Restated consolidated statement of profit and loss"):
    heads = ("As at March 31, 2026", "As at March 31, 2025") if title == BALANCE else (
        "For the year ended March 31, 2026", "For the year ended March 31, 2025")
    return Table(5, 0, [5], (0, 0, 1, 1), [("Particulars",), *[(h,) for h in heads]], 1, [], "₹ million", [], rows,
                 text_above=title)


def read(rows, field, **kw):
    """{fiscal year's last digit pair: (value in ₹ million, text, notes)} of one field."""
    out = read_table(table(rows, **kw), STATEMENTS).candidates
    return {c.period.label[-2:]: (c.value / 10**6, c.raw_text, c.notes) for c in out if c.field_name == field}


TAX = "financial.total_tax_expense"


def test_tax_without_a_printed_total_is_added_up_where_the_profits_prove_it():
    """Powerica prints its taxes line by line and no total; the profit after tax follows."""
    rows = [row("Restated Profit Before Tax", "340.71", "185.85"), row("Tax Expense", "", ""),
            row("Current Tax", "76.17", "32.76"), row("Deferred Tax Charge / (Credit)", "38.43", "57.32"),
            row("MAT Credit Entitlement", "-", "(32.54)"), row("MAT Credit Entitlement of Earlier Years", "-", "21.86"),
            row("Restated Profit After Tax", "226.11", "106.45")]
    got = read(rows, TAX)
    assert {k: v[:2] for k, v in got.items()} == {"26": (D("114.60"), "76.17 + 38.43 + - + -"),
                                                  "25": (D("79.40"), "32.76 + 57.32 + (32.54) + 21.86")}
    assert all(notes[-1].startswith("added up: no total is printed") for _, _, notes in got.values())
    (c,) = [c for c in read_table(table(rows), STATEMENTS).candidates if c.field_name == TAX and c.period.label == "FY26"]
    assert c.page_index == 5 and c.bbox == (0.0, 1.0, 8.0, 9.0)                  # the box round its parts


def test_tax_is_not_added_up_where_the_profits_do_not_prove_it_or_a_total_is_printed():
    before, after = row("Profit before tax", "100.00", "50.00"), row("Profit for the year", "74.00", "40.00")
    parts = [row("Current tax", "20.00", "9.00"), row("Deferred tax", "5.00", "1.00")]
    assert set(read([before, *parts, after], TAX)) == {"25"}                     # 100 - 25 is not 74
    twice = [row("Current tax", "20.00", "9.00"), row("- for the year's tax", "20.00", "9.00")]
    assert read([before, *twice, after], TAX) == {}
    other = [*parts, row("Share of profit of associates", "1.00", "-")]
    assert read([before, *other, row("Profit for the year", "76.00", "40.00")], TAX) == {}
    total = [row("Total tax expense", "25.00", "10.00"), row("Profit for the year", "75.00", "40.00")]
    printed = read([before, *parts, *total], TAX)
    assert printed["26"] == (D("25.00"), "25.00", ())                            # printed: read as it stands


LIABILITIES = "financial.total_liabilities"


def test_total_liabilities_are_added_up_where_the_balance_sheet_proves_them():
    rows = [row("Total assets", "3,000.00", "2,000.00"), row("Total equity", "1,500.00", "900.00"),
            row("Total non-current liabilities", "700.50", "500.00"), row("Total current liabilities", "799.50", "400.00"),
            row("Total equity and liabilities", "3,000.00", "2,000.00")]
    got = read(rows, LIABILITIES, title=BALANCE)
    assert got["26"][:2] == (D("1500.00"), "700.50 + 799.50") and got["26"][2][-1].startswith("added up")
    assert set(got) == {"26"}                                                    # 900 + 900 is not 2,000 in FY25
    held = [*rows[:4], row("Liabilities held for sale", "-", "200.00"), rows[4]]
    assert set(read(held, LIABILITIES, title=BALANCE)) == {"26"}
    printed = [*rows[:4], row("Total liabilities", "1,500.00", "1,100.00"), rows[4]]
    assert read(printed, LIABILITIES, title=BALANCE)["25"] == (D("1100.00"), "1,100.00", ())


OTHER = "financial.other_equity"


def test_other_equity_is_added_up_from_the_lines_under_its_heading():
    """PNGS Reva prints only what it is made of; SEDEMAC prints the preference shares' equity part beside the reserves."""
    made_of = [row("Equity share capital", "218.66", "48.59"), row("Other Equity", "", ""),
               row("-Retained Earnings", "1,725.39", "1,524.06"), row("-Capital reserve", "(740.97)", "(570.74)"),
               row("Total Equity", "1,203.08", "1,001.91")]
    got = read(made_of, OTHER, title=BALANCE)
    assert (got["26"][0], got["25"][0]) == (D("984.42"), D("953.32")) and got["26"][1] == "1,725.39 + (740.97)"
    assert read([*made_of[:4], row("Total Equity", "1,303.08", "1,001.91")], OTHER, title=BALANCE).keys() == {"25"}

    beside = [row("Equity share capital", "437.37", "0.11"), row("Other equity", "", ""),
              row("- Equity component of preference shares", "-", "0.85"), row("- Reserves and surplus", "3,667.43", "1,240.26"),
              row("Total equity", "4,104.80", "1,241.22")]
    got = read(beside, OTHER, title=BALANCE)
    assert got["26"] == (D("3667.43"), "3,667.43", ())                           # the reserves are the whole of it: as printed
    assert got["25"][:2] == (D("1241.11"), "0.85 + 1,240.26") and got["25"][2][-1].startswith("added up")
    assert not [i for i in read_table(table(beside, title=BALANCE), STATEMENTS).issues if i.field_name == OTHER]

    minority = [*made_of[:4], row("Equity attributable to owners of the company", "1,203.08", "1,001.91"),
                row("Non-controlling interests", "10.00", "5.00"), row("Total Equity", "1,213.08", "1,006.91")]
    assert read(minority, OTHER, title=BALANCE)["26"][0] == D("984.42")


def test_partners_capital_is_the_share_capital_of_a_former_partnership_and_says_so():
    share = "financial.equity_share_capital"
    got = read([row("Equity Share Capital/ Partner’s capital", "218.66", "48.59"), row("Total Equity", "1", "2")], share,
               title=BALANCE)
    assert got["25"] == (D("48.59"), "48.59", ("printed as “Equity Share Capital/ Partner’s capital”",))
    partners, total = row("Partners' Capital", "-", "48.59"), row("Total Equity", "1", "2")
    assert read([partners, total], share, title=BALANCE)["25"][0] == D("48.59")
    both = read([row("Equity share capital", "100.00", "-"), partners, total], share, title=BALANCE)
    assert both["26"][2] == ()                                                   # its own name is read first
    assert read([row("Partners' current account", "218.66", "48.59"), total], share, title=BALANCE) == {}


def test_trade_and_unbilled_receivables_printed_as_one_line_are_read_and_say_so():
    trade = "financial.trade_receivables"
    one = row("(a) Trade receivables & unbilled receivables", "1,447.13", "1,068.14")
    got = read([row("Current assets", "", ""), one, row("Total assets", "9", "8")], trade, title=BALANCE)
    assert got["26"] == (D("1447.13"), "1,447.13", ("printed as “(a) Trade receivables & unbilled receivables”",))
    named = row("Trade receivables", "1,000.00", "900.00")
    own = read([row("Current assets", "", ""), named, one, row("Total assets", "9", "8")], trade, title=BALANCE)
    assert own["26"] == (D("1000.00"), "1,000.00", ())                           # the line of its own name comes first
    assert read([row("Unbilled receivables", "1.00", "2.00"), row("Total assets", "9", "8")], trade, title=BALANCE) == {}
