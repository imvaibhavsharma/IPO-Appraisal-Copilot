"""Shares behind the basic EPS (s4_extract/eps_note.py): which line is the count, its scale, two sets, Tonbo p. 378."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract.eps_note import (
    FIELD,
    PROFIT,
    basic_counts,
    owners_profit,
    page_units,
    read_eps_notes,
    read_share_counts,
    share_count_pages,
)
from app.pipeline.s4_extract.period_basis import BasisStatement

TONBO = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo" / "rhp.pdf"
D = Decimal
C, S = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE
STATEMENTS = [BasisStatement(date(y, 3, 31), C, 329, f"audited consolidated financial statements {y}") for y in (2025, 2026)]
YEARS = ("For the year ended March 31, 2026", "For the year ended March 31, 2025")


def row(label, *cells, page=7):
    return Row(page, label, 50.0, list(cells) or ["", ""], [(10.0 * i, 1.0, 10.0 * i + 8, 9.0) for i in range(len(cells) or 2)])


def table(rows, *, columns=YEARS, above="Earnings per share"):
    return Table(7, 0, [7], (0, 0, 1, 1), [("Particulars",)] + [(c,) for c in columns], 1, [], None, [], rows, text_above=above)


def counts(rows, statements=STATEMENTS, **kw):
    res = read_share_counts(table(rows, **kw), statements)
    return {(c.period.label, c.value) for c in res.candidates if c.field_name == FIELD}, \
        [i.reason for i in res.issues if i.field_name == FIELD]


@pytest.mark.parametrize("label", [
    "Weighted average number of equity shares outstanding during the period/year",
    "Weighted average no. of equity shares outstanding (Nos.)",
    "Weighted Average number of Equity shares for basic EPS",
    "Weighted average number of equity shares in calculating basic and diluted EPS (B)",
    "Number of equity shares used for calculation of basic earnings per share",
    "Total Number of Shares for Calculation of EPS",
    "Denominator for earnings per share Weighted number of equity shares outstanding",
    "(ii) Weighted average number of equity shareholders for basic EPS",
])
def test_labels_of_the_count(label):
    got, issues = counts([row("Profit for the year", "508.80", "727.57"), row(label, "5,53,77,400", "5,43,83,000"),
                          row("Basic earnings per share (₹)", "9.19", "13.38"),
                          row("Diluted earnings per share (₹)", "9.10", "12.70")])
    assert got == {("FY26", D(55377400)), ("FY25", D(54383000))} and not issues


@pytest.mark.parametrize("label", [
    "Weighted average number of equity shares for diluted EPS",
    "Weighted average number of equity shares at the beginning of the year",
    "Add: Weighted average number of vested options over equity shares",
    "Effect of dilution: weighted average number of equity shares",
    "Weighted average number of optionally convertible preference shares",
    "Weighted average cost of acquisition per share, for the number of shares held",
    "Basic & Diluted Earnings per share * Notes: the weighted average nos. of equity shares used in the calculation",
    "Number of equity shares outstanding at the end of the year",
])
def test_lines_that_are_not_the_count(label):
    assert counts([row(label, "5,53,77,400", "5,43,83,000"), row("Basic EPS", "9.19", "13.38")]) == (set(), [])


def test_of_several_lines_the_total_above_the_basic_eps_is_read_and_the_diluted_block_is_not():
    rows = [row("Weighted average number of equity shares", "31,311,396", "27,956,368"),
            row("Add: Number of equity shares under bonus issue", "62,622,792", "55,912,736"),
            row("Total weighted average number of equity shares outstanding (B)*", "93,934,188", "83,869,104"),
            row("Restated basic earning per share (A/B)#", "28.00", "5.82"),
            row("Weighted average number of equity shares", "31,311,396", "27,956,368"),
            row("Total weighted average number of equity shares (D)*", "95,255,978", "88,402,094"),
            row("Restated diluted earnings per share (C/D)#", "27.61", "5.73")]
    assert [(at, label[:5]) for at, label in basic_counts(rows)] == [(2, "Total")]


def test_a_total_after_the_diluted_count_belongs_to_it():
    rows = [row("b) Weighted average number of equity shares outstanding during the year (Nos)", "2,500,000", "2,500,000"),
            row("Adjustment for bonus shares issued", "10,000,000", "10,000,000"),
            row("Total Number of Shares for Calculation of EPS", "12,500,000", "12,500,000"),
            row("d) Weighted average no. of equity shares for Dilutive EPS", "2,600,000", "2,600,000"),
            row("Total Number of Shares for Calculation of EPS", "12,600,000", "12,600,000"),
            row("Basic Earnings per share", "5.10", "4.00")]
    assert [at for at, _ in basic_counts(rows)] == [2]


def test_the_count_that_names_the_basic_eps_goes_before_its_parts():
    rows = [row("(b) Weighted average number of equity shares"),
            row("Weighted average number of equity shares", "113,861,317", "113,063,858"),
            row("Weighted average number of series A to series F3 CCPS", "1,126,117,162", "1,049,635,103"),
            row("Add: Weighted average number of vested options considered for EPS", "29,252,542", "25,936,245"),
            row("Weighted average number of shares for basic EPS (C)", "1,530,411,512", "1,449,815,697"),
            row("Weighted average number of shares for diluted EPS (D)", "1,542,948,743", "1,456,504,964"),
            row("Restated Earnings Per Share ***")]
    assert [at for at, _ in basic_counts(rows)] == [4]


def test_a_heading_gives_the_line_below_it():
    basic = [row("Weighted Average number of shares"), row("- Basic", "303,862,438", "303,822,994"),
             row("- Add : Dilutive impact of employee stock options", "543,990", "595,602"),
             row("- Diluted", "304,406,428", "304,418,596")]
    assert [at for at, _ in basic_counts(basic)] == [1]
    parts = [row("Weighted average number of equity shares (for basic)"),
             row("Opening number of equity shares", "1,02,744", "1,02,744"),
             row("Impact of Bonus and Split * #", "1,43,88,26,976", "1,43,88,26,976")]
    total = row("Diluted earnings per share (₹)", "1,43,89,29,720", "1,43,89,29,720")     # the next heading, beside the total
    assert [at for at, _ in basic_counts([*parts, total])] == [3]
    assert not basic_counts([*parts, row("", "1,43,89,29,721", "1,43,89,29,790")])          # it does not add them up


def test_the_scale_is_read_beside_the_count_and_never_assumed():
    label = "Weighted average number of equity shares{} for basic EPS"
    assert counts([row(label.format(" (in million)"), "93.41", "93.40")])[0] == {("FY26", D("93410000")), ("FY25", D("93400000"))}
    lakhs = counts([row(label.format(" (Nos. in lakhs)"), "450.33", "96.02")])[0]
    assert lakhs == {("FY26", D("45033000")), ("FY25", D("9602000"))}
    assert counts([row(label.format(""), "13,403,279.64", "-")])[0] == {("FY26", D("13403279.64"))}
    got, issues = counts([row(label.format(""), "45.74", "46.72")])
    assert got == set() and len(issues) == 2 and all("never assumed" in reason for reason in issues)


def test_figures_restated_for_a_bonus_issue_are_a_second_reading():
    """Mehta Hitech prints FY24 on 12,00,000 shares and again on 1,68,00,000: both are kept, for the resolver."""
    rows = [row("Weighted average number of Equity shares for basic EPS", "1,68,00,000", "12,00,000"),
            row("Restated Earnings per share"), row("- Basic", "11.03", "55.12"),
            row("Restated Earnings per share - Post issuance of bonus shares"),
            row("Weighted average number of Equity shares for basic EPS", "1,68,00,000", "1,68,00,000")]
    assert counts(rows)[0] == {("FY26", D(16800000)), ("FY25", D(1200000)), ("FY25", D(16800000))}


def test_a_count_headed_as_before_the_bonus_shares_is_left_out_where_the_other_stands_beside_it():
    """Behari Lal heads the two blocks of its statement; its note prints both counts under the same words."""
    eps, count = "Earnings per equity share of ₹10/- each", "Weighted average equity shares used in computing earnings per share"
    before = [row(f"{eps} (Without adjusting for bonus shares)"), row("- Basic ₹", "16.56", "67.82"),
              row(count), row("- Basic", "3,90,39,325", "78,07,865")]
    after = [row(f"{eps} (After adjusting for bonus shares)"), row("- Basic ₹", "16.56", "13.56"),
             row(count), row("- Basic", "3,90,39,325", "3,90,39,325")]
    note = [row("Weighted average number of equity shares in computing basic earning per share", "3,90,39,325", "78,07,865"),
            row("Basic earnings per share", "16.56", "67.82")]

    def read(*tables):
        return sorted((c.period.label, c.value) for c in read_eps_notes(map(table, tables), STATEMENTS).candidates)

    assert read([*before, *after], note) == [("FY25", D(39039325)), ("FY26", D(39039325)), ("FY26", D(39039325))]
    # with nothing beside it that says "after adjusting", the count is what the document prints
    assert read(before) == [("FY25", D(7807865)), ("FY26", D(39039325))]


def test_earning_per_share_and_diluted_earnings_per_share_is_both():
    """Lalithaa adds the bonus shares to line (b) and prints one count for both figures as line (d)."""
    rows = [row("(b) Weighted average number of equity shares considered after split of shares", "49,99,77,156", "2,38,08,436"),
            row("(c) Bonus shares issued subsequently", "-", "47,61,68,720"),
            row("(d) Weighted average number of equity shares considered for calculation of Earning per share and diluted "
                "earnings per share (b+c)", "49,99,77,156", "49,99,77,156"),
            row("(e) Basic Earnings per Share (Rs.)", "20.20", "7.29")]
    assert counts(rows)[0] == {("FY26", D(499977156)), ("FY25", D(499977156))}


COUNT = row("Weighted average number of equity shares for basic EPS", "5,53,77,400", "5,43,83,000")


@pytest.mark.parametrize("label, read", [
    ("Profit attributable to equity shareholders", True),
    ("(a) Net profit / (loss) after tax attributable to the equity shareholders of the Company", True),
    ("Profit for the period/ year attributable to the owners of the Group for basic earnings", True),
    ("Restated loss from continuing operations attributable to equity holders of the Holding Company", False),    # a part
    ("Profit attributable to equity holders adjusted for the effect of dilution", False),
    ("Restated profit attributable to equity and preference shareholders", False),
    ("Total comprehensive income attributable to owners of the Company", False),
    ("Profit after tax", False),                                    # it does not say whose
])
def test_the_profit_attributable_to_the_owners_behind_the_basic_eps(label, read):
    rows = [row(label, "(508.80)", "727.57"), COUNT, row("Basic earnings per share", "(9.19)", "13.38")]
    assert (owners_profit(rows, 1) == 0) is read


def test_the_first_line_of_the_block_is_the_profit_before_any_adjustment():
    """Sagar Defence prints the profit again as used for each figure; the diluted one is another amount."""
    rows = [row("Net profit after tax attributable to equity shareholders", "1,016.12", "879.03"),
            row("Profit attributable to the equity shareholders used in calculating basic earnings", "1,016.12", "879.03"),
            COUNT, row("Basic earnings per share", "0.70", "0.61"),
            row("Profit attributable to the equity shareholders used in calculating earnings", "1,016.12", "908.31"),
            row("Weighted average number of equity shares for diluted EPS", "5,53,77,400", "5,43,83,000"),
            row("Diluted earnings per share", "0.70", "0.60")]
    res = read_share_counts(table(rows), STATEMENTS, {7: "₹ million"})
    assert {(c.period.label, c.value, c.base_unit) for c in res.candidates if c.field_name == PROFIT} == {
        ("FY26", D("1016120000"), "₹"), ("FY25", D("879030000"), "₹")}


def test_the_unit_of_the_profit_is_printed_on_the_line_the_table_or_the_page_never_assumed():
    def read(label="Profit attributable to equity holders", unit=None, units=None):
        t = table([row(label, "508.80", "(7.57)"), COUNT, row("Basic EPS", "9.19", "(0.14)")])
        t.unit = unit
        res = read_share_counts(t, STATEMENTS, units)
        return ([c.value for c in res.candidates if c.field_name == PROFIT],
                [i.reason for i in res.issues if i.field_name == PROFIT])

    assert read(units={7: "₹ million"}) == ([D("508800000"), D("-7570000")], [])
    assert read("Profit attributable to equity holders (₹ in lakhs)", "₹ million") == ([D("50880000"), D("-757000")], [])
    values, issues = read(units={8: "₹ million"})                    # another page's note says nothing here
    assert not values and len(issues) == 2 and "no currency unit" in issues[0]
    # "Loss attributable to ..." over a figure that is not in brackets: its sign is not guessed
    values, issues = read("Loss attributable to equity holders", "₹ million")
    assert values == [D("-7570000")] and len(issues) == 1 and "says a loss" in issues[0]


@pytest.mark.parametrize("lines, unit", [
    (["(All amounts are in INR million, unless otherwise stated)", "36 Earnings per share"], "₹ million"),
    (["(₹ in lakhs, except for share data and, if otherwise stated)"], "₹ lakh"),
    (["All figures in ₹ millions unless otherwise stated", "(All amounts in ₹ lakhs unless otherwise stated)"], None),   # two
    (["The Company paid a dividend of ₹ 5 million during the year."], None),                                       # a sentence
    (["36 Earnings per share"], None),
])
def test_the_pages_note_for_all_amounts(lines, unit):
    words = [(40.0 + 60 * k, 20.0 + 12 * n, 90.0 + 60 * k, 29.0 + 12 * n, w, 0, 0, 0)
             for n, line in enumerate(lines) for k, w in enumerate(line.split())]
    assert page_units([(7, words)]) == ({7: unit} if unit else {})


def test_columns_headed_as_at_the_year_end_are_the_years_ending_then():
    rows = [row("Weighted average number of Equity shares for basic EPS (Nos.)", "12,50,50,000", "12,50,50,000")]
    got, issues = counts(rows, columns=("As at March 31, 2026", "As at March 31, 2025"))
    assert got == {("FY26", D(125050000)), ("FY25", D(125050000))} and not issues


def test_no_period_or_basis_is_an_issue_not_a_value():
    rows = [row("Weighted average number of equity shares", "5,53,77,400", "5,43,83,000")]
    assert counts(rows, columns=("Company A", "Company B")) == (set(), ["the periods of the columns are not read"])
    alone = BasisStatement(date(2024, 3, 31), ReportingBasis.STANDALONE, 329, "audited standalone financial statements 2024")
    got, issues = counts(
        rows, [*STATEMENTS, alone], columns=("For the year ended March 31, 2026", "For the year ended March 31, 2023")
    )
    assert got == {("FY26", D(55377400))} and len(issues) == 1 and "reporting basis of FY23 unknown" in issues[0]


def test_another_companys_note_and_pro_forma_figures_are_left_out():
    rows = [row("Weighted average number of equity shares", "5,53,77,400", "5,43,83,000")]
    tables = [table(rows, above="Pro forma earnings per share"), table(rows, above="Beta Metals Private Limited"), table(rows)]
    assert len(read_eps_notes(tables, STATEMENTS, issuer="Alpha Foods Limited").candidates) == 2


def words(*lines):
    return [(50.0 + 60 * i, 100.0 + 12 * n, 100.0 + 60 * i, 108.0 + 12 * n, w, 0, n, i)
            for n, line in enumerate(lines) for i, w in enumerate(line.split("|"))]


def test_pages_are_those_that_print_the_count_beside_figures():
    policy = words("Basic EPS is the profit divided by the weighted average number of equity shares outstanding")
    wrapped = words("Weighted average number of equity and|14,882,252,970|14,350,046,666", "preference shares at the year end")
    apart = words("Weighted average number of equity shares outstanding for", "|45.74|46.72|53.89", "computing the basic EPS (B)")
    assert share_count_pages([(1, policy), (2, wrapped), (3, apart), (4, words("Rent|1.20|1.10"))]) == (2, 3)


@pytest.mark.skipif(not TONBO.exists(), reason="Tonbo RHP not in data/raw")
def test_tonbo_rhp_page_378():
    import pymupdf

    from app.pipeline.s2_parse.tables import extract_tables
    data = TONBO.read_bytes()
    basis = [BasisStatement(date(2024, 3, 31), S, 342, "standalone"), *STATEMENTS,
             BasisStatement(date(2026, 6, 30), C, 329, "consolidated")]
    res = read_eps_notes(extract_tables(data, (378,)), basis)
    got = {(c.period.label, c.basis): c.value for c in res.candidates}
    assert got == {("3M ended 30-Jun-2026", C): D(55377400), ("FY26", C): D(55377400), ("FY25", C): D(54383000),
                   ("FY24", S): D(10947200)}
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for c in res.candidates:
            assert c.field_name == FIELD and c.raw_text in doc[378].get_text(clip=pymupdf.Rect(c.bbox) + (-2, -2, 2, 2))


@pytest.mark.parametrize("label", [
    "Weighted average number of Equity shares that will be issued upon conversion of CCPS outstanding",
    "# Calculation of Weighted Average Number of Equity Shares (in absolute number) Equity shares outstanding at the start",
])
def test_shares_still_to_come_and_the_calculations_own_lines_are_no_count(label):
    assert counts([row(label, "367,299,864", "308,002,226")])[0] == set()


USED = "Profit attributable to the equity holders of the Group used in calculating {} earnings per share"


def test_the_owners_profit_from_the_pair_used_for_the_two_earnings_per_share():
    """Inventurus prints no plain line: only where nothing was adjusted for dilution is the figure the owners' profit."""
    rows = [row(USED.format("basic"), "1,016.12", "879.03"), row(USED.format("diluted"), "1,016.12", "908.31"),
            COUNT, row("Basic earnings per share", "0.70", "0.61")]
    res = read_share_counts(table(rows), STATEMENTS, {7: "₹ million"})
    assert {(c.period.label, c.value) for c in res.candidates if c.field_name == PROFIT} == {("FY26", D("1016120000"))}
    assert [i.field_name for i in res.issues] == [PROFIT]


@pytest.mark.parametrize("label", ["Less: Profit attributable to restricted shareholders",
                                   "Profit attributable to holders of restricted shares"])
def test_the_part_of_some_shareholders_is_not_the_owners_profit(label):
    rows = [row(label, "508.80", "727.57"), COUNT, row("Basic earnings per share", "9.19", "13.38")]
    assert owners_profit(rows, 1) is None
