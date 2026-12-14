"""Board of directors reader (s4_extract/board.py): numbered entries over pages, refusals, real RHP."""

from pathlib import Path

import pytest

from app.pipeline.s4_extract.board import extract_board
from app.pipeline.s4_extract.text_fields import TextPage

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"


def page(index, *lines, section="Management"):
    out, y = [], 100.0
    for n, line in enumerate(lines):
        x = 50.0
        for k, w in enumerate(line.split()):
            out.append((x, y + 12 * n, x + 6 * len(w), y + 12 * n + 10, w, n, 0, k))
            x += 6 * len(w) + 6
    return TextPage(index, section, out)


def entry(no, name, designation, din=None):
    tail = f" DIN: {din}" if din else ""
    return f"{no}. {name} Designation: {designation} Address: 1 Main Road, Pune 411 001, Maharashtra, India{tail}"


def test_numbered_entries_over_two_pages_with_a_din_only_where_it_stands_in_the_entry():
    res = extract_board([page(10, "The following table sets forth details regarding our Board",
                              entry(1, "Asha Rao", "Chairperson and Independent Director", "01234567"),
                              entry(2, "Vikram Mehta", "Managing Director", None)),
                         page(11, entry(3, "Neha Iyer", "Nominee Director*", "07654321")),
                         page(12, "Brief profiles of our Directors Asha Rao is the Chairperson")])
    (c,) = res.candidates
    assert [d["name"] for d in c.value] == ["Asha Rao", "Vikram Mehta", "Neha Iyer"]
    assert c.value[1] == {"name": "Vikram Mehta", "designation": "Managing Director", "din": None}
    assert c.page_index == 10 and c.notes == ("continues on PDF page(s) 11",) and c.bbox


def test_a_gap_in_the_numbering_or_a_repeated_din_stores_nothing():
    gap = extract_board([page(10, entry(1, "Asha Rao", "Director", "01234567"), entry(3, "Neha Iyer", "Director"))])
    assert not gap.candidates and "without a gap" in gap.issues[0].reason
    twice = extract_board([page(10, entry(1, "Asha Rao", "Director", "01234567"),
                                entry(2, "Neha Iyer", "Director", "01234567"))])
    assert not twice.candidates and "DIN appears twice" in twice.issues[0].reason
    assert not extract_board([page(10, entry(1, "Asha Rao", "Director"), section="Risk factors")]).candidates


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
