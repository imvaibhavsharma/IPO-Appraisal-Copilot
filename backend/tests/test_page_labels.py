"""Printed page labels (design §4.2): citations show the number printed on the page, not the PDF index.
Synthetic cases cover the logic; the real RHP and DRHP run when data/raw is present (it is not in git or CI)."""

from pathlib import Path

import pytest

from app.pipeline.s2_parse.page_labels import assign_labels, footer_candidates, roman_to_int

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"


def w(x0, y0, x1, y1, text, block=0, line=0, word=0):
    return (x0, y0, x1, y1, text, block, line, word)


def test_footer_number_alone_on_its_line_is_a_candidate():
    words = [w(72, 100, 300, 112, "Body"), w(290, 795, 305, 806, "89", block=9)]
    assert footer_candidates(words, 595, 842) == ["89"]


def test_word_processors_own_page_footer_is_a_candidate():
    """ "65 | P a g e", each letter a word of its own (Vibhor Steel Tubes)."""
    texts = ["65", "|", "P", "a", "g", "e"]
    words = [w(468 + 9 * i, 779, 476 + 9 * i, 790, t, 1, 0, i) for i, t in enumerate(texts)]
    assert footer_candidates(words, 595, 842) == ["65"]
    assert footer_candidates([*words, w(530, 779, 560, 790, "twelve", 1, 0, 6)], 595, 842) == []


def test_number_inside_a_sentence_is_not_a_candidate():
    words = [w(72, 800, 90, 810, "Note", 9, 0, 0), w(92, 800, 100, 810, "12", 9, 0, 1), w(102, 800, 140, 810, "applies", 9, 0, 2)]
    assert footer_candidates(words, 595, 842) == []


def test_header_number_is_used_only_without_a_footer_number():
    header = w(290, 20, 305, 30, "17", block=1)
    footer = w(290, 795, 305, 806, "18", block=9)
    assert footer_candidates([header, footer], 595, 842) == ["18"]
    assert footer_candidates([header], 595, 842) == ["17"]


def test_roman_numerals_are_strict():
    assert roman_to_int("xii") == 12 and roman_to_int("IV") == 4
    assert roman_to_int("mid") is None and roman_to_int("iiii") is None and roman_to_int("") is None


def test_continuous_sequence_with_unnumbered_cover():
    cands = [["2025"], [], [], ["1"], ["2"], ["3"]]
    assert assign_labels(cands) == [None, None, None, "1", "2", "3"]


def test_jump_in_printed_numbers_follows_the_print():
    # DRHP: ... 311, 312, then 314, 315 (printed page 313 is not in the PDF)
    cands = [["310"], ["311"], ["312"], ["314"], ["315"]]
    assert assign_labels(cands) == ["310", "311", "312", "314", "315"]


def test_page_without_a_printed_number_gets_none_never_an_inferred_one():
    cands = [["1"], ["2"], [], ["4"], ["5"]]
    assert assign_labels(cands) == ["1", "2", None, "4", "5"]


def test_isolated_number_matching_the_dominant_offset_is_kept():
    cands = [["1"], ["2"], [], ["4"], [], ["6"], ["7"]]
    assert assign_labels(cands)[3] == "4"


def test_stray_isolated_number_off_the_sequence_is_dropped():
    cands = [["1"], ["2"], ["3"], ["2026"], ["5"], ["6"]]
    assert assign_labels(cands) == ["1", "2", "3", None, "5", "6"]


def test_roman_front_matter_then_arabic_body():
    cands = [[], ["i"], ["ii"], ["iii"], ["1"], ["2"]]
    assert assign_labels(cands) == [None, "i", "ii", "iii", "1", "2"]


def test_embedded_pdf_labels_fill_pages_without_a_printed_number():
    cands = [[], ["1"], ["2"]]
    assert assign_labels(cands, pdf_labels=["Cover", "1", "2"]) == ["Cover", "1", "2"]


def test_printed_number_wins_over_embedded_label():
    assert assign_labels([["5"], ["6"]], pdf_labels=["1", "2"]) == ["5", "6"]


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_labels_match_the_gold_citations():
    import pymupdf
    import yaml

    from app.pipeline.s2_parse.text_layer import page_words
    with pymupdf.open(RAW / "rhp.pdf") as doc:
        cands = [footer_candidates(page_words(p), p.rect.width, p.rect.height) for p in doc]
    labels = assign_labels(cands)
    assert labels[:5] == [None] * 5
    assert all(labels[i] == str(i - 4) for i in range(5, len(labels)))
    gold = yaml.safe_load((RAW.parents[1] / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))
    for key, entry in {**gold["fields"], **gold["issuer_reported"]}.items():
        src = entry.get("source") or {}
        if src.get("doc") == "rhp":
            assert labels[src["pdf_page_index"]] == src["page_label"], key


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_rating_quote_and_issuer_reported_growth_are_where_gold_cites_them():
    import pymupdf
    import yaml

    gold = yaml.safe_load((RAW.parents[1] / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))
    rating = gold["fields"]["issuer.credit_rating"]
    growth = gold["issuer_reported"]["financial.revenue_growth_issuer_reported"]
    with pymupdf.open(RAW / "rhp.pdf") as doc:
        page = doc[rating["source"]["pdf_page_index"]]
        assert page.search_for(rating["quote"])
        assert page.get_textbox(pymupdf.Rect(rating["parts"]["grade_outlook"])).strip() == "BBB+/Stable"
        page = doc[growth["source"]["pdf_page_index"]]
        fy25 = growth["values"]["FY25"]
        assert page.get_textbox(pymupdf.Rect(fy25["bbox"])).strip() == fy25["printed"]


@pytest.mark.skipif(not (RAW / "drhp.pdf").exists(), reason="Tonbo DRHP not in data/raw (shared via Drive)")
def test_real_drhp_follows_its_numbering_jump():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words
    with pymupdf.open(RAW / "drhp.pdf") as doc:
        cands = [footer_candidates(page_words(p), p.rect.width, p.rect.height) for p in doc]
    labels = assign_labels(cands)
    assert labels[316] == "312" and labels[317] == "314" and labels[318] == "315"
    assert sum(lbl is not None for lbl in labels) >= 530
