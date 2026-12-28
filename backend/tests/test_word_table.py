"""A small table of figures read from the position of its words (s4_extract/word_table.py)."""

import re

from app.pipeline.s4_extract.text_fields import TextPage
from app.pipeline.s4_extract.word_table import find_tables

GROUP = re.compile(r"^Peers?$", re.I)
XS = (60, 200, 250, 300, 350, 400)
HEAD = [[(200, "Sales"), (250, "Price"), (300, "EPS"), (350, "P/E"), (400, "NAV")]]


def words(lines, y0=100.0):
    out, y = [], y0
    for line in lines:
        if isinstance(line, int | float):                  # an extra space
            y += line
            continue
        for x, text in line:
            for w in text.split():
                out.append((x, y, x + 4 * len(w), y + 9, w, 0, 0, 0))
                x += 4 * len(w) + 2
        y += 10
    return out


def row(name, *cells):
    return [*([(60, name)] if name else []), *((x, c) for x, c in zip(XS[1:], cells, strict=False) if c)]


def find(*pages, wanted=lambda t: "P/E" in t.heads):
    return next(iter(find_tables([TextPage(n, None, words(lines)) for n, lines in enumerate(pages)], wanted, group=GROUP)), None)


A, B = ("10", "20", "2", "10", "7"), ("30", "40", "4", "10", "9")


def test_headings_rows_and_groups():
    t = find([*HEAD, 5, row("Own Limited", *A), 5, row("Peers"), 5, row("First Limited", *B), 5, row("Second Limited", *A)])
    assert t.heads == ["Sales", "Price", "EPS", "P/E", "NAV"]
    assert [(r.name, r.cells, r.group) for r in t.rows] == [
        ("Own Limited", list(A), None), ("First Limited", list(B), "Peers"), ("Second Limited", list(A), "Peers")]


def test_a_wrapped_name_belongs_to_the_nearer_figures_whether_they_stand_first_or_in_the_middle():
    top = find([*HEAD, 5, row("First", *A), row("Company"), row("Limited"), 5, row("Second", *B), row("Limited")])
    assert [r.name for r in top.rows] == ["First Company Limited", "Second Limited"]
    middle = find([*HEAD, 5, row("First"), row("Company", *A), row("Limited"), 5, row("Second"), row("Company", *B),
                   row("Limited")])
    assert [r.name for r in middle.rows] == ["First Company Limited", "Second Company Limited"]


def test_a_basis_word_is_a_column_even_where_it_touches_the_name_but_not_at_the_start_of_one():
    basis = [[(60, "Name"), (140, "Basis"), *HEAD[0]]]
    t = find([*basis, 5, [(60, "Services One Limited"), (142, "Consolidated"), *row("", *A)], 5,
              [(60, "Consolidated Works"), (142, "Standalone"), *row("", *B)]])
    assert t.heads[0] == "Basis"
    assert [(r.name, r.cells[0]) for r in t.rows] == [("Services One Limited", "Consolidated"),
                                                      ("Consolidated Works", "Standalone")]


def test_notes_and_paragraphs_are_no_part_of_the_table():
    prose = [(60, "The figures above are taken from the annual reports of the companies for the year")]
    t = find([prose, *HEAD, 5, row("First Limited", *A), row("Notes: as printed"), prose])
    assert [r.name for r in t.rows] == ["First Limited"] and "annual" not in t.header


def test_rows_on_the_next_page_join_where_the_columns_are_the_same_and_only_there():
    first = [*HEAD, 5, row("Peers"), 5, row("First Limited", *A)]
    t = find(first, [*HEAD, 5, row("Second Limited", *B)])
    assert t.pages == [0, 1] and [(r.name, r.group, r.page_index) for r in t.rows] == [
        ("First Limited", "Peers", 0), ("Second Limited", "Peers", 1)]
    other = [[(200, "Year"), (250, "Weight"), (300, "RoNW"), (350, "Mean"), (400, "Rank")], 5, row("FY26", *B)]
    assert find(first, other).pages == [0]


def test_no_table_without_the_wanted_headings_or_with_too_few_figures():
    assert find([*HEAD, 5, row("First Limited", *A)], wanted=lambda t: "RoNW" in t.heads) is None
    assert find([*HEAD, 5, row("First Limited", "10", "20", "2", "10")]) is None


def test_a_second_table_right_below_the_first_and_the_basis_each_is_titled_with():
    """Krishna Buildspace prints one comparison on standalone figures and the next on consolidated ones."""
    title = [(60, "On a Standalone basis")], [(60, "Consolidated")]
    lines = [title[0], *HEAD, 5, row("First Limited", *A), 5, row("Second Limited", *B), 5,
             title[1], *HEAD, 5, row("First Limited", *B), 5, row("Second Limited", *A)]
    tables = find_tables([TextPage(0, None, words(lines))], lambda t: "P/E" in t.heads, group=GROUP)
    assert [t.basis for t in tables] == ["Standalone", "Consolidated"]
    assert [[(r.name, r.cells) for r in t.rows] for t in tables] == [
        [("First Limited", list(A)), ("Second Limited", list(B))], [("First Limited", list(B)), ("Second Limited", list(A))]]


def test_a_basis_word_cut_at_the_end_of_a_line_is_one():
    basis = [[(60, "Name"), (140, "Basis"), *HEAD[0]]]
    t = find([*basis, 5, [(60, "First Limited"), (142, "Consolidate"), *row("", *A)], 5,
              [(60, "Second Limited"), (142, "Standalon"), *row("", *B)]])
    assert [(r.name, r.cells[0]) for r in t.rows] == [("First Limited", "Consolidate"), ("Second Limited", "Standalon")]


def test_a_basis_word_goes_on_in_the_line_below():
    basis = [[(60, "Name"), (140, "Basis"), *HEAD[0]]]
    t = find([*basis, 5, [(60, "First Limited"), (142, "Consolid"), *row("", *A)], [(142, "ated")], 5,
              [(60, "Second"), (142, "Standalo"), *row("", *B)], [(60, "Limited"), (142, "ne")]])
    assert [(r.name, r.cells[0]) for r in t.rows] == [("First Limited", "Consolidated"), ("Second Limited", "Standalone")]


def test_a_financial_year_beside_the_names_is_a_column_and_no_part_of_them():
    year = [[(60, "Name"), (140, "Year"), *HEAD[0]]]
    t = find([*year, 5, [(60, "First"), (142, "March 31,"), *row("", *A)], [(60, "Limited"), (142, "2026")], 5,
              [(60, "Second Limited"), (142, "FY 2026"), *row("", *B)]])
    assert [(r.name, r.cells[1:]) for r in t.rows] == [("First Limited", list(A)), ("Second Limited", list(B))]


def test_a_figure_cut_over_two_lines_is_one():
    t = find([*HEAD, 5, row("First", "10", "20", "2", "57.5", "7"), row("Limited", "", "", "", "6"), 5,
              row("Second Limited", *B)])
    assert t.rows[0].cells == ["10", "20", "2", "57.56", "7"]


def test_a_name_may_start_with_a_number_and_a_serial_number_is_no_part_of_one():
    t = find([*HEAD, 5, row("360 One Limited", *A), 5, row("Second Limited", *B)])
    assert [(r.name, r.cells) for r in t.rows] == [("360 One Limited", list(A)), ("Second Limited", list(B))]
    t = find([*HEAD, 5, [(40, "1."), *row("First Limited", *A)], 5, [(40, "2."), *row("Second Limited", *B)]])
    assert [(r.name, r.cells) for r in t.rows] == [("First Limited", list(A)), ("Second Limited", list(B))]


def test_the_last_name_goes_on_beside_what_a_figure_leaves_for_the_next_line():
    t = find([*HEAD, 5, row("First Limited", *A), 5, row("Second", *B), [(60, "Company"), (350, "%")], row("Limited")])
    assert [r.name for r in t.rows] == ["First Limited", "Second Company Limited"]


def test_the_rest_of_a_name_begun_on_the_page_before_goes_back_to_it():
    """Tonbo's DRHP: the issuer's row ends the page as "Our" and the next one starts with "Company"."""
    first = [*HEAD, 5, row("First Limited", *A), 5, row("Our", *B)]
    rows = [*HEAD, row("Company"), 5, row("Third", *A), row("Limited"), 5, row("Fourth", *B), row("Limited")]
    assert [r.name for r in find(first, rows).rows] == ["First Limited", "Our Company", "Third Limited", "Fourth Limited"]
    whole = [*HEAD, 5, row("First Limited", *A), 5, row("Second Limited", *B)]                    # nothing to go on with
    assert [r.name for r in find(whole, rows).rows][1:3] == ["Second Limited", "Third Limited"]
