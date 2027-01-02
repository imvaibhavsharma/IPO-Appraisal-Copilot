"""Layouts and wordings that the checks of 1 January 2027 on unread RHPs showed (docs/evaluation-report.md §5.1): each test
prints the lines of one issuer as its prospectus does, and what must be read, or refused, from them."""

from datetime import date
from decimal import Decimal

import pytest

from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import Row, Table, _header_extent, _label_columns, merge_wrapped
from app.pipeline.s4_extract.eps_note import read_eps_notes
from app.pipeline.s4_extract.kpi_table import (
    ROCE,
    ROE,
    _SIDE_COLUMN,
    _field_for,
    _label_text,
    may_print_kpis,
    read_kpi_table,
)
from app.pipeline.s4_extract.period_basis import BasisStatement, basis_by_period, basis_disagreements, find_basis_statements
from app.pipeline.s4_extract.table_reader import (
    another_company,
    canonical_label,
    column_period,
    load_row_labels,
    part_of_it,
    pro_forma,
    ranked_fields,
    read_table,
    read_tables,
)
from app.pipeline.s4_extract.text_fields import TextPage, extract_document
from app.pipeline.s5_validate.normalise import parse_number
from app.pipeline.s5_validate.resolver import _text

D = Decimal
C = ReportingBasis.CONSOLIDATED
LABELS = load_row_labels()
STATEMENTS = [BasisStatement(date(y, 3, 31), C, 329, "audited consolidated financial statements") for y in (2025, 2026)]
PROFIT, BALANCE = "Restated consolidated statement of profit and loss", "Restated consolidated balance sheet"
CASH, OTHER = "Restated consolidated statement of cash flows", "Reconciliation of net debt"
F = "financial."


def row(label, *cells, page=5):
    return Row(page, label, 77.0, list(cells), [(10.0 * i, 1.0, 10.0 * i + 8, 9.0) for i in range(len(cells))])


def table(rows, title=PROFIT, columns=None, unit="₹ million"):
    lead = "As at" if title == BALANCE else "For the year ended"
    heads = columns or (f"{lead} March 31, 2026", f"{lead} March 31, 2025")
    return Table(5, 0, [5], (0, 0, 1, 1), [("Particulars",), *[(h,) for h in heads]], 1, [], unit, [], rows, text_above=title)


def read(rows, field, title=PROFIT, **kw):
    """The values of one field, newest year first, as printed in ₹ million."""
    out = read_table(table(rows, title, **kw), STATEMENTS).candidates
    return [c.value / 10**6 for c in sorted(out, key=lambda c: c.period.end, reverse=True) if c.field_name == F + field]


def words(*lines):
    out = []
    for n, line in enumerate(lines):
        x = 50.0
        for k, w in enumerate(line.split()):
            out.append((x, 100.0 + 12 * n, x + 6 * len(w), 110.0 + 12 * n, w, n, 0, k))
            x += 6 * len(w) + 6
    return out


def text(*lines, section="Cover page", index=0):
    """{field: value} read from one page of an RHP."""
    return {c.field_name: c.value for c in extract_document("rhp", [TextPage(index, section, words(*lines))]).candidates}


# --- labels ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("label, field, statement", [
    ("NET CASH FLOW FROM OPERATING ACTIVITES (A)", "cfo", "cash_flow"),                                 # Indo Farm
    ("Cash generated from & Used in Operating Activities after tax paid", "cfo", "cash_flow"),          # Garuda
    ("Revenue: Revenues from operations", "revenue_from_operations", "profit_and_loss"),                # Gopal
    ("Revenue from operations (gross)", "revenue_from_operations", "profit_and_loss"),                  # Saraswati
    ("Total tax expense for the year", "total_tax_expense", "profit_and_loss"),                         # Ecos
    ("Profit/ (Loss) for the year, net of tax from continuing operations", "pat", "profit_and_loss"),   # RBZ
    ("Total oustanding dues to creditors other than micro enterprises and small enterprises",
     "trade_payables_others", "balance_sheet"),                                                         # BLS E-Services
    ("-Due to Other then Micro and Small Enterprise", "trade_payables_others", "balance_sheet"),        # SRM
    ("enterprises; (B) total outstanding dues of creditors other than micro enterprises and small enterprises.",
     "trade_payables_others", "balance_sheet"),                                                         # JNK
])
def test_labels_as_other_issuers_word_them(label, field, statement):
    assert F + field in ranked_fields(label, LABELS, statement)


def test_labels_that_name_another_line_are_not_read():
    other = "other_financial_information"
    assert not ranked_fields("Non-current borrowings (including non-current lease liabilities) (II)", LABELS, other)     # Kross
    assert ranked_fields("Non-current borrowings (II)", LABELS, other)
    assert canonical_label("Cash flow from investing activities") == "cash flow from investing activities"
    assert not ranked_fields("Net cash generated from operations after tax paid", LABELS, "cash_flow")


def test_dues_to_others_right_below_those_to_small_enterprises():
    rows = [row("Trade payables", "", ""), row("Total outstanding dues of micro and small enterprises", "169.10", "190.53"),
            row("Total outstanding dues to others", "12,924.57", "10,670.57"), row("Total assets", "90,000", "80,000")]
    assert read(rows, "trade_payables_others", BALANCE) == [D("12924.57"), D("10670.57")]                # Emcure


def test_dues_towards_others_below_the_heading_run_into_its_first_line():
    """Saraswati."""
    rows = [row("(ii) Trade Payables (A) Towards micro and small enterprises", "115.76", "189.03"),
            row("(B) Towards others", "832.21", "895.51"), row("(iii) Others", "0.10", "2.33"),
            row("Total assets", "9,000", "8,000")]
    assert read(rows, "trade_payables_others", BALANCE) == [D("832.21"), D("895.51")]


# --- totals ------------------------------------------------------------------------------------------------------------
def test_totals_marked_only_with_a_letter_are_read_where_the_lines_add_up():
    """Indo Farm: "Total A" below the income, "Total B" below the expenses."""
    rows = [row("INCOME", "", ""), row("Revenue from operations", "3,752.32", "3,707.59"), row("Other income", "7.21", "10.59"),
            row("Total A", "3,759.53", "3,718.18"), row("Expenses", "", ""), row("Raw Material Consumed", "2,184.85", "2,183.94"),
            row("Finance Cost", "283.09", "276.43"), row("Total B", "2,467.94", "2,460.37"),
            row("Profit before tax (A-B)", "1,291.59", "1,257.81")]
    assert read(rows, "total_income") == [D("3759.53"), D("3718.18")]
    assert read(rows, "total_expenses") == [D("2467.94"), D("2460.37")]
    wrong = [*rows[:3], row("Total A", "3,759.53", "3,800.00"), *rows[4:]]
    assert read(wrong, "total_income") == []                # not the sum in one column: nothing is taken for it


def test_a_total_above_the_finance_costs_is_not_all_the_expenses():
    rows = [row("Revenue from operations", "100", "90"), row("Expenses", "", ""), row("Purchases", "40", "30"),
            row("Salaries", "20", "20"), row("Total", "60", "50"), row("Finance costs", "5", "5"),
            row("Profit before tax", "35", "35")]
    assert read(rows, "total_expenses") == []


def test_total_liabilities_equal_to_the_total_assets_are_the_grand_total_however_the_commas_stand():
    """Nova Agritech: "Total Liabilities 18078.33" under "Total Assets 18,078.33" is the total with the equity."""
    rows = [row("Total Assets", "19,637.25", "18,078.33"), row("Total Equity", "7423.08", "6387.97"),
            row("Total Non-current Liabilities", "1367.53", "1796.02"), row("Total Current Liabilities", "10846.64", "9894.34"),
            row("Total Liabilities", "19637.25", "18078.33")]
    assert read(rows, "total_liabilities", BALANCE) == [D("12214.17"), D("11690.36")]                     # added up instead


def test_one_misprinted_total_does_not_hide_the_others():
    """RBZ prints no words beside its totals, one of them as "2.310.88": the other years' figures say what the row is."""
    rows = [row("Total assets", "100.00", "90.00"), row("Liabilities", "", ""), row("Non-current liabilities", "", ""),
            row("Borrowings", "20.00", "10.00"), row("Lease liabilities", "--", "5.00"), row("", "2.0.00", "15.00"),
            row("Current liabilities", "", ""), row("Borrowings", "30.00", "20.00"), row("Provisions", "1.00", "--"),
            row("", "31.00", "20.00"), row("Total equity and liabilities", "100.00", "90.00")]
    assert read(rows, "total_current_liabilities", BALANCE) == [D("31.00"), D("20.00")]
    assert read(rows, "total_non_current_liabilities", BALANCE) == []                # one proven column is not enough


def test_two_dashes_are_nil():
    assert parse_number("--").value == 0


def test_the_owners_profit_is_the_years_where_nobody_else_has_a_share():
    """Gopal: one profit line only, "Profit after tax is attributable to owners of the company"."""
    head = [row("Revenue from operations", "13,946.53", "13,521.61"), row("Profit before tax", "1,518.48", "540.56"),
            row("Total tax expense", "394.79", "125.18")]
    label = "Profit after tax is attributable to owners of the company"
    assert read([*head, row(label, "1,123.69", "415.38")], "pat") == [D("1123.69"), D("415.38")]
    assert read([*head, row(label, "1,100.00", "415.38")], "pat") == []                  # a minority has the rest


def test_a_total_tax_without_a_heading_over_its_lines():
    """Jyoti prints the taxes right below the profit before tax, and their sum without words."""
    rows = [row("Revenue from operations", "900", "800"), row("Profit before tax", "100.00", "90.00"),
            row("Current tax", "20.00", "15.00"), row("Deferred tax", "(5.00)", "5.00"), row("", "15.00", "20.00"),
            row("Profit for the year", "85.00", "70.00")]
    assert read(rows, "total_tax_expense") == [D("15.00"), D("20.00")]


def test_taxes_called_by_their_year_are_added_up():
    """Garuda: "Tax Expenses", below it "Current Year" and "Deferred Tax", and no total."""
    rows = [row("Revenue from Operations", "15,417.83", "16,068.76"), row("Profit Before Tax", "4,964.98", "5,508.72"),
            row("Tax Expenses", "", ""), row("Current Year", "1,317.05", "1,425.73"), row("Deferred Tax", "4.40", "3.46"),
            row("Profit for the Year", "3,643.53", "4,079.53")]
    assert read(rows, "total_tax_expense") == [D("1321.45"), D("1429.19")]


def test_a_note_number_beside_the_heading_of_the_taxes_is_no_total():
    rows = [row("Revenue from operations", "", "900", "800"), row("Profit before tax", "", "100.00", "90.00"),
            row("Tax expenses", "29", "", ""), row("Current tax", "", "20.00", "15.00"), row("Deferred tax", "", "5.00", "5.00"),
            row("Profit for the year", "", "75.00", "70.00")]
    heads = ("Note No.", "For the year ended March 31, 2026", "For the year ended March 31, 2025")
    assert read(rows, "total_tax_expense", columns=heads) == [D("25.00"), D("20.00")]


def test_a_note_number_beside_the_heading_does_not_hide_the_total_below():
    """Fujiyama: "Tax expense : 33", its parts, and their sum without words."""
    rows = [row("Revenue from operations", "24", "5,973.49", "15,406.77"), row("Profit before tax", "", "899.34", "2,131.23"),
            row("Tax expense :", "33", "", ""), row("Current tax", "", "204.35", "475.88"),
            row("Income tax relating to earlier years", "", "-", "0.95"), row("Deferred tax", "", "19.12", "91.05"),
            row("", "", "223.47", "567.88"), row("Profit for the year", "", "675.87", "1,563.35")]
    heads = ("Notes", "For the year ended March 31, 2026", "For the year ended March 31, 2025")
    assert read(rows, "total_tax_expense", columns=heads) == [D("223.47"), D("567.88")]


def test_profit_printed_again_after_the_share_of_a_joint_venture():
    """Krystal: the second "Profit for the year" is the first with the joint venture's share."""
    rows = [row("Revenue from operations", "900", "800"), row("Profit for the year", "100.00", "90.00"),
            row("Share of profit of joint venture", "3.00", "(1.00)"), row("Profit for the year", "103.00", "89.00")]
    assert read(rows, "pat") == [D("103.00"), D("89.00")]


def test_cash_net_of_an_overdraft_is_not_the_cash_line():
    rows = [row("Total borrowings (excluding bank overdrafts)", "50.00", "40.00"),
            row("Cash and cash equivalents", "5.00", "6.00"), row("Net debt", "45.00", "34.00")]
    assert read(rows, "cash_and_equivalents", OTHER) == []                                                # Zinka
    rows[0] = row("Total borrowings", "50.00", "40.00")
    assert read(rows, "cash_and_equivalents", OTHER) == [D("5.00"), D("6.00")]


# --- headings, periods and other companies -----------------------------------------------------------------------------
@pytest.mark.parametrize("header, label", [
    (("JNK India Limited (Formerly known as JNK India Private Limited) Restated Consolidated Statement of Assets and "
      "Liabilities", "As at March 31, 2023"), "As at 31-Mar-2023"),
    (("Restated Statement of Assets and Liabilities", "As at March 31st 2024"), "As at 31-Mar-2024"),      # Garuda
    (("Consolidated Restated Statement of Profit and Loss", "Year ended 31 March, 2023"), "FY23"),         # Nova
    (("For the stub period ended April 30,2024",), "1M ended 30-Apr-2024"),
    (("Restated Statement of Assets and Liabilities", "Notes"), None),
    (("Summary of our subsidiary's assets and liabilities", "As at March 31, 2024"), None),
])
def test_a_statements_title_over_its_columns_is_no_part_of_their_heading(header, label):
    p = column_period(header)
    assert (p and p.label) == label


def test_two_columns_headed_alike_with_different_figures_give_no_value():
    rows = [row("Revenue from operations", "900", "800"), row("Profit before tax", "100.00", "90.00")]
    heads = ("For the year ended March 31, 2026", "For the year ended March 31, 2026")
    res = read_table(table(rows, columns=heads), STATEMENTS)
    assert not res.candidates and res.issues


def test_the_header_goes_on_through_a_row_of_days_and_years_and_a_note_heading():
    """Exicom: "For the period ended September | March" over "30, 2023 | 31, 2023", and "No(s)" over the notes."""
    flow = [["Particulars", "For the period ended September", "March"], ["", "30, 2023", "31, 2023"],
            ["Profit before tax", "359.12", "324.41"]]
    assert _header_extent(flow, [False] * 3)[0] == 2
    stock = [["", "Note", "As at", ""], ["Particulars", "No(s)", "September 30, 2023", "March 31, 2023"],
             ["ASSETS", "", "", ""], ["Inventories", "14", "1,457.51", "1,282.92"]]
    assert _header_extent(stock, [False] * 4)[0] == 2


def test_parts_numbered_with_a_colon_are_not_the_labels():
    """Garuda's cash flow: "A:", "B:" stand in a column of their own beside the labels."""
    lines = [("A:", "Operating", "1.00"), ("", "Depreciation", "2.00"), ("B:", "Investing", "3.00"), ("", "Purchases", "4.00"),
             ("C:", "Financing", "5.00")]
    grid = [[[(x, r * 20.0, x + 5 * len(t), r * 20.0 + 9, t, 0, 0, 0)] if t else []
             for x, t in zip((0, 40, 200), line, strict=True)]
            for r, line in enumerate(lines)]
    assert _label_columns(grid) == (1, 1)


def test_a_subsidiarys_table_in_the_prospectus_of_a_company_with_a_like_name():
    """Stanley Lifestyles prints the accounts of Stanley Retail Limited and three more under their names."""
    above = "for their details see below\nStanley Retail Limited\n(in ₹ million)\nParticulars"
    assert another_company(above, "Stanley Lifestyles Limited") == "Stanley Retail"
    assert another_company(above, "Stanley Retail Limited") is None
    assert another_company("Stanley Lifestyle Limited\nParticulars", "Stanley Lifestyles Limited") is None    # another spelling
    assert another_company("Stanley Retail Limited\nRestated statement of cash flows", "Stanley Lifestyles Limited") is None


def test_figures_announced_as_pro_forma_in_the_sentence_above():
    """Innova Captab: the sentence says "our Pro Forma ..." lines above the table; the rest of it stands on the next page."""
    said = ("The following table sets forth our Pro Forma Debt-Equity Ratio, including a reconciliation to the Pro Forma\n"
            "Financial Information. Net Debt is calculated as total borrowings less cash.")
    rows = [row("Total borrowings", "50.00", "40.00"), row("Cash and cash equivalents", "5.00", "6.00"),
            row("Net debt", "45.00", "34.00")]
    assert pro_forma(table(rows, said))
    assert not pro_forma(table(rows, said.replace("Pro Forma", "Restated")))
    rest = table(rows, "")
    assert not read_tables([table(rows, said), rest], STATEMENTS, only=["other_financial_information"]).candidates
    assert read_tables([table(rows, OTHER)], STATEMENTS, only=["other_financial_information"]).candidates


def test_the_accounts_of_a_business_given_up_are_not_the_issuers():
    said = "The financial information of the discontinued operations i.e. transferred businesses is set out below:"
    assert part_of_it(f"{said} Statement of Profit and Loss")                                              # Krystal
    assert not part_of_it("Restated consolidated statement of profit and loss")


# --- rows --------------------------------------------------------------------------------------------------------------
def test_figures_printed_one_line_low_go_back_to_their_label():
    """Zinka: the figures stand at the foot of each cell, the note's number at its top."""
    rows = merge_wrapped([row("Total outstanding dues of micro enterprises and small enterprises", "21(a)", "", ""),
                          row("Total outstanding dues of creditors other than micro enterprises", "", "1.00", "2.00"),
                          row("and small enterprises", "", "30.00", "40.00"), row("Other liabilities", "", "5.00", "6.00")])
    assert [(r.label[:40], r.cells[1:]) for r in rows][:2] == [("Total outstanding dues of micro enterpri", ["1.00", "2.00"]),
                                                               ("Total outstanding dues of creditors othe", ["30.00", "40.00"])]


# --- reporting basis ---------------------------------------------------------------------------------------------------
DEFINED = ("The restated consolidated statement of assets and liabilities as at September 30, 2023, March 31, 2023 and "
           "March 31, 2022")
TITLES = "Restated Consolidated Statement of Assets and Liabilities\nRestated Consolidated Statement of Profit & Loss"


def test_the_accounts_own_name_gives_the_basis_where_no_auditors_list_was_read():
    """BLS E-Services and SRM: the definition and the titles all say consolidated, and nothing else is said."""
    found = find_basis_statements([(6, DEFINED), (85, TITLES)])
    assert {end: basis for end, (basis, _) in basis_by_period(found).items()} == dict.fromkeys(
        (date(2023, 9, 30), date(2023, 3, 31), date(2022, 3, 31)), C)
    assert any("no auditor's list was read" in said for _, said in basis_disagreements(found))             # the reviewer is told


def test_the_name_alone_does_not_give_the_basis():
    assert not basis_by_period(find_basis_statements([(6, DEFINED)]))                                      # no titles
    mixed = TITLES + "\nRestated Standalone Statement of Assets and Liabilities"
    assert not basis_by_period(find_basis_statements([(6, DEFINED), (85, mixed)]))


@pytest.mark.parametrize("periods", [
    "nine (9) months period ending December 31, 2023 and for the Financial Years 2023 and 2022",           # SRM
    "six months period ended December 31, 2023and for the financial years ended March 31, 2023 and March 31, 2022",
])
def test_periods_as_printed_in_the_accounts_definition(periods):
    said = f"derived from our Restated Consolidated Financial Information, as at and for the {periods}"
    found = basis_by_period(find_basis_statements([(6, said), (85, TITLES)]))
    assert sorted(found) == [date(2022, 3, 31), date(2023, 3, 31), date(2023, 12, 31)]


# --- earnings per share note -------------------------------------------------------------------------------------------
def test_a_count_before_the_bonus_issue_in_a_table_of_its_own_is_left_out():
    """R K Swamy prints two tables, "(a) Before giving effect of sub-division and bonus issue:" and "(b) After ..."."""
    label = "Weighted average number of equity shares (in million) (B)"

    def note(above, *figures):
        return table([row("Basic Earnings per share (Rs)", "7.03", "4.33"), row(label, *figures)], above, unit=None)

    def read_all(*tables):
        return sorted(c.value for c in read_eps_notes(tables, STATEMENTS).candidates
                      if c.field_name == F + "weighted_average_shares_basic")

    before = note("(a) Before giving effect of sub-division and bonus issue:", "4.45", "4.45")
    after = note("(b) After giving effect of sub-division and bonus issue:", "44.46", "44.46")
    assert read_all(before, after) == [D("44460000.00")] * 2
    assert read_all(before) == [D("4450000.00")] * 2                         # what the document prints, where it is all


def test_earnings_marked_as_not_annualised_for_a_part_year_are_the_basic_ones():
    rows = [row("Earnings per equity share", "", ""), row("Basic (in ₹) (not annualised for the period ended)", "7.03", "4.33"),
            row("Diluted (in ₹) (not annualised for the period ended)", "7.01", "4.30")]
    out = read_table(table([row("Revenue from operations", "900", "800"), *rows]), STATEMENTS).candidates
    assert {c.value for c in out if c.field_name == F + "basic_eps"} == {D("7.03"), D("4.33")}
    assert {c.value for c in out if c.field_name == F + "diluted_eps"} == {D("7.01"), D("4.30")}


# --- cover and definitions ---------------------------------------------------------------------------------------------
def test_the_registrar_is_not_the_first_contact_under_a_heading_over_both():
    """Awfis and BLS head the lead managers "... AND REGISTRAR TO THE OFFER"."""
    got = text("BOOK RUNNING LEAD MANAGERS AND REGISTRAR TO THE OFFER NAME OF BRLMS AND LOGO CONTACT PERSON E-MAIL AND TELEPHONE",
               "ICICI Securities Limited Sumit Singh E-mail: a@icici.com Telephone: + 91 22 6807 7100",
               "REGISTRAR TO THE OFFER NAME OF REGISTRAR CONTACT PERSON E-MAIL AND TELEPHONE",
               "Bigshare Services Private Limited Jibu John E-mail: ipo@bigshareonline.com Telephone: +91 22 6263 8200")
    assert got["issue.registrar"] == "Bigshare Services Private Limited"
    got = text("BOOK RUNNING LEAD MANAGER AND REGISTRAR TO THE ISSUE NAME OF BRLM AND LOGO CONTACT PERSON EMAIL AND TELEPHONE",
               "Unistone Capital Private Limited Brijesh Parekh Email: mb@unistonecapital.com Telephone: + 91 9820057533",
               "NAME OF REGISTRAR AND LOGO CONTACT PERSON EMAIL AND TELEPHONE",
               "KFin Technologies Limited M. Murali Krishna Email: bls.ipo@kfintech.com Telephone: +91 40 6716 2222")
    assert got["issue.registrar"] == "KFin Technologies Limited"


@pytest.mark.parametrize("printed, office", [
    ("Andheri (E), Mumbai – 400093, Maharashtra. Not Applicable", "Andheri (E), Mumbai – 400093, Maharashtra"),        # Platinum
    ("MIDC, Hingna, Nagpur - 440016 Maharashtra Chanchal Jaiswal", "MIDC, Hingna, Nagpur - 440016 Maharashtra"),       # Diffusion
    ("District Pune, Maharashtra – 412-109 Niharika Kothari", "District Pune, Maharashtra – 412-109"),                    # Patil
])
def test_an_office_whose_address_ends_without_india(printed, office):
    got = text(f"REGISTERED OFFICE CONTACT PERSON EMAIL AND TELEPHONE WEBSITE {printed} Company Secretary")
    assert got["issuer.registered_office"] == office


def test_an_sme_cover_prints_the_promoters_in_ordinary_letters():
    got = text("PROMOTERS OF THE COMPANY Manoj Pandurang Patil, Aarti Patil and Prafulla Pandurang Patil DETAILS OF THE ISSUE")
    assert got["issuer.promoters"] == ["Manoj Pandurang Patil", "Aarti Patil", "Prafulla Pandurang Patil"]           # Patil


def test_the_kind_of_promoter_is_no_part_of_a_name():
    """Krystal: "the Individual Promoters, i.e., ... and Corporate Promoter, i.e., ..."."""
    got = text("Promoters The promoters of our Company, namely, the Individual Promoters, i.e., Prasad Minesh Lad, Neeta Prasad "
               "Lad, Saily Prasad Lad, Shubham Prasad Lad and Corporate Promoter, i.e., Krystal Family Holdings Private Limited. "
               "Promoter Group The entities and persons constituting the promoter group", section=None, index=4)
    assert got["issuer.promoters"] == ["Prasad Minesh Lad", "Neeta Prasad Lad", "Saily Prasad Lad", "Shubham Prasad Lad",
                                       "Krystal Family Holdings Private Limited"]


def test_the_exchanges_where_the_bracket_after_them_is_never_closed():
    """Jyoti."""
    got = text("The Equity Shares that will be offered through this Red Herring Prospectus are proposed to be listed on the "
               "BSE Limited (BSE) and the National Stock Exchange of India Limited (‘NSE’ and along with BSE hereinafter "
               "collectively referred to as the’ Stock Exchanges’. "
               "For the purposes of the Issue, NSE is the Designated Stock Exchange.")
    assert sorted(got["issue.listing_exchanges"]) == ["BSE", "NSE"]


def test_an_sme_issue_is_listed_on_the_platform_its_cover_names():
    got = text("The Equity Shares offered are proposed to be listed on the SME Platform of NSE (“NSE Emerge”).")
    assert got["issue.listing_exchanges"] == ["NSE"]


def test_one_company_written_with_its_legal_form_short_and_in_full():
    assert _text("Bigshare Services Pvt. Ltd.") == _text("Bigshare Services Private Limited")
    assert _text("Pvt Lines Limited") != _text("Private Lines Limited")                       # only the legal form


# --- the eight RHPs of the blind test that followed -------------------------------------------------------------------
@pytest.mark.parametrize("label, field, statement", [
    ("Re-stated Profit/(Loss) before tax", "pbt", "profit_and_loss"),                                   # Bharti Hexacom
    ("Re-stated Profit/(Loss) for the period/year", "pat", "profit_and_loss"),                          # Bharti Hexacom
    ("Total Expenses 4(a) to 4(g)", "total_expenses", "profit_and_loss"),                               # Karbonsteel
    ("Net increase/(decrease in Cash and Cash Equivalents", "net_cash_flow", "cash_flow"),              # Vraj
])
def test_wordings_of_the_second_check(label, field, statement):
    assert F + field in ranked_fields(label, LABELS, statement)


def test_the_debt_at_the_start_of_the_year_is_not_the_debt_at_its_end():
    """Bharti Hexacom: "Net debt (opening)" and "Net debt (closing)" list the same lines under one column."""
    def line(label, value, group):
        r = row(label, value)
        r.groups = [group]
        return r
    rows = [line("Cash and cash equivalents", "1,234.00", "Net debt (opening)"),
            line("Cash and cash equivalents", "867.00", "Net debt (closing)")]
    got = read_table(table(rows, OTHER, columns=("As at March 31, 2026",)), STATEMENTS).candidates
    assert D("1234") * 10**6 not in {c.value for c in got}


@pytest.mark.parametrize("above, named", [
    ("The financial details of TCIL for the financial years 2023, 2022 and 2021 are as follows:", "TCIL"),          # Bharti
    ("For MPHPL:\nReconciliation of Equity Share Capital to Net worth for MPHPL", "MPHPL"),                         # Ventive
])
def test_a_table_of_a_company_called_by_its_short_name(above, named):
    assert another_company(above, "Hexacom India Limited") == named


@pytest.mark.parametrize("above", [
    "Reconciliation of Net worth for HIL",                                             # may be the issuer's own short name
    "Reconciliation of restated profit to EBITDA for EBIT and PAT", "Reconciliation of EBITDA for FYE", "Net worth for the year",
    "The financial details of our Company are as follows:"])
def test_a_measure_or_the_issuer_is_not_another_company(above):
    assert another_company(above, "Hexacom India Limited") is None


def test_the_sum_of_the_taxes_under_a_name_of_its_own():
    """Karbonsteel prints current tax, deferred tax and then "Net Current Tax Expenses", their sum."""
    rows = [row("Profit/(Loss) Before Tax", "1,911.09", "1,269.02"), row("Tax Expense:", "", ""),
            row("(a) Current tax", "476.49", "312.82"), row("(b) Deferred Tax", "18.67", "13.71"),
            row("Net Current Tax Expenses", "495.16", "326.53"),
            row("Profit/(Loss) for the Year", "1,415.93", "942.49")]
    assert read(rows, "total_tax_expense") == [D("495.16"), D("326.53")]
    rows[4] = row("Net Current Tax Expenses", "400.00", "300.00")                       # not their sum: nothing is taken
    assert not read(rows, "total_tax_expense")


def test_the_equity_is_the_subtotal_after_the_minority_not_the_one_before_it():
    """Rashi: "Equity attributable to owners", "Non-controlling interest", "SUB-TOTAL (A)"."""
    rows = [row("EQUITY AND LIABILITIES", "", ""), row("EQUITY", "", ""), row("Equity share capital", "208.90", "208.90"),
            row("Other equity", "6,760.00", "5,560.00"),
            row("EQUITY ATTRIBUTABLE TO OWNERS OF THE COMPANY", "6,968.90", "5,768.90"),
            row("Non-Controlling interest", "13.78", "14.39"), row("SUB-TOTAL (A)", "6,982.68", "5,783.29"),
            row("LIABILITIES", "", ""), row("Trade payables", "100.00", "90.00")]
    assert read(rows, "total_equity", BALANCE) == [D("6982.68"), D("5783.29")]


def test_cash_and_bank_balances_are_the_cash_only_where_the_cash_flow_ends_on_them():
    """Karbonsteel's balance sheet has no other cash line; elsewhere the line also holds deposits."""
    sheet = table([row("Current Assets", "", ""), row("(c) Cash & Bank Balances", "105.12", "94.06")], BALANCE)
    def cash(end):
        flows = table([row("Cash and cash equivalents at the end of the year", end, "94.06")], CASH)
        out = read_tables([sheet, flows], STATEMENTS).candidates
        return {c.period.end.year: c.value / 10**6 for c in out if c.field_name == F + "cash_and_equivalents"}
    assert cash("105.12") == {2026: D("105.12"), 2025: D("94.06")}
    assert cash("60.00") == {2025: D("94.06")}                                         # 45.12 of it is no cash equivalent


def test_a_ratio_with_its_name_in_brackets_and_a_column_of_explanations():
    assert _field_for(_label_text(["ROE (Return on Equity)11"])) == ROE                                     # Credo
    assert _field_for(_label_text(["ROCE (Return on Capital Employed)10"])) == ROCE
    assert _field_for(_label_text(["Adjusted ROE (Return on Equity)"])) is None
    assert _SIDE_COLUMN.fullmatch("information and explanation") and not _SIDE_COLUMN.fullmatch("redington limited")  # Rashi


def test_a_cover_with_a_type_of_offer_and_an_offer_for_sale_only():
    got = text("DETAILS OF THE OFFER Type of Offer Offer for Sale Size Total Offer size Eligibility and Share Reservation among "
               "QIBs, NIBs and RIBs Offer for Sale Up to 19,634,960 Equity Shares of face value of ₹ 2 each aggregating up to "
               "₹ [●] million [●] The Offer is being made pursuant to Regulation 6(1) of SEBI ICDR Regulations.")      # Credo
    assert got["issue.type"] == "ofs" and got["issue.ofs_shares"] == D("19634960") and "issue.fresh_issue_shares" not in got


def test_a_name_after_the_end_of_a_bracket_and_a_heading_of_one_lead_manager():
    """Vraj."""
    got = text("Book Built Issue (Please use this QR Code to view the RHP) VRAJ IRON AND STEEL LIMITED CORPORATE IDENTITY "
               "NUMBER: U27101CT2004PLC016701 REGISTERED OFFICE CONTACT PERSON EMAIL AND TELEPHONE WEBSITE",
               "BRLM Name of BRLM and logo Contact Persons Email and Telephone Aryaman Financial Services Limited Vatsal "
               "Ganatra/ Deepak Biyani Tel: +91-22-6216 6999 Email: ipo@afsl.co.in REGISTRAR TO THE ISSUE Name of Registrar "
               "Contact Person Email and Telephone Bigshare Services Private Limited")
    assert got["issuer.legal_name"] == "Vraj Iron and Steel Limited"
    assert got["issue.brlms"] == ["Aryaman Financial Services Limited"]


def test_a_timetable_of_bare_dates():
    """Karbonsteel."""
    got = text("Issue Closes On 11th September, 2025 Initiation of Allotment / Refunds / Unblocking of Funds from ASBA "
               "Account or UPI ID linked bank account 12th September, 2025 Credit of Equity Shares to Demat accounts of "
               "Allottees 12th September, 2025 Commencement of trading of the Equity Shares on the Stock Exchange "
               "15th September, 2025 (1) Our Company",
               section="General information", index=70)
    assert (got["issue.refund_date"], got["issue.listing_date"]) == (date(2025, 9, 12), date(2025, 9, 15))


def test_promoters_and_their_group_in_one_total():
    """Mukka: the share pattern gives them apart."""
    got = text("Total Promoters Shareholding (A) 18,74,87,600 85.22 18,74,87,600 [●] Promoter Group Total Promoters Group "
               "Shareholding (B) 3,25,12,400 14.78 3,25,12,400 [●] Total Promoters & Promoters Group (A +B) 22,00,00,000 100.00 "
               "22,00,00,000 [●]", section="Capital structure", index=136)
    assert got["shareholding.promoter_pre_shares"] == D("220000000") and got["shareholding.promoter_pre_pct"] == 1


def test_an_sme_issuers_accounting_ratios_stand_among_its_statements():
    """Karbonsteel prints its net worth only there."""
    inside = "Restated financial information"
    title = words("ANNEXURE – W", "RESTATED STATEMENT OF MANDATORY ACCOUNTING RATIOS", "(Amount in Lakh Rs.)")
    assert may_print_kpis(inside, title) and not may_print_kpis(inside, words("RESTATED STATEMENT OF PROFIT AND LOSS"))
    assert may_print_kpis("Basis for offer price", []) and not may_print_kpis("Cover page", title)
    ratios = table([row("Net Worth (A)", "6,036.97", "4,379.56"), row("Return on Net worth (%) (B/A)", "23.45%", "21.52%")],
                   "RESTATED STATEMENT OF MANDATORY ACCOUNTING RATIOS", unit="₹ lakh")
    got = read_kpi_table(ratios, STATEMENTS).candidates
    worth = {c.period.end.year: c.value for c in got if c.field_name == F + "net_worth"}
    assert worth == {2026: D("603697000"), 2025: D("437956000")}
