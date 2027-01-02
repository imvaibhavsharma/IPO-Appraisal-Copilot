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
    basis_disagreements,
    column_bases,
    find_basis_statements,
    header_period_end,
    title_basis,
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


MARCH_24, MARCH_25, MARCH_26, JUNE_26 = date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31), date(2026, 6, 30)


@pytest.mark.parametrize("clause, said", [
    ("audited consolidated financial statements of the Group as at and for the years ended March 31, 2026, March 31, 2025 "
     "and March 31, 2024 prepared under Ind AS", {(MARCH_26, C), (MARCH_25, C), (MARCH_24, C)}),
    ("audited special purpose interim standalone Ind AS financial statements of the Company as at and for the three month "
     "period ended June 30, 2026", {(JUNE_26, S)}),
    ("audited Ind AS financial statements (Standalone) of the Company as at March 31, 2024", {(MARCH_24, S)}),
    # a remark in brackets, itself with brackets, before "of the Group"
    ("audited special purpose consolidated converged Ind AS financial statements (based on the audited consolidated financial "
     "statements prepared under the Companies (Accounting Standards) Rules, 2006, as adjusted on transition) of the Group as "
     "at and for the financial year ended March 31, 2024", {(MARCH_24, C)}),
    # no basis word: a company's own statements are standalone, a group's are consolidated
    ("audited financial statements of the Company as at and for the year ended March 31, 2025", {(MARCH_25, S)}),
    ("audited financial statements of the Company and its subsidiaries as at March 31, 2025", {(MARCH_25, C)}),
    # not statements about the issuer's restated figures
    ("restated consolidated financial statements of the Company as at March 31, 2024", set()),
    ("audited standalone financial statements of the Company as at March 31, 2024 are available on our website at "
     "www.example.com", set()),
    ("financial statements of the Company for the year ended March 31, 2024", set()),
])
def test_each_clause_of_the_auditors_list(clause, said):
    found = find_basis_statements([(300, f"The restated information has been compiled from the {clause}.")])
    assert {(s.period_end, s.basis) for s in found} == said


def test_a_list_with_a_subsidiarys_own_accounts_is_an_input_not_the_issuers_basis():
    text = ("the audited standalone financial statements of the subsidiary as at March 31, 2025; and the audited standalone "
            "financial statements of the Company as at March 31, 2025.")
    assert not find_basis_statements([(300, text)])


def test_each_companys_own_accounts_put_together_are_inputs_too():
    """Swara Baby's combined statements were prepared from the standalone accounts of "the Holding Company and its
    subsidiary": both years are the Group's, not in dispute."""
    text = ("The Special Purpose Combined Financial Statements have been prepared based on the audited standalone statutory "
            "financial statements of the Holding Company and its subsidiary for the years ended 31 March 2025 and 31 March "
            "2024. Audited Special Purpose Combined Financial Statements of the Group as at and for the years ended "
            "31 March 2025 and 31 March 2024.")
    found = find_basis_statements([(365, text)])
    assert {(s.period_end, s.basis) for s in found} == {(MARCH_25, C), (MARCH_24, C)}
    alone = "The audited standalone financial statements of the Company as at and for the year ended March 31, 2024."
    assert [s.basis for s in find_basis_statements([(300, alone)])] == [S]


@pytest.mark.parametrize("sentence, said", [
    ("The financial information for the year ended March 31, 2024 is presented on a standalone basis.", {(MARCH_24, S)}),
    ("Our financial information for the financial years ended March 31, 2025 and March 31, 2024 has been prepared on a "
     "standalone basis.", {(MARCH_25, S), (MARCH_24, S)}),
    ("Figures as at and for the three months ended June 30, 2026 and Fiscal 2026 are presented on a consolidated basis.",
     {(JUNE_26, C), (MARCH_26, C)}),
    ("Fiscals 2026, 2025 and 2024 are presented on a consolidated basis.", {(MARCH_26, C), (MARCH_25, C), (MARCH_24, C)}),
    ("Except as stated otherwise, Fiscal 2024 is presented on a consolidated basis.", set()),          # a blanket sentence
    ("Segment information for Fiscal 2024 is presented on page 40.", set())])
def test_the_express_sentence_in_each_wording(sentence, said):
    assert {(s.period_end, s.basis) for s in find_basis_statements([(31, sentence)])} == said


def test_the_express_sentence_beats_the_auditors_list_and_the_difference_is_reported():
    found = find_basis_statements([
        (31, "Fiscal 2025 and Fiscal 2024 are presented on a standalone basis."),
        (32, "Unless stated otherwise, financial information for Fiscal 2026 is presented on a standalone basis."),
        (331, "the audited consolidated financial statements of the Group as at and for the year ended March 31, 2025.")])
    assert basis_by_period(found) == {MARCH_25: (S, (31,)), MARCH_24: (S, (31,))}          # a blanket sentence says nothing
    [(page, reason)] = basis_disagreements(found)
    assert page == 331 and "31 Mar 2025" in reason and "standalone used" in reason


def test_the_restated_accounts_own_definition_when_it_splits_the_periods():
    """Annu Projects, whose auditor examined both sets of accounts for some of the years."""
    split = ("Our restated financial information comprises (i) the restated standalone statement of assets and liabilities as "
             "at March 31, 2026, the restated standalone statement of profit and loss; and (ii) the restated consolidated "
             "statement of assets and liabilities as at March 31, 2025 and March 31, 2024, the restated consolidated statement "
             "of profit and loss")
    found = find_basis_statements([(4, split)])
    assert {(s.period_end, s.basis) for s in found} == {(MARCH_26, S), (MARCH_25, C), (MARCH_24, C)}
    assert {s.kind for s in found} == {"presented"}
    both = split.replace("March 31, 2025 and March 31, 2024", "March 31, 2026 and March 31, 2025")
    assert find_basis_statements([(4, both)]) == []                       # one year on both: neither is the one


def test_a_collective_name_settles_only_what_the_other_statements_leave_open():
    """Gaja's auditor lists standalone and consolidated accounts for a year; the restated ones are all consolidated."""
    name = ("comprising the Restated Consolidated Statement of Assets and Liabilities as at March 31, 2026, March 31, 2025 and "
            "March 31, 2024")
    assert basis_by_period(find_basis_statements([(289, name)])) == {}                      # alone it says nothing
    listed = [BasisStatement(MARCH_24, S, 290, "", "audited"), BasisStatement(MARCH_24, C, 290, "", "audited"),
              BasisStatement(MARCH_25, S, 290, "", "audited")]
    by = basis_by_period([*find_basis_statements([(289, name)]), *listed])
    assert by[MARCH_24][0] == C and by[MARCH_25][0] == S                                     # no tie, nothing to settle
    assert basis_by_period(listed)[MARCH_24][0] is None


def test_accounts_that_were_not_consolidated_are_no_consolidated_accounts():
    text = ("The financial statements of the subsidiary were not consolidated in the audited financial statements of the "
            "Company as at and for the year ended March 31, 2024.")
    assert C not in {s.basis for s in find_basis_statements([(31, text)])}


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


def test_the_basis_word_in_the_tables_title():
    """Two sets of accounts in one document (APPL Containers): the standalone statement's figures are its own, whatever the
    document says of the consolidated one. A collective name tells nothing where the document mixes the two."""
    plain = [("Particulars",), ("As at", "March 31, 2026"), ("As at", "March 31, 2025")]
    t = table(plain, [])
    t.text_above = "Annexure I\nRestated Standalone Statement of Assets and Liabilities"
    group = [BasisStatement(MARCH_26, C, 300, ""), BasisStatement(MARCH_25, C, 300, "")]
    assert [(b.basis, b.source) for b in column_bases(t, group)] == [(S, "title")] * 2
    t.text_above = "Restated Consolidated Statement of Assets and Liabilities"
    assert [(b.basis, b.source) for b in column_bases(t, [])] == [(C, "title")] * 2
    mixed = [BasisStatement(MARCH_26, C, 300, ""), BasisStatement(MARCH_24, S, 300, "")]
    assert [(b.basis, b.source) for b in column_bases(t, mixed)] == [(C, "document"), (None, "unknown")]
    t.text_above = "The standalone figures below are of assets."                 # prose, not a title
    assert [b.basis for b in column_bases(t, [])] == [None, None]


def test_header_contradicting_the_document_is_a_conflict():
    statements = [BasisStatement(date(2024, 3, 31), C, 100, "")]
    out = {b.col: b for b in column_bases(table(TONBO_COLUMNS, [1, 3]), statements)}
    assert out[4].basis is None and out[4].source == "conflict" and "Standalone" in out[4].reason


@pytest.mark.parametrize("heading, basis", [
    ("Restated Consolidated Statement of\nAssets and Liabilities", C),                        # a title over two lines
    ("Annexure II\nRestated Standalone Statement of Profit and Loss", S),
    ("as derived from our consolidated accounts.\nStatement of cash flows", None),              # the end of a sentence above it
    ("Restated Statement of Profit and Loss", None),
])
def test_a_titles_basis_is_its_own_and_not_the_sentences_above_it(heading, basis):
    t = table([("March 31, 2026",)], [])
    t.text_above = heading
    assert title_basis(t) == basis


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


SPLIT = (
    "“Restated Financial Information” means the restated statement of assets and liabilities as at March 31, 2026 and March 31, "
    "2025, the restated statement of profit and loss"
)


def test_a_company_that_names_no_consolidated_accounts_reports_its_own():
    """ICICI Prudential AMC: no basis word anywhere; a company's own accounts are the standalone ones."""
    def bases(*pages):
        return {(s.period_end, s.basis) for s in find_basis_statements(list(enumerate((SPLIT, *pages))))}
    own = {(date(2026, 3, 31), S), (date(2025, 3, 31), S)}
    assert bases() == own
    assert bases("copies of the financial statements, including consolidated financial statements, if any, shall be sent") == own
    assert bases("the audited consolidated financial statements of Example Bank Limited, our Promoter") == own
    assert bases("the pro forma consolidated financial information") == own
    assert bases("the audited consolidated financial statements as at March 31, 2026") & own == set()
    # one stray phrase, in a company that says it has no subsidiary (BMW Ventures)
    stray = "the restated consolidated statement of changes in equity"
    assert bases(stray) == set() and bases(stray, "our Company does not have any subsidiary company.") == own


def test_a_year_nothing_is_said_of_takes_the_basis_of_the_same_tables_other_years():
    columns = [("Particulars",), ("As at March 31, 2026",), ("As at March 31, 2025",)]
    one_sided = [BasisStatement(MARCH_26, C, 300, "")]
    assert [(b.basis, b.source) for b in column_bases(table(columns, []), one_sided)] == [(C, "document"), (C, "table")]
    both = [*one_sided, BasisStatement(MARCH_24, S, 300, "")]
    assert [(b.basis, b.source) for b in column_bases(table(columns, []), both)] == [(C, "document"), (None, "unknown")]


NEW_GROUP = ("The Restated Consolidated Financial Information as at and for the year ended March 31, 2024 and the Restated "
             "Standalone Financial Information as at and for the years ended March 31, 2023 and March 31, 2022 comprise")


def test_consolidated_for_the_last_year_and_standalone_before_as_krn_names_its_accounts():
    """No sentence says which year is on which basis; page after page names both sets of accounts, each for its own years."""
    one, two = find_basis_statements([(20, NEW_GROUP)]), find_basis_statements([(20, NEW_GROUP), (95, NEW_GROUP)])
    assert not [s for s in one if s.kind == "presented"]                       # one page alone doesn't settle it
    assert {end: basis for end, (basis, _) in basis_by_period(two).items()} == {
        date(2024, 3, 31): C, date(2023, 3, 31): S, date(2022, 3, 31): S}
    both = ("The Restated Consolidated Financial Information as at and for the year ended March 31, 2024 and the Restated "
            "Standalone Financial Information as at and for the year ended March 31, 2024 comprise")
    many = find_basis_statements([(20, NEW_GROUP), (95, NEW_GROUP), (30, both), (31, both), (32, both)])
    assert not [s for s in many if s.kind == "presented"]                      # most pages name both for one year


def test_the_basis_printed_over_a_column_decides_where_the_document_has_both():
    both = [BasisStatement(date(2024, 3, 31), C, 3, "x", "audited"), BasisStatement(date(2024, 3, 31), S, 4, "x", "audited")]
    t = table([("Particulars",), ("March 31, 2024 (Standalone)",)], [])
    assert [(b.basis, b.source) for b in column_bases(t, both)] == [(S, "header")]
    assert [b.basis for b in column_bases(table([("Particulars",), ("March 31, 2024",)], []), both)] == [None]


def test_comparative_accounts_named_beside_the_years_own():
    """Platinum's auditor lists 2022 only as the comparatives of 2023; Krystal's as information "included in such"."""
    platinum = ("b) the audited consolidated IndAS financial statements of the Group as at and for the years ended March 31, "
                "2025, along with comparative audited consolidated Ind AS financial statements for the year ended March 31, "
                "2024 (the “Consolidated Ind AS Financial Statements”) which have been approved by the Board")
    assert {(s.period_end, s.basis) for s in find_basis_statements([(261, platinum)])} == {(MARCH_25, C), (MARCH_24, C)}
    krystal = ("(b) The audited consolidated Ind AS financial statements of the Group as at and for the year ended March 31, "
               "2025. The comparative information for the year ended March 31, 2024 included in such financial statements have "
               "been prepared by making Ind AS adjustments to the audited financial statements of the Companies")
    assert {(s.period_end, s.basis) for s in find_basis_statements([(267, krystal)])} == {(MARCH_25, C), (MARCH_24, C)}
    elsewhere = ("the audited standalone financial statements for the year ended March 31, 2024 are available on our website at "
                 "www.example.com")
    assert find_basis_statements([(238, elsewhere)]) == []


TITLES = ("RESTATED CONSOLIDATED STATEMENT OF ASSETS AND LIABILITIES\n(All amounts in ₹ Million)", "Annexure B\nRESTATED "
          "CONSOLIDATED STATEMENT OF PROFIT AND LOSS\n(All amounts in ₹ Million)")
LOOSE = ("Audited Ind AS financial statements of the Company as at and for the years ended March 31, 2026, 2025 and 2024 "
         "prepared in accordance with the Indian Accounting Standards")


def test_the_accounts_own_titles_settle_an_auditors_list_with_no_basis_word():
    """Saraswati: every statement is titled consolidated; the auditor only says "financial statements of the Company"."""
    found = find_basis_statements([(93, TITLES[0]), (94, TITLES[1]), (243, LOOSE)])
    assert {end: basis for end, (basis, _) in basis_by_period(found).items()} == dict.fromkeys((MARCH_26, MARCH_25, MARCH_24), C)
    [(page, said), *_] = basis_disagreements(found)
    assert page == 243 and "titled consolidated" in said and "consolidated used" in said
    plain = table([("Particulars",), ("March 31, 2026",), ("March 31, 2025",)], [])                       # a KPI table: no title
    assert [(b.basis, b.source) for b in column_bases(plain, found)] == [(C, "document")] * 2


def test_titles_settle_nothing_where_the_documents_words_are_express_or_the_titles_are_few():
    def by(*pages):
        return {end: basis for end, (basis, _) in basis_by_period(find_basis_statements(list(enumerate(pages)))).items()}
    assert set(by(TITLES[0], LOOSE).values()) == {S}                            # one title may be a slip
    standalone = TITLES[1].replace("CONSOLIDATED", "STANDALONE")
    assert set(by(*TITLES, standalone, LOOSE).values()) == {S}                  # both sets of accounts are printed
    group = "the audited consolidated financial statements of the Group as at and for the year ended March 31, 2026"
    assert by(*TITLES, group, LOOSE.replace("March 31, 2026, 2025 and 2024", "March 31, 2025"))[MARCH_25] == S    # KRN's case


def test_a_standalone_set_of_accounts_printed_beside_the_consolidated_ones():
    """GPT Healthcare: "Restated Financial Information" of five periods is standalone, and "Restated Consolidated" accounts
    of two of them are printed too. A table is standalone unless its own title says consolidated."""
    said = find_basis_statements([
        (35, "Accordingly, we have included Restated Financial Information for Fiscal Years 2024, 2025 and the three months "
             "ended June 30, 2026, on a standalone basis in this Red Herring Prospectus, which reflects the sale."),
        (343, "compiled from the audited consolidated financial statements of the Company as at and for the years ended "
              "March 31, 2025 and March 31, 2024.")])
    assert {(s.period_end, s.basis, s.kind) for s in said} == {
        (MARCH_24, S, "beside"), (MARCH_25, S, "beside"), (JUNE_26, S, "beside"), (MARCH_25, C, "audited"),
        (MARCH_24, C, "audited")}

    def bases(title, *headers):
        t = Table(page_index=85, table_no=0, pages=[85], bbox=(0, 0, 1, 1), header_rows=1, header_gaps=[], unit="₹ million",
                  columns=[("Particulars",), *((h,) for h in headers)], col_edges=[], text_above=title,
                  rows=[Row(85, "Total assets", 0, ["5"] * len(headers), [(0, 0, 1, 1)] * len(headers))])
        return [b.basis for b in column_bases(t, said)]

    both = ("As at March 31, 2025", "As at March 31, 2024")
    assert bases("SUMMARY OF RESTATED ASSETS AND LIABILITIES", "As at June 30, 2026", *both) == [S, S, S]
    assert bases("SUMMARY OF RESTATED CONSOLIDATED ASSETS AND LIABILITIES", *both) == [C, C]
    assert bases("Key performance indicators", *both) == [S, S]
