"""Which pages the table finder runs on (s4_extract/statement_pages.py): notes left out, a statement kept whole, notes
remembered."""

import pytest

from app.pipeline.s4_extract.statement_pages import printed_lines, statement_pages

PL = ("profit_and_loss",)
RATIOS = ("other_financial_information",)


def page(*lines):
    """A page's words from "label | figure | figure" lines."""
    out = []
    for n, line in enumerate(lines):
        x = 60.0
        for i, part in enumerate(line.split("|")):
            x = max(x, 300.0 + 60 * i) if i else x
            for w in part.split():
                out.append((x, 100.0 + 12 * n, x + 5 * len(w), 109.0 + 12 * n, w, 0, n, 0))
                x += 5 * len(w) + 3
    return out


STATEMENT = page("Restated consolidated statement of profit and loss", "Revenue from operations | 900.00 | 800.00",
                 "Other income | 9.00 | 8.00", "Total income | 909.00 | 808.00", "Finance costs | 4.00 | 3.00",
                 "Profit before tax | 90.00 | 80.00", "Total tax expense | 20.00 | 18.00")
MORE = page("Profit for the year | 70.00 | 62.00", "Items that will not be reclassified | 1.00 | 1.00")
TAIL = page("Remeasurement of defined benefit plans | 1.00 | 1.00", "Tax on the above | 0.20 | 0.10", "Sub total | 0.80 | 0.90",
            "Fair value changes | 1.00 | 1.00", "Tax on the above | 0.20 | 0.10")
PROSE = page("Our Company was incorporated in Mumbai and has grown since then.", "It sells its products in 12 states.")
NOTE = page("Notes to the restated consolidated financial information", "Trade receivables ageing",
            "Less than 6 months | 10.00 | 9.00", "6 months to 1 year | 1.00 | 1.00", "1 to 2 years | 1.00 | 1.00",
            "2 to 3 years | 1.00 | 1.00", "More than 3 years | 1.00 | 1.00")


def pages(*items):
    return list(enumerate(items, start=40))


def test_a_line_is_its_label_and_the_number_of_its_figures():
    lines = printed_lines(page("Revenue from operations | 900.00 | (1.20)", "For Fiscal 2026 we sold", "Nil items | - | -"))
    assert lines[:2] == [("Revenue from operations", 2), ("For Fiscal 2026 we sold", 0)]


def test_the_statement_is_kept_and_prose_and_notes_are_left_out():
    got = statement_pages(pages(PROSE, PROSE, STATEMENT, PROSE, PROSE, NOTE, NOTE), PL)
    assert got.pages == (41, 42, 43)                       # the page on either side may hold a title or the last lines
    assert not got.notes_before


def test_a_statement_is_followed_over_page_breaks_until_the_notes():
    assert statement_pages(pages(PROSE, STATEMENT, MORE, TAIL, NOTE, NOTE), PL).pages == (40, 41, 42, 43, 44)
    long = [TAIL] * 6                                      # tables of figures with no field: three pages, no further
    assert statement_pages(pages(STATEMENT, *long), PL).pages == (40, 41, 42, 43)


def test_a_notes_heading_on_a_page_left_out_is_remembered():
    got = statement_pages(pages(STATEMENT, PROSE, PROSE, NOTE, PROSE, PROSE, STATEMENT), PL)
    assert got.pages == (40, 41, 45, 46) and got.notes_before == {45}


def test_pages_must_follow_each_other_to_carry_a_statement_on():
    apart = [(10, STATEMENT), (30, TAIL)]                  # the section goes on twenty pages later
    assert statement_pages(apart, PL).pages == (10,)


@pytest.mark.parametrize("only, expected", [(RATIOS, (40,)), (PL, ())])
def test_one_field_is_enough_for_ratios_printed_in_prose_not_for_a_statement(only, expected):
    ratios = page("The ratios of our Company are given below.", "Net worth | 900.00 | 800.00")
    assert statement_pages(pages(ratios), only).pages == expected
