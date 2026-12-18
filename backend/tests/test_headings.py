"""Strength and strategy headings from the offer document's business section (s4_extract/headings.py)."""

import pymupdf

BOLD, PLAIN = "Times-Bold", "Times-Roman"


def _pdf(pages):
    """pages: lists of (text, font, size, x); one line per entry, 14 points apart."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for text, font, size, x in lines:
            page.insert_text((x, y), text, fontname=font, fontsize=size)
            y += 14
    return doc


def body(n=3):
    return [("Some body text that runs on as a paragraph of the business section.", PLAIN, 10, 72)] * n


def test_items_under_each_heading_across_pages_wrapped_heading_joined_table_header_skipped():
    from app.pipeline.s4_extract.headings import extract_headings

    pdf = _pdf([
        [("OUR STRENGTHS", BOLD, 10, 72), ("Leading technology provider with proprietary products", BOLD, 10, 72),
         *body(), ("Particulars of the table heading row", BOLD, 9, 90), *body(),
         ("Asset light business model driving innovation in", BOLD, 10, 72), ("defence electronics.", BOLD, 10, 72),
         *body()],
        [("Sound financials with healthy performance", BOLD, 10, 72), *body(), ("OUR STRATEGIES", BOLD, 10, 72),
         ("Continued investment in research and development", BOLD, 10, 72), *body(),
         ("Expansion into new geographies", BOLD, 10, 72), *body(), ("OUR PRODUCTS", BOLD, 10, 72),
         ("Thermal imaging cores and weapon sights", BOLD, 10, 72)],
    ])
    out = extract_headings(pdf)
    got = {c.field_name: c.value for c in out.candidates}
    assert got["issuer.strengths"] == [
        {"text": "Leading technology provider with proprietary products", "page_index": 0},
        {"text": "Asset light business model driving innovation in defence electronics", "page_index": 0},
        {"text": "Sound financials with healthy performance", "page_index": 1}]
    assert [x["text"] for x in got["issuer.strategies"]] == [
        "Continued investment in research and development", "Expansion into new geographies"]
    (c,) = [c for c in out.candidates if c.field_name == "issuer.strengths"]
    assert c.page_index == 0 and c.rule == "headings.bold_lines"


def test_no_heading_or_a_single_item_is_an_issue_never_a_guess():
    from app.pipeline.s4_extract.headings import extract_headings

    pdf = _pdf([[("OUR STRENGTHS", BOLD, 10, 72), ("Only one strength heading here", BOLD, 10, 72), *body(),
                 ("OUR PRODUCTS", BOLD, 10, 72)]])
    out = extract_headings(pdf)
    assert out.candidates == []
    assert {i.field_name for i in out.issues} == {"issuer.strengths", "issuer.strategies"}
