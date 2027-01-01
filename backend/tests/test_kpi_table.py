"""Printed KPI reader (s4_extract/kpi_table.py): ROE and ROCE as printed, labels, units guard, real RHP."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table
from app.pipeline.s4_extract.kpi_table import _field_for, _label_text, read_kpi_table, read_kpi_tables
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


def test_ebitda_printed_only_without_other_income_is_read_and_says_so():
    """Shadowfax prints no other EBITDA; where a document prints both, the one under that name alone is read."""
    alone = row("5", "EBITDA (excluding other income)", "₹ million", "643.37", "561.86", "(1,134.69)")
    got = {c.period.label: (c.value, c.notes) for c in read_kpi_tables([table([alone])], STATEMENTS).candidates}
    assert got["FY24"] == (D("-1134690000"), ("printed as EBITDA excluding other income",)) and len(got) == 3
    both = table([alone, row("6", "EBITDA", "₹ million", "784.95", "NA", "(1,057.01)")])
    got = {c.period.label: (c.value, c.notes) for c in read_kpi_tables([both], STATEMENTS).candidates}
    assert got == {"FY26": (D("784950000"), ()), "FY24": (D("-1057010000"), ())}                  # never mixed, FY25 stays empty
    apart = [table([alone]), table([row("6", "EBITDA", "₹ million", "784.95", "857.12", "(1,057.01)")])]
    assert all(not c.notes for c in read_kpi_tables(apart, STATEMENTS).candidates)
    own = read_kpi_tables([apart[1]], STATEMENTS).candidates                      # read from the statements' sections
    assert not read_kpi_tables([apart[0]], STATEMENTS, own=own).candidates
    for label in ("EBITDA margin (excluding other income)", "Adjusted EBITDA (excluding other income)"):
        assert _field_for(_label_text([label])) is None


def test_a_cell_that_is_not_one_number_is_an_issue_and_na_gives_nothing():
    res = read_kpi_table(table([row("9", "ROCE", "%", "27.41 / 28", "NA", "67.76")]), STATEMENTS)
    assert [c.period.label for c in res.candidates] == ["FY24"]
    assert len(res.issues) == 1 and "not one number" in res.issues[0].reason


@pytest.mark.parametrize("label, field", [
    ("Networth", "financial.net_worth"),
    ("Net worth, as restated and consolidated", "financial.net_worth"),
    ("Net worth, as restated4", "financial.net_worth"),                       # a footnote number on the word
    ("Net worth (on a restated & consolidated basis)(iv)", "financial.net_worth"),
    ("Restated Net Worth (D)(3)", "financial.net_worth"),
    ("Net worth attributable to owners of the Company", "financial.net_worth"),
    ("Closing Net Worth", "financial.net_worth"),
    ("Net Worth (IV = I - II - III)", "financial.net_worth"),
    ("Net Worth**** (J = H I)", "financial.net_worth"),                       # the formula lost its sign
    ("Net worth (₹)", "financial.net_worth"),
    ("7. Net worth in ₹ million", "financial.net_worth"),
    ("ROCE7", "financial.roce_printed"),
    ("Return on Average Capital Employed (RoCE) (P = E/ (average of O between two years or", "financial.roce_printed"),
    ("Return on average capital employed (RoACE)(11)", "financial.roce_printed"),
    ("Return on Average Equity (RoAE) (%)", "financial.roe_printed"),                               # Belrise
    ("Return on average equity(8) (“ROE”) (%)", "financial.roe_printed"),                           # the short name in quotes
    ("Reported ROE (based on Opening Equity) (20)*^", None),
    ("EBITDA (A+B-C)", "financial.ebitda"),
    ("Tangible Net Worth (III = I – II)", None),
    ("Average Networth(II)", None),
    ("Opening net worth (B)", None),
    ("Net worth at the beginning", None),
    ("Net Worth (Including NCI) (I)", None),                                  # not the owners' share alone
    ("Net Debt to Net Worth (K = E/J)", None),
    ("Operating EBITDA2", None),
    ("Adjusted Return on Capital Employed (R=C/Q)", None),
])
def test_the_whole_label_must_name_the_indicator(label, field):
    assert _field_for(_label_text([label])) == field


def test_a_date_alone_is_the_date_for_net_worth_and_the_period_ending_then_for_a_return():
    columns = [("KPIs",), ("Unit million)",), ("June 30, 2026",), ("Fiscal 2026",), ("As of March 31, 2025",)]
    t = Table(7, 0, [7], (0, 0, 1, 1), columns,
              1, [], None, [], [row("ROCE7", "%", "0.72%*", "22.21%", "29.29%"),
                                row("Net worth9", "₹ (in million)", "8,054.88", "8,041.73", "6,486.82")])
    res = read_kpi_table(t, [*STATEMENTS, BasisStatement(date(2026, 6, 30), C, 329, "consolidated ... June 30, 2026")])
    assert not res.issues
    assert {(c.field_name, c.period.label): c.value for c in res.candidates} == {
        ("financial.roce_printed", "3M ended 30-Jun-2026"): D("0.0072"), ("financial.roce_printed", "FY26"): D("0.2221"),
        ("financial.roce_printed", "FY25"): D("0.2929"),
        ("financial.net_worth", "As at 30-Jun-2026"): D("8054880000"),
        ("financial.net_worth", "As at 31-Mar-2026"): D("8041730000"),
        ("financial.net_worth", "As at 31-Mar-2025"): D("6486820000")}


def test_a_return_as_of_a_day_that_ends_no_period_is_an_issue():
    t = Table(7, 0, [7], (0, 0, 1, 1), [("Particulars",), ("As at March 31, 2026",), ("As at June 15, 2026",)], 1, [], None, [],
              [row("ROCE", "22.21%", "3.10%")])
    res = read_kpi_table(t, [*STATEMENTS, BasisStatement(date(2026, 6, 15), C, 329, "consolidated ... June 15, 2026")])
    assert [c.period.label for c in res.candidates] == ["FY26"]
    assert len(res.issues) == 1 and "no period ends on 15 Jun 2026" in res.issues[0].reason


def test_pro_forma_indicators_are_not_the_issuers_own():
    own = row("1", "EBITDA", "₹ million", "4,123.84", "3,093.98", "NA#")
    forma = row("1", "EBITDA", "₹ million", "4,344.87", "3,837.56", "")
    own.groups, forma.groups = ["Financial KPIs based on Restated Information"], ["Financial KPIs based on Pro Forma Information"]
    res = read_kpi_table(table([own, forma]), STATEMENTS)
    assert [c.value for c in res.candidates] == [D("4123840000"), D("3093980000")] and not res.issues     # "NA#": no figure
    titled = table([row("1", "EBITDA", "₹ million", "4,344.87", "3,837.55", "")])
    titled.text_above = "Unaudited Pro Forma Consolidated Financial Information\n(in ₹ million, except percentages)"
    assert not read_kpi_tables([titled], STATEMENTS).candidates
    titled.text_above = "The pro forma figures are on page 412.\nRestated Consolidated Financial Information"
    assert len(read_kpi_tables([titled], STATEMENTS).candidates) == 2


def test_a_table_headed_with_another_companys_name_is_left_alone():
    ours, peer = table([row("9", "ROCE", "%", "27.41", "14.54", "67.76")]), table([row("9", "ROCE", "%", "1.00", "2.00", "3.00")])
    ours.text_above = "Our Company is a depository participant of\nCentral Depository Services Limited (CDSL). Our KPIs follow."
    peer.text_above = "Key performance indicators of our listed peers\nFor Example Breweries Limited"
    res = read_kpi_tables([ours, peer], STATEMENTS, issuer="Sample Foods Limited")
    assert [c.value for c in res.candidates] == [D("0.2741"), D("0.1454"), D("0.6776")]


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
    stub = next(c for c in res.candidates if c.field_name == "financial.roe_printed" and c.period.label == "3M ended 30-Jun-2026")
    assert "not annualised" in stub.notes                            # printed "(4.31%)*": a stub, as printed


def test_a_listed_peers_indicators_under_nothing_but_its_name_are_left_alone():
    """LG prints "Havells", "Voltas" and "Blue Star" alone above a table each, after its own indicators."""
    def one(above):
        t = table([row("9", "ROCE", "%", "27.41", "14.54", "67.76")])
        t.text_above = above
        return t

    ours, first = (
        one("Our Operating and Financial Metrics\nMetric"),
        one("companies comparable to our businesses in size:\nHavells\nMetric"),
    )
    read = read_kpi_tables(
        [ours, first, one("Blue Star\nMetric"), one("Example\nMetric")], STATEMENTS, issuer="Example Electronics Limited"
    )
    assert len(read.candidates) == 6                                                  # the issuer's own, twice
    assert len(read_kpi_tables([one("Blue Star\nMetric")], STATEMENTS, issuer="Example Electronics Limited").candidates) == 3
    # the end of a sentence is nobody's name (Atomberg)
    sentence = one("such other duration as required under the SEBI\nICDR Regulations.\nMetric")
    follows = one("companies comparable to our businesses in size:\nHavells\nMetric")
    assert len(read_kpi_tables([follows, sentence], STATEMENTS, issuer="Example Electronics Limited").candidates) == 3


def test_an_indicator_table_without_a_unit_takes_it_from_the_statements_that_print_its_figures():
    ends = {2: date(2026, 3, 31), 3: date(2025, 3, 31), 4: date(2024, 3, 31)}
    rows = [row("1", "Revenue from operations", "", "1,000.10", "800.20", "600.30"),
            row("2", "EBITDA", "", "90.10", "80.20", "70.30")]
    printed = {(end, x): {"₹ million": 82} for end, x in zip(ends.values(), ("1,000.10", "800.20", "600.30"), strict=True)}

    def read(units):
        res = read_kpi_tables([table(rows)], STATEMENTS, units=units)
        return [(c.value, c.notes) for c in res.candidates if c.field_name == "financial.ebitda"], res.issues

    got, _ = read(printed)
    assert [v for v, _ in got] == [90100000, 80200000, 70300000]
    assert all("the same figures stand in ₹ million on PDF page 83" in " ".join(notes) for _, notes in got)
    none, issues = read({k: v for k, v in list(printed.items())[:2]})        # two figures prove nothing
    assert not none and "no currency unit" in issues[0].reason
    two_units = {**printed, (ends[4], "600.30"): {"₹ lakh": 90}}
    assert not read(two_units)[0]


def test_a_return_printed_in_times_is_that_ratio():
    """Waterways prints "Return on equity (ROE) | Times | 0.92"; page 305 heads the same figures "RoNW (%)"."""
    res = read_kpi_table(table([row("1", "Return on equity (ROE)(vi)", "Times", "0.92", "3.94", "2.17"),
                                row("2", "ROCE", "x", "1.14", "5.03", "0.62")]), STATEMENTS)
    assert {(c.field_name, c.period.label): (c.value, c.unit_as_printed) for c in res.candidates} == {
        ("financial.roe_printed", p): (D(v), "times") for p, v in (("FY26", "0.92"), ("FY25", "3.94"), ("FY24", "2.17"))}
    assert len(res.issues) == 3                                       # "x" beside a return is not a unit we know


def test_an_roe_of_the_documents_own_definition_and_the_return_on_net_worth_beside_it():
    """Clean Max prints "Reported ROE (based on Average Equity) (19,21)", one on opening equity and a RoNW."""
    ronw = row("3", "Return on Net Worth (%)", "%", "9.10", "8.10", "7.10")
    average = row("1", "Reported ROE (based on Average Equity) (19,21)*^", "%", "1.27%", "(2.04%)", "(5.28%)")
    opening = row("2", "Reported ROE (based on Opening Equity) (20)*^", "%", "1.52%", "(2.56%)", "(5.18%)")
    got = read_kpi_tables([table([average, opening, ronw])], STATEMENTS)
    assert {(c.field_name, c.period.label): c.value for c in got.candidates} == {
        ("financial.roe_printed", "FY26"): D("0.0127"), ("financial.roe_printed", "FY25"): D("-0.0204"),
        ("financial.roe_printed", "FY24"): D("-0.0528")}
    alone = read_kpi_tables([table([opening, ronw])], STATEMENTS)
    assert not alone.candidates and "of the document's own definition" in alone.issues[0].reason
    only = read_kpi_tables([table([ronw])], STATEMENTS)                                    # no ROE at all: it stands for it
    assert [c.value for c in only.candidates] == [D("0.0910"), D("0.0810"), D("0.0710")]


def test_the_figure_of_a_column_we_cannot_date_is_no_part_of_the_label():
    """Stallion heads its first column "Sep-24" and nothing more: that figure is left alone, the years are read."""
    t = table([row("RoE 9", "12.31%", "12.54%", "13.79%", "34.64%")], units=("Particulars", "Sep-24"))
    got = read_kpi_table(t, STATEMENTS)
    assert [(c.period.label, c.value) for c in got.candidates] == [
        ("FY26", D("0.1254")), ("FY25", D("0.1379")), ("FY24", D("0.3464"))] and not got.issues


def test_a_growth_rate_column_that_names_its_years_is_no_period():
    """Central Mine: "CAGR (%) (Fiscal 2023 – Fiscal 2025)" beside the years; another column with a year is not known."""
    roce = row("", "Return on average capital employed(7) (“ROCE”) (%)", "%", "48.6%", "52.2%", "33.2%", "-")
    def read(last):
        t = table([roce])
        return read_kpi_table(replace(t, columns=[*t.columns, (last,)]), STATEMENTS)
    assert [c.value for c in read("CAGR (%) (Fiscal 2023 – Fiscal 2025)").candidates] == [D("0.486"), D("0.522"), D("0.332")]
    assert not read("Peer average 2025").candidates


def test_serial_numbers_between_the_two_lines_of_a_label():
    """Knack centres the number on a label of two lines: "Return on capital / 9 / employed (RoCE)"."""
    lines = [row("", "Revenue from 1 Operations", "₹ million", "9", "9", "9"), row("", "Revenue 2 Growth", "%", "9", "9", "9"),
             row("", "3 Gross Profit", "₹ million", "9", "9", "9"),
             row("", "Return on capital 4 employed (RoCE)", "%", "46.71", "50.36", "45.42")]
    for r in lines:
        r.label, r.cells[0] = r.cells[0], ""
    got = {c.period.label: c.value for c in read_kpi_table(table(lines), STATEMENTS).candidates if "roce" in c.field_name}
    assert got == {"FY26": D("0.4671"), "FY25": D("0.5036"), "FY24": D("0.4542")}
    lines[1].label = "Revenue Growth"                                 # not a count from 1: the numbers stay
    assert not [c for c in read_kpi_table(table(lines), STATEMENTS).candidates if "roce" in c.field_name]


def test_indicators_beside_a_revenue_that_is_not_the_issuers_are_another_companys():
    """Indiqube prints Awfis' indicators under a name that stands at the foot of the page before."""
    from dataclasses import replace
    mine = table([row("1", "Revenue from operations", "₹ million", "1,000.10", "800.20", "600.30"),
                  row("2", "ROCE", "%", "27.41", "14.54", "9.76")])
    first = read_kpi_tables([mine], STATEMENTS).candidates[0]
    own = [replace(first, field_name="financial.revenue_from_operations", period=p, value=D(v)) for p, v in zip(
        [c.period for c in read_kpi_tables([mine], STATEMENTS).candidates if "roce" in c.field_name],
        ("1000100000", "800200000", "600300000"), strict=True)]

    def roce(*revenue):
        t = table([row("1", "Revenue from operations", "₹ million", *revenue), row("2", "ROCE", "%", "11.11", "12.12", "13.13")])
        return len([c for c in read_kpi_tables([t], STATEMENTS, own=own).candidates if "roce" in c.field_name])

    assert roce("1,000.10", "800.20", "600.30") == 3
    assert roce("100.01", "80.02", "60.03") == 3                          # the same revenue in crore
    assert roce("5,453.00", "4,111.00", "2,787.00") == 0                 # nobody's but the peer's
    assert roce("5,453.00", "800.20", "2,787.00") == 3                   # one year is the issuer's: left to the reviewer
