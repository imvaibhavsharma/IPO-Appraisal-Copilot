"""Anchor allocation letter: rows, totals and the mutual fund and insurer schedules, cross-checked (s4_extract/anchor.py)."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.pipeline.s4_extract.anchor import extract_anchor, read_rows
from app.pipeline.s4_extract.text_fields import TextPage

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
_block = iter(range(10_000))


def line(x: float, y: float, text: str) -> list[tuple]:
    """One printed line as word boxes (5 pt a character, 3 pt between words)."""
    blk, out = next(_block), []
    for i, word in enumerate(text.split()):
        out.append((x, y, x + 5 * len(word), y + 10, word, blk, 0, i))
        x += 5 * len(word) + 3
    return out


def header(y: float, name: str) -> list[tuple]:
    return [*line(79, y, "S."), *line(118, y + 6, name), *line(264, y, "No. of Equity"),
            *line(457, y + 24, "Allocation Price (₹)")]


def row(y: float, serial: int, name: str, shares: str, pct: str, price: str, amount: str) -> list[tuple]:
    return [*line(74, y, f"{serial}."), *line(95, y - 6, name), *line(298, y, shares), *line(369, y, pct),
            *line(428, y, price), *line(478, y, amount)]


def total(y: float, shares: str, pct: str, amount: str) -> list[tuple]:
    return [*line(95, y, "TOTAL"), *line(287, y, shares), *line(365, y, pct), *line(467, y, amount)]


def letter(*, amount_2: str = "70,00,000.00", mf_name: str = "ALPHA MUTUAL FUND - GROWTH") -> list[TextPage]:
    p0 = [*line(72, 60, "has finalized the allocation of 30,000 Equity Shares in aggregate, to Anchor Investors"),
          *header(100, "Name of the Anchor Investor"),
          *row(150, 1, mf_name, "20,000", "66.67%", "700.00", "1,40,00,000.00"),
          *row(180, 2, "BETA LIFE INSURANCE COMPANY LIMITED", "10,000", "33.33%", "700.00", amount_2),
          *total(210, "30,000", "100.00%", "2,10,00,000.00"),
          *line(72, 240, "Out of the total allocation of 30,000 Equity Shares to the Anchor Investors, 20,000 Equity"),
          *line(72, 252, "Shares (i.e. 66.67% of the total allocation to Anchor Investors) were allocated to 1"),
          *line(72, 264, "domestic Mutual Funds applied through a total of 1 schemes.")]
    p1 = [*header(100, "Name of the Mutual Fund scheme"),
          *row(150, 1, "ALPHA MUTUAL FUND - GROWTH", "20,000", "66.67%", "700.00", "1,40,00,000.00"),
          *total(180, "20,000", "66.67%", "1,40,00,000.00")]
    return [TextPage(0, "Anchor allocation", p0), TextPage(1, "Anchor allocation", p1)]


def test_rows_totals_and_schedule_categories():
    res = extract_anchor(letter())
    assert not res.issues
    got = {c.field_name: c for c in res.candidates}
    assert got["anchor.total_shares"].value == D("30000") and got["anchor.total_shares"].base_unit == "shares"
    assert got["anchor.total_amount"].value == D("21000000.00") and got["anchor.total_amount"].base_unit == "INR"
    rows = got["anchor.allocations"].value
    assert [(r["name"], r["category"], r["shares"], r["amount"]) for r in rows] == [
        ("ALPHA MUTUAL FUND - GROWTH", "Mutual fund", "20000", "14000000.00"),
        ("BETA LIFE INSURANCE COMPANY LIMITED", None, "10000", "7000000.00")]   # no insurer schedule: not guessed


def test_a_row_that_does_not_add_up_is_an_issue_and_no_list():
    res = extract_anchor(letter(amount_2="70,00,100.00"))
    reasons = " | ".join(i.reason for i in res.issues)
    assert "10000 x 700.00 is not the printed 7000100.00" in reasons and "TOTAL prints" in reasons
    assert {c.field_name for c in res.candidates} == {"anchor.total_shares", "anchor.total_amount"}   # as printed


def test_a_schedule_row_missing_from_the_main_table_is_an_issue():
    res = extract_anchor(letter(mf_name="ALPHA FUND"))
    assert any("mf schedule row 1 'ALPHA MUTUAL FUND - GROWTH'" in i.reason and "not in the main table" in i.reason
               for i in res.issues)
    rows = next(c for c in res.candidates if c.field_name == "anchor.allocations").value
    assert [r["category"] for r in rows] == [None, None]


@pytest.mark.skipif(not (RAW / "anchor_letter.pdf").exists(), reason="anchor letter not in data/raw (shared via Drive)")
def test_real_tonbo_letter_matches_the_gold_set_and_its_own_subtotals():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "anchor_letter.pdf") as doc:
        pages = [TextPage(i, "Anchor allocation", page_words(p)) for i, p in enumerate(doc)]
    rows, totals, issues = read_rows(pages)
    assert not issues
    assert [sum(1 for r in rows if r.table == t) for t in ("main", "mf", "insurer")] == [43, 25, 9]
    assert {t.table: (t.shares, t.pct) for t in totals} == {"main": (D("3648013"), "100.00%"),
                                                            "mf": (D("2105565"), "57.72%"),
                                                            "insurer": (D("285810"), "7.83%")}
    res = extract_anchor(pages)
    assert not res.issues
    gold = yaml.safe_load((REPO / "data" / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))["fields"]
    got = {c.field_name: c for c in res.candidates}
    for key in ("anchor.total_amount", "anchor.total_shares"):
        assert got[key].value == D(gold[key]["expected"])
        assert got[key].page_index == gold[key]["source"]["pdf_page_index"]
        assert all(abs(a - b) < 0.5 for a, b in zip(got[key].bbox, gold[key]["source"]["bbox"], strict=True))
    alloc = got["anchor.allocations"].value
    cats = [a["category"] for a in alloc]
    assert (cats.count("Mutual fund"), cats.count("Life insurance"), cats.count(None)) == (25, 9, 9)
    assert sum(D(a["amount"]) for a in alloc if a["category"] == "Mutual fund") == D("1473895500.00")
    assert sum(D(a["amount"]) for a in alloc) == D("2553609100.00")
