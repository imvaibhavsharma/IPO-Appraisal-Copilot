"""Board of directors reader (s4_extract/board.py): the board table in the layouts RHPs print it, refusals, real RHP."""

from pathlib import Path

import pytest

from app.pipeline.s4_extract.board import extract_board
from app.pipeline.s4_extract.text_fields import TextPage

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
INTRO = (72, "The following table sets forth details regarding our Board as on the date of this Red Herring Prospectus")
HEADER = [(80, "Name, designation, date of birth, address,"), (90, "occupation, term and DIN")]


def width(word):
    return sum(3 if c in "iljtfrI.,:;'()/-" else 5 for c in word)


def page(index, *rows, section="Management", top=100.0):
    """Rows of one page, 12 points apart: a (x, text) pair, a list of them beside each other, or None for a blank line."""
    words = []
    for n, row in enumerate(rows):
        for x, text in [] if row is None else [row] if isinstance(row, tuple) else row:
            for w in text.split():
                words.append((x, top + 12 * n, x + width(w), top + 12 * n + 10, w, n, 0, 0))
                x += width(w) + 2.5
    return TextPage(index, section, words)


def director(name, designation, din, others="Nil"):
    return [(80, name), None, [(80, f"Designation: {designation}"), (400, "Indian companies")],
            (80, "Date of birth: May 14, 1957"), [(80, "Address: 1 Main Road, Pune 411 001,"), (400, others)],
            (80, "Maharashtra, India"), (80, "Occupation: Business"), *([(80, f"DIN: {din}")] if din else []), None]


def test_rows_over_two_pages_under_a_repeated_header_with_a_din_only_where_the_row_prints_one():
    res = extract_board([
        page(10, INTRO, None, *HEADER, None, *director("Asha Rao", "Chairperson and Independent Director", "01234567"),
             *director("Vikram Mehta", "Managing Director", None), (290, "289")),
        page(11, *HEADER, None, *director("Neha Iyer", "Nominee Director*", "07654321"),
             *director("Dr. Ravi K. Shah", "Independent Director", None), (290, "290")),
        page(12, *HEADER, (80, "DIN: 08705619"), None, (72, "Brief profiles of our Directors"),
             (72, "Asha Rao is the Chairperson of our Company"))])
    (c,) = res.candidates
    assert [(d["name"], d["designation"], d["din"]) for d in c.value] == [
        ("Asha Rao", "Chairperson and Independent Director", "01234567"), ("Vikram Mehta", "Managing Director", None),
        ("Neha Iyer", "Nominee Director", "07654321"), ("Dr. Ravi K. Shah", "Independent Director", "08705619")]
    assert c.page_index == 10 and c.notes == ("continues on PDF page(s) 11, 12",) and c.bbox


def test_a_name_at_the_foot_of_a_page_belongs_to_the_labels_on_the_next():
    first, second = director("Asha Rao", "Chairperson", "01234567"), director("Neha Iyer", "Nominee Director", "07654321")
    (c,) = extract_board([page(10, *HEADER, None, *first, second[0]), page(11, *HEADER, None, *second[1:])]).candidates
    assert [d["name"] for d in c.value] == ["Asha Rao", "Neha Iyer"]


def test_a_designation_in_a_column_of_its_own_centred_over_two_lines():
    header = [[(100, "Name, date of birth, address"), (290, "Designation"), (420, "Other Directorships")]]

    def row(name, din, *designation):
        beside = [[(315 - 2.5 * len(d), d)] for d in designation] + [[]]
        return [[(80, name), *beside[0], (400, "Indian Companies")], [*beside[1]] or None, (80, "Date of birth: May 14, 1957"),
                [(80, "Address: 1 Main Road, Pune 411 001,"), (400, "Alpha Metals Limited")], (80, f"DIN: {din}"), None]

    (c,) = extract_board([page(10, *header, None, *row("Asha Rao", "01234567", "Chairman and Managing", "Director"),
                               *row("Neha Iyer", "07654321", "Independent Director"))]).candidates
    assert [(d["name"], d["designation"]) for d in c.value] == [("Asha Rao", "Chairman and Managing Director"),
                                                               ("Neha Iyer", "Independent Director")]


def test_a_chairman_emeritus_is_no_director_unless_the_title_says_so():
    (c,) = extract_board([page(10, *HEADER, None, *director("Asha Rao", "Chairman Emeritus", "01234567"),
                               *director("Neha Iyer", "Chairman Emeritus and Non-Executive Director", "07654321"))]).candidates
    assert [d["name"] for d in c.value] == ["Neha Iyer"]
    assert c.notes == ("left out, not a director: Asha Rao (Chairman Emeritus)",)


@pytest.mark.parametrize("rows, reason", [
    ([*director("1. Asha Rao", "Director", "01234567"), *director("3. Neha Iyer", "Director", "07654321")], "without a gap"),
    ([*director("Asha Rao", "Director", "01234567"), *director("Neha Iyer", "Director", "01234567")], "DIN appears twice"),
    ([(72, "As on the date of this Red Herring Prospectus, our Board comprises of three (3) Directors, of whom one"),
      None, *HEADER, None, *director("Asha Rao", "Director", "01234567"), *director("Neha Iyer", "Director", None)],
     "2 directors read, but the section says the board has 3"),
    ([*director("Asha Rao", "Director", "01234567"), *director("Neha Iyer", "for five years", None)],
     "board entry 2 of 2 has no readable name or designation"),
])
def test_a_table_that_does_not_add_up_stores_nothing(rows, reason):
    res = extract_board([page(10, *rows)])
    assert not res.candidates and reason in res.issues[0].reason and res.issues[0].bbox


def test_only_the_management_section_is_read():
    rows = director("Asha Rao", "Director", "01234567")
    assert extract_board([page(10, *rows)]).candidates
    assert not extract_board([page(10, *rows, section="Risk factors")]).candidates


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_board_of_nine_directors():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Management", page_words(doc[i])) for i in range(300, 312)]
    (c,) = extract_board(pages).candidates
    names = [d["name"] for d in c.value]
    assert names[:3] == ["Sonal Shrivastava", "Arvind Kondangi Lakshmikumar", "Ankit Kumar"] and len(names) == 9
    assert c.value[0] == {"name": "Sonal Shrivastava", "designation": "Chairperson and Independent Director",
                          "din": "06497446"}
    assert c.page_index == 304


@pytest.mark.parametrize("said, stated", [("comprises of 10 Directors", 10), ("comprises 10 (Ten) Directors", 10),
                                          ("comprises of 2 (two) Directors", 2), ("has two Directors", 2)])
def test_the_number_of_directors_the_section_states(said, stated):
    rows = [*director("Asha Rao", "Director", "01234567"), *director("Neha Iyer", "Director", "07654321")]
    res = extract_board([page(10, (72, f"As on the date of this Red Herring Prospectus, our Board {said}"), None, *rows)])
    assert bool(res.candidates) is (stated == 2)
    assert res.candidates or f"2 directors read, but the section says the board has {stated}" in res.issues[0].reason


def test_a_column_that_starts_right_beside_the_longest_line_is_a_column():
    """Purple Style: a justified address ends 2.7 points before the bullets of the next column."""
    rows = []
    for name, din in (("Asha Rao", "01234567"), ("Neha Iyer", "07654321")):
        address = "Address: 1003, Casa Grande, Senapati Bapat Marg, Lower Parel (West),"
        right = 80 + sum(width(w) + 2.5 for w in address.split()) - 2.5
        rows += [[(80, name), (right + 2.7, "Indian companies:")],
                 [(80, "Designation: Director"), (right + 2.7, "Alpha Limited")], (80, address), (80, f"DIN: {din}"), None]
    (c,) = extract_board([page(10, *HEADER, None, *rows)]).candidates
    assert [(d["name"], d["designation"]) for d in c.value] == [("Asha Rao", "Director"), ("Neha Iyer", "Director")]


def test_a_numbered_name_starts_a_row_whatever_label_comes_first_in_it():
    """Hotel Polo Towers: one director's date of birth stands above the designation."""
    first = [[(60, "1."), (80, "Asha Rao")], None, (80, "Designation: Independent Director"),
             (80, "Date of birth: May 14, 1957"), (80, "DIN: 01234567"), None]
    second = [[(60, "2."), (80, "Neha Iyer")], None, (80, "Date of birth: June 1, 1985"),
              (80, "Designation: Independent Director"), (80, "DIN: 07654321"), None]
    (c,) = extract_board([page(10, *HEADER, None, *first, *second)]).candidates
    assert [(d["name"], d["designation"], d["din"]) for d in c.value] == [
        ("Asha Rao", "Independent Director", "01234567"), ("Neha Iyer", "Independent Director", "07654321")]
