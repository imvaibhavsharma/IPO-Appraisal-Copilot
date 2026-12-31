"""Strength and strategy headings from the offer document's business section (s4_extract/headings.py)."""

import pymupdf
import pytest

from app.pipeline.s4_extract.headings import extract_headings

BOLD, SLANT, ITALIC, PLAIN = "Times-Bold", "Times-BoldItalic", "Times-Italic", "Times-Roman"
TEXT = "Some body text that runs on as a paragraph of the business section and fills the line to its end."


def _pdf(pages):
    """pages: lists of (text, font, size, x), 12 points apart; None is a blank line; a list is one row of cells."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for entry in lines:
            for text, font, size, x in entry if isinstance(entry, list) else [entry] if entry else []:
                page.insert_text((x, y), text, fontname=font, fontsize=size)
            y += 12
    return doc


def head(text, font=BOLD, x=72, size=10):
    return [None, (text, font, size, x)]


def item(text, font=SLANT, x=72, size=10, n=2, body_x=None):
    return [*head(text, font, x, size), None, *body(n, body_x or x)]


def body(n=2, x=72):
    return [(TEXT, PLAIN, 10, x)] * n


def read(pages, only=None):
    out = extract_headings(_pdf(pages), only)
    return {c.field_name.split(".")[1]: [x["text"] for x in c.value] for c in out.candidates}, out


def test_items_under_each_heading_across_pages_wrapped_heading_joined_table_header_skipped():
    got, out = read([
        [*head("OUR STRENGTHS"), *item("Leading technology provider with proprietary products", BOLD),
         ("Particulars of the table heading row", BOLD, 9, 90), *body(), None,
         ("Asset light business model driving innovation in", BOLD, 10, 72), ("defence electronics.", BOLD, 10, 72),
         None, *body()],
        [("Sound financials with healthy performance", BOLD, 10, 72), None, *body(), *head("OUR STRATEGIES"),
         *item("Continued investment in research and development", BOLD),
         *item("Expansion into new geographies", BOLD), *head("OUR PRODUCTS"),
         *item("Thermal imaging cores and weapon sights", BOLD)],
    ])
    (c,) = [c for c in out.candidates if c.field_name == "issuer.strengths"]
    assert c.value == [
        {"text": "Leading technology provider with proprietary products", "page_index": 0},
        {"text": "Asset light business model driving innovation in defence electronics", "page_index": 0},
        {"text": "Sound financials with healthy performance", "page_index": 1}]
    assert got["strategies"] == ["Continued investment in research and development", "Expansion into new geographies"]
    assert c.page_index == 0 and c.rule == "headings.bold_lines"


@pytest.mark.parametrize(("strengths", "strategies"), [
    ("Our Strengths", "Our Strategies"), ("Competitive strengths", "Growth strategies"),
    ("OUR COMPETITIVE STRENGTHS", "KEY GROWTH STRATEGIES"), ("STRENGTHS", "BUSINESS STRATEGY"),
    ("Our Key Competitive Strengths", "Our Growth Strategies"), ("Our Competitive Advantages", "Strategic Priorities")])
def test_headings_in_capitals_or_not_and_the_next_section_ends_the_strategies(strengths, strategies):
    got, _ = read([[*head(strengths), *item("Large customer base across India"), *item("Experienced promoters and team"),
                    *head(strategies), *item("Expand our product portfolio"), *item("Enter new export markets"),
                    *head("Description of Our Business"), *item("Product portfolio of the company")]])
    assert got == {"strengths": ["Large customer base across India", "Experienced promoters and team"],
                   "strategies": ["Expand our product portfolio", "Enter new export markets"]}


def test_numbered_items_keep_their_place_when_one_is_set_in_another_style():
    got, _ = read([[*head("Our Strengths"),
                    None, [("1.", SLANT, 10, 72), ("Integrated manufacturing facilities", SLANT, 10, 100)], None, *body(2, 100),
                    None, ("2.Long standing customer relationships", BOLD, 10, 72), None, *body(),
                    *item("3. Track record of healthy growth"), *head("Strategies"),
                    *item("a)Expand our customer base"), *item("b)Reduce the debt of our Company")]])
    assert got == {"strengths": ["Integrated manufacturing facilities", "Long standing customer relationships",
                                 "Track record of healthy growth"],
                   "strategies": ["Expand our customer base", "Reduce the debt of our Company"]}


def test_a_gap_in_the_printed_numbers_is_an_issue():
    got, out = read([[*head("Our Strengths"), *item("1. Integrated manufacturing facilities"),
                      *item("2. Long standing customer relationships"), *item("4. Track record of healthy growth")]])
    assert "strengths" not in got
    assert "skip one" in next(i.reason for i in out.issues if i.field_name == "issuer.strengths")


def test_captions_sub_headings_and_titles_quoted_in_a_sentence_are_no_items():
    table = [None, [("Particulars", BOLD, 10, 75), ("Fiscal 2026", BOLD, 10, 260), ("Fiscal 2025", BOLD, 10, 380)],
             [("Customers", PLAIN, 10, 75), ("120", PLAIN, 10, 270), ("90", PLAIN, 10, 390)]]
    got, _ = read([[*head("Our Strengths"), *item("Strong client retention over many years"),
                    *head("Indexed cohorts by half year", SLANT), *table, *head("Western India"), None, *body(),
                    *head("Wallet share expansion within hotels", ITALIC), None, *body(),
                    ("we will use the net proceeds as described in the section titled Objects of the Offer", PLAIN, 10, 72),
                    ("Investment in a new facility for our Company, on page 171 of this document", SLANT, 10, 72), *body(),
                    *item("Experienced promoters and team"), *head("Our Strategies"),
                    *item("Expand our product portfolio"), *item("Enter new export markets")]])
    assert got["strengths"] == ["Strong client retention over many years", "Experienced promoters and team"]


def test_items_set_further_in_than_their_heading_end_at_the_next_heading_further_out():
    got, _ = read([[*head("Our Strategies", SLANT), *item("Broaden our customer base", x=108),
                    *item("Focus on the domestic market", x=108), *head("Our Products"), *item("Rings and pendants", x=108)]])
    assert got == {"strategies": ["Broaden our customer base", "Focus on the domestic market"]}


def test_points_marked_a_and_b_further_in_do_not_hide_the_item_above_them():
    """Clean Max: "1. Preserving Our Core Purpose" and, 25 points further in, "a) Market leadership ...". The list ends at
    the next heading, not in the section after it. The mark may also be a piece of its own."""
    def points(*texts):
        return [x for t in texts for x in (None, (t, ITALIC, 10, 111), *body(2, 114))]

    def apart(text):
        return [None, [(text[:2], ITALIC, 10, 100), (text[3:], ITALIC, 10, 121)], *body(2, 121)]

    got, _ = read([[*head("Our Strategies"), None, ("1. Preserving our core purpose and values", SLANT, 10, 86), None,
                    *points("a) Focus on our customers", "b) Invest in our people"), None,
                    ("2. Evolving our operating practices", SLANT, 10, 86), None, *apart("a) Expand into new states")],
                   [*head("Business Description"), *item("Renewable energy power sales"), *item("Carbon credits")]])
    assert got == {"strategies": ["Preserving our core purpose and values", "Evolving our operating practices"]}


def test_bullets_that_head_a_paragraph_and_plain_one_line_titles():
    def bullet(text):
        return [None, ("• " + text, PLAIN, 11, 63), *body(2, 77)]

    def plain(text):
        return [None, (text, PLAIN, 10, 72), None, *body()]

    got, _ = read([[*head("OUR COMPETITIVE STRENGTHS"), [("Skilled workforce", BOLD, 10, 200)],
                    *bullet("Skilled Technical Workforce:"), *bullet("In-House Fabrication Facility"),
                    *head("BUSINESS STRATEGY"), *plain("Diversification into Container Leasing"),
                    *plain("Source: ICRA Report"), *plain("Expanding Market Reach and Network"), *head("PRODUCTS")]])
    assert got == {"strengths": ["Skilled Technical Workforce", "In-House Fabrication Facility"],
                   "strategies": ["Diversification into Container Leasing", "Expanding Market Reach and Network"]}


def test_key_strengths_of_a_product_or_competitor_only_when_nothing_else_is_headed_so():
    other = [*head("Key Strengths"), *item("Wide range of pumps in stock"), *item("Dealers in every state"),
             *item("Service within one day")]
    own = [*head("Our Strengths"), *item("Large customer base across India"), *item("Experienced promoters and team"),
           *head("OUR PRODUCTS")]
    assert read([other, own])[0]["strengths"] == ["Large customer base across India", "Experienced promoters and team"]
    assert len(read([other])[0]["strengths"]) == 3


def test_only_the_business_pages_are_read_and_the_whole_document_when_they_have_no_list():
    summary = [*head("Our Strengths"), *item("From the summary one"), *item("From the summary two"),
               *item("From the summary three")]
    own = [*head("Our Strengths"), *item("Large customer base across India"), *item("Experienced promoters and team")]
    assert len(read([summary, own], [1])[0]["strengths"]) == 2
    assert len(read([summary, own], [])[0]["strengths"]) == 3
    assert len(read([summary, body()], [1])[0]["strengths"]) == 3


def test_no_heading_or_a_single_item_is_an_issue_never_a_guess():
    got, out = read([[*head("OUR STRENGTHS"), *item("Only one strength heading here", BOLD), *head("OUR PRODUCTS")]])
    assert got == {}
    assert {i.field_name: i.reason for i in out.issues} == {
        "issuer.strengths": "no list of headings found under the strengths heading: not read",
        "issuer.strategies": "no strategies heading found: not read"}


def test_a_page_whose_text_stands_further_left_holds_items_too():
    """Gaja: the pages after a landscape one are set 13 points further left."""
    got, out = read([
        [*head("OUR STRENGTHS"), *item("Well established business model", x=72, n=4)],
        [*item("Focus on the high growth industry", x=59, n=4), *item("Experienced promoters and team", x=59, n=4)],
        [*body(4), *head("OUR STRATEGIES"), *item("Expand our product portfolio"), *item("Enter new export markets")]])
    assert got["strengths"] == ["Well established business model", "Focus on the high growth industry",
                                "Experienced promoters and team"]
    got, out = read([[*body(4)], [*body(4)], [*head("OUR STRENGTHS", x=50), *item("Focus on the high growth industry", x=50, n=4),
                                              *item("Experienced promoters and team", x=50, n=4)]])
    (c,) = [c for c in out.candidates if c.field_name == "issuer.strengths"]
    assert 49 <= c.bbox[0] <= 51                                                          # cited where it is printed


def test_a_bullet_further_in_is_a_point_under_an_item():
    dot, sub = "\u2022 ", "\u25aa "
    got, _ = read([[*head("Our Strengths"), None, (dot + "Experienced promoters and team", PLAIN, 10, 72), None, *body(x=80),
                    None, (dot + "Technology driving operations", PLAIN, 10, 72), None, *body(x=80), None,
                    (sub + "Direct integrations with airlines", PLAIN, 10, 90), None, *body(x=100), None,
                    (dot + "Long standing customer relationships", PLAIN, 10, 72), None, *body(x=80)]])
    assert got["strengths"] == ["Experienced promoters and team", "Technology driving operations",
                                "Long standing customer relationships"]


def test_a_space_in_a_piece_of_its_own_still_parts_two_words():
    from app.pipeline.s4_extract.headings import read_lines

    def span(text):
        return {"text": text, "size": 10.0, "flags": 16, "font": "Times-Bold"}

    class Page:
        def get_text(self, *_, **__):
            line = {"bbox": (72, 100, 300, 112), "spans": [span("Diversified"), span(" "), span("customer base")]}
            return {"blocks": [{"lines": [line]}, {}]}

    (ln,) = read_lines([Page()])
    assert ln.text == "Diversified customer base" and ln.bold
