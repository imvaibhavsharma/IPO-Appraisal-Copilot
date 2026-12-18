"""Text-layer field extractor (s4_extract/text_fields.py): rules, refusals, rating sentence, real RHP and ad vs gold."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.pipeline.s4_extract.text_fields import TextPage, extract_document, reading_text

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal


def words(*lines: str, y0: float = 100.0) -> list[tuple]:
    """One word box per word: 6 points a character, one line every 12 points, a block per line."""
    out = []
    for n, line in enumerate(lines):
        x, y = 50.0, y0 + 12 * n
        for k, w in enumerate(line.split()):
            out.append((x, y, x + 6 * len(w), y + 10, w, n, 0, k))
            x += 6 * len(w) + 6
    return out


def page(*lines: str, index: int = 0, section: str | None = "Cover page") -> TextPage:
    return TextPage(index, section, words(*lines))


COVER = ("RED HERRING PROSPECTUS Dated October 10, 2026",
         "TONBO IMAGING INDIA LIMITED",
         "CORPORATE IDENTITY NUMBER: U26700KA2003PLC033043",
         "DETAILS OF THE OFFER TO PUBLIC",
         "TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY AND SHARE RESERVATION",
         "Offer for Sale",
         "Not applicable",
         "Up to 12,174,046 Equity Shares of face value of ₹2 each aggregating to ₹[●] million",
         "Up to 12,174,046 Equity Shares of face value of ₹2 each aggregating to ₹[●] million")


def by_field(res):
    return {c.field_name: c for c in res.candidates}


def test_reading_text_maps_a_match_back_to_its_words():
    rt = reading_text(words("Bid lot of 21 shares", "and more"))
    start = rt.text.index("21")
    assert rt.box([(start, start + 2)]) == (116.0, 100.0, 128.0, 110.0)
    assert rt.box([(0, 3), (rt.text.index("more"), len(rt.text))]) == (50.0, 100.0, 98.0, 122.0)


def test_cover_name_cin_and_offer_row_with_boxes():
    res = extract_document("rhp", [page(*COVER)])
    got = by_field(res)
    assert got["issuer.legal_name"].value == "Tonbo Imaging India Limited"
    assert got["issuer.legal_name"].raw_text == "TONBO IMAGING INDIA LIMITED"
    assert got["issuer.cin"].value == "U26700KA2003PLC033043"
    assert got["issue.type"].value == "ofs"
    assert got["issue.ofs_shares"].value == D("12174046") and got["issue.ofs_shares"].base_unit == "shares"
    fv = got["issue.face_value"]
    assert fv.value == D("2") and fv.unit_as_printed == "₹" and fv.base_unit == "INR_per_share"
    assert got["issue.type"].bbox[1] == 160.0 and got["issue.type"].bbox[3] == 182.0   # TYPE and fresh issue cells
    assert len([c for c in res.candidates if c.field_name == "issue.face_value"]) == 1   # first match only
    assert all(c.page_index == 0 and c.bbox for c in res.candidates)
    assert not res.issues


# The APPL Containers RHP cover: CIN label in sentence case, promoters in a sentence, each offer cell spelt out.
SPELT = ("RED HERRING PROSPECTUS Dated: December 9, 2026",
         "APPL CONTAINERS LIMITED Corporate Identity Number: U28129GJ2021PLC126531",
         "REGISTERED OFFICE CONTACT PERSON EMAIL AND TELEPHONE WEBSITE",
         "Survey No.131-B, Shampara, Vartej, Bhavnagar- 364060, Gujarat, India Divya Reejwani Company Secretary",
         "THE PROMOTERS OF OUR COMPANY ARE HASMUKHBHAI MEGHJIBHAI VIRADIYA AND TIRTHRAJ HASMUKHBHAI VIRADIYA",
         "DETAILS OF THE OFFER TO THE PUBLIC",
         "TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY AND RESERVATION",
         "Fresh Issue and Offer for Sale",
         "Fresh issue of up to 12,30,000 Equity Shares of face value of ₹10 each aggregating up to ₹ [●] lakhs",
         "Offer for Sale of up to 25,15,000 Equity Shares of face value of ₹10 each aggregating up to ₹ [●] lakhs")


def test_cover_with_spelt_offer_cells_sentence_case_cin_and_promoters_sentence():
    res = extract_document("rhp", [page(*SPELT)])
    got = by_field(res)
    assert got["issuer.cin"].value == "U28129GJ2021PLC126531"
    assert got["issuer.legal_name"].raw_text == "APPL CONTAINERS LIMITED"
    assert got["issue.type"].value == "both" and got["issue.type"].rule == "cover.offer_row_spelt"
    assert got["issue.ofs_shares"].value == D("2515000") and got["issue.face_value"].value == D("10")
    assert got["issuer.promoters"].value == ["Hasmukhbhai Meghjibhai Viradiya", "Tirthraj Hasmukhbhai Viradiya"]
    assert got["issuer.registered_office"].value.startswith("Survey No.131-B") and \
        got["issuer.registered_office"].value.endswith("Gujarat, India")
    assert not res.issues
    # Tonbo's cover is read by its own rule only: the spelt-out rule never matches it
    assert not [c for c in extract_document("rhp", [page(*COVER)]).candidates if c.rule == "cover.offer_row_spelt"]
    # a spelt fresh-issue cell beside a TYPE cell that says offer for sale is refused, as for the Tonbo layout
    bad = list(SPELT)
    bad[7] = "Offer for Sale"
    res = extract_document("rhp", [page(*bad)])
    assert "issue.type" not in by_field(res)
    assert any(i.field_name == "issue.type" and "fresh issue cell prints" in i.reason for i in res.issues)


def test_issue_type_refused_when_the_cells_disagree_and_both_when_fresh_and_ofs():
    bad = list(COVER)
    bad[6] = "Up to ₹4,000 million"
    res = extract_document("rhp", [page(*bad)])
    assert "issue.type" not in by_field(res)
    assert any(i.field_name == "issue.type" and "fresh issue cell prints" in i.reason for i in res.issues)
    both = list(COVER)
    both[5], both[6] = "Fresh Issue and Offer for Sale", "Up to ₹4,000 million"
    assert by_field(extract_document("rhp", [page(*both)]))["issue.type"].value == "both"


def test_rules_are_scoped_to_their_document_type_and_section():
    assert not extract_document("rhp", [page(*COVER, section="Risk factors")]).candidates
    assert not extract_document("price_band_ad_en", [page(*COVER, section="Price band advertisement")]).candidates


def test_calendar_listing_brlms_and_registrar_on_the_inside_cover():
    res = extract_document("rhp", [page(
        "LISTING The Equity Shares offered through this Red Herring Prospectus are proposed to be listed on the",
        "Stock Exchanges, being BSE Limited (“BSE”) and National Stock Exchange of India Limited (“NSE”).",
        "NAME AND LOGO OF THE BOOK RUNNING LEAD MANAGERS CONTACT PERSON(S) TELEPHONE AND E-MAIL",
        "JM Financial Limited Prachee Dhuri Tel: +91 22 6630 3030 E-mail: tonbo.ipo@jmfl.com",
        "IIFL Capital Services Limited (formerly known as IIFL Securities Limited) Gaurav Mittal",
        "REGISTRAR TO THE OFFER NAME OF THE REGISTRAR CONTACT PERSON TELEPHONE AND E-MAIL",
        "KFin Technologies Limited Williams R",
        "BID/OFFER PERIOD ANCHOR INVESTOR BIDDING DATE Wednesday, October 14, 2026 BID/OFFER OPENS ON",
        "Thursday, October 15, 2026 BID/OFFER CLOSES ON(1) Monday, October 19, 2026", index=1)])
    got = by_field(res)
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]
    assert got["issue.brlms"].value == ["JM Financial Limited", "IIFL Capital Services Limited"]
    assert got["issue.brlms"].bbox[1] == 136.0 and got["issue.brlms"].bbox[3] == 158.0   # the two names' lines
    assert got["issue.registrar"].value == "KFin Technologies Limited"
    assert (got["issue.anchor_date"].value, got["issue.bid_open"].value, got["issue.bid_close"].value) == (
        date(2026, 10, 14), date(2026, 10, 15), date(2026, 10, 19))


def test_price_band_ad_reads_band_face_value_lot_dates_and_listing():
    res = extract_document("price_band_ad_en", [page(
        "ANCHOR INVESTOR BIDDING DATE : WEDNESDAY, OCTOBER 14, 2026",
        "BID/OFFER OPENS ON : THURSDAY, OCTOBER 15, 2026 (1)",
        "BID/OFFER CLOSES ON : MONDAY, OCTOBER 19, 2026",
        "PRICE BAND: `665.00 TO `700.00 PER EQUITY SHARE BEARING FACE VALUE OF `2 EACH.",
        "BIDS CAN BE MADE FOR A MINIMUM OF 21 EQUITY SHARES AND IN MULTIPLES OF 21 EQUITY SHARES",
        "THE EQUITY SHARES OF OUR COMPANY WILL GET LISTED ON THE MAIN BOARD OF BSE AND NSE.",
        section="Price band advertisement")])
    got = by_field(res)
    assert got["issue.price_band_lower"].value == D("665.00") and got["issue.price_band_lower"].raw_text == "`665.00"
    assert got["issue.price_band_upper"].value == D("700.00")
    assert got["issue.face_value"].value == D("2") and got["issue.lot_size"].value == D("21")
    assert got["issue.bid_close"].value == date(2026, 10, 19)
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]


def test_price_band_ad_reads_the_printed_pe_and_the_employee_discount():
    res = extract_document("price_band_ad_en", [page(
        "THE PRICE TO EARNINGS (P/E RATIO) BASED ON DILUTED EPS FOR FISCAL 2026 FOR THE COMPANY AT THE UPPER END",
        "OF THE PRICE BAND IS 78.83 TIMES AND AT THE LOWER END OF THE PRICE BAND IS 74.89 TIMES AS COMPARED TO",
        "*Offer size has been calculated considering the employee discount of `65 per Equity Share at Floor price",
        section="Price band advertisement")])
    got = by_field(res)
    assert got["valuation.pe_printed_upper"].value == D("78.83")
    assert got["valuation.pe_printed_lower"].value == D("74.89")
    assert got["issue.employee_discount"].value == D("65") and got["issue.employee_discount"].raw_text == "`65"
    assert all(c.bbox for c in res.candidates)
    ocr = extract_document("price_band_ad_en", [page(                               # a scanned ad: OCR reads ₹ as $
        "Offer size has been calculated considenng ihe employee discount of $65 per Equity Share at Floor price",
        section="Price band advertisement")])
    disc = by_field(ocr)["issue.employee_discount"]
    assert (disc.value, disc.raw_text, disc.unit_as_printed) == (D("65"), "$65", "₹")
    rhp = extract_document("rhp", [page("THE PRICE TO EARNINGS (P/E RATIO) BASED ON DILUTED EPS FOR FISCAL 2026 FOR "
                                        "THE COMPANY AT THE UPPER END OF THE PRICE BAND IS 78.83 TIMES AND AT THE "
                                        "LOWER END OF THE PRICE BAND IS 74.89 TIMES")])
    assert "valuation.pe_printed_upper" not in by_field(rhp)                       # the ad's wording only


@pytest.mark.skipif(not (RAW / "price_band_ad_en.pdf").exists(), reason="Tonbo ad not in data/raw (shared via Drive)")
def test_real_price_band_ad_prints_pe_78_83_and_74_89_and_a_rs_65_employee_discount():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "price_band_ad_en.pdf") as doc:
        pages = [TextPage(i, "Price band advertisement", page_words(doc[i])) for i in range(len(doc))]
    got = by_field(extract_document("price_band_ad_en", pages))
    assert (got["valuation.pe_printed_upper"].value, got["valuation.pe_printed_upper"].page_index) == (D("78.83"), 0)
    assert got["valuation.pe_printed_lower"].value == D("74.89")
    assert (got["issue.employee_discount"].value, got["issue.employee_discount"].page_index) == (D("65"), 0)


SENTENCE = ("As on the date of this RHP, our banking facilities have been assigned a long term rating of BBB+/Stable "
            "and a short term rating of A2 by Crisil Ratings Limited.")


def rating(*lines, declared=None, cover=("Dated October 10, 2026",)):
    pages = [page(*cover), page(*lines, index=74, section="Risk factors")]
    return [c for c in extract_document("rhp", pages, declared_date=declared).candidates
            if c.field_name == "issuer.credit_rating"]


def test_rating_sentence_keeps_term_instrument_outlook_and_the_rhp_date():
    (c,) = rating(SENTENCE)
    long, short = c.value
    assert long == {"text": "BBB+/Stable", "agency": "Crisil Ratings Limited", "grade": "BBB+", "outlook": "Stable",
                    "term": "long", "instrument": "long-term bank facilities", "rating_date": None,
                    "as_on": "2026-10-10", "as_on_source": "RHP date"}
    assert short["grade"] == "A2" and short["term"] == "short" and short["outlook"] is None
    assert c.page_index == 74 and c.raw_text == SENTENCE


def test_rating_never_fills_what_the_sentence_does_not_print():
    (c,) = rating("Our Company has been assigned a long term rating of A+ by ICRA Limited on March 3, 2026.")
    (r,) = c.value
    assert r["instrument"] is None and r["outlook"] is None and r["rating_date"] == "2026-03-03"
    assert r["as_on"] is None and r["agency"] == "ICRA Limited"
    (c,) = rating(SENTENCE, cover=("RED HERRING PROSPECTUS",), declared=date(2026, 10, 9))
    assert c.value[0]["as_on"] == "2026-10-09" and c.value[0]["as_on_source"] == "declared document date"
    (c,) = rating(SENTENCE, cover=("RED HERRING PROSPECTUS",))
    assert c.value[0]["as_on"] is None
    assert rating("Our Company has not obtained any IPO grading; the IPO grade rating by CARE is not applicable.") == []


def test_wholly_owned_subsidiaries_only_from_the_restated_statement_wording():
    text = ("The Company did not have any subsidiaries prior to Fiscal 2024. The wholly owned subsidiaries, Tonbo "
            "Systems Pty Ltd and Tonbo LLC, were incorporated on July 10, 2024 and September 3, 2024.")
    res = extract_document("rhp", [page(text, index=342, section="Restated financial information")])
    (c,) = res.candidates
    assert (c.field_name, c.value, c.page_index) == ("issuer.subsidiaries_wholly_owned", "yes", 342)
    assert not extract_document("rhp", [page(text, section="Our business")]).candidates        # section-scoped
    weaker = "Our subsidiaries, Tonbo Systems Pty Ltd and Tonbo LLC, were incorporated in Fiscal 2025."
    assert not extract_document("rhp", [page(weaker, section="Restated financial information")]).candidates


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_states_the_subsidiaries_are_wholly_owned_on_printed_page_338():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Restated financial information", page_words(doc[i])) for i in range(330, 420)]
    found = [c for c in extract_document("rhp", pages).candidates if c.field_name == "issuer.subsidiaries_wholly_owned"]
    assert [(c.value, c.page_index) for c in found] == [("yes", 342)]                 # printed page 338


def test_promoter_and_group_pre_offer_percentage_from_the_shareholding_pattern_row():
    row = ("Total (A) Promoters and Promoter Group 4 1,06,42,300 - - 1,06,42,300 18.57 1,06,42,30 0 - "
           "1,06,42,30 0 18.57 - 10,642,300 18.57")
    res = extract_document("rhp", [page("Our shareholding pattern", row, index=128, section="Capital structure")])
    (c,) = [c for c in res.candidates if c.field_name == "shareholding.promoter_pre_pct"]
    assert (c.value, c.base_unit, c.page_index, c.raw_text) == (D("0.1857"), "ratio", 128, "18.57")
    (n,) = [c for c in res.candidates if c.field_name == "shareholding.promoter_pre_shares"]
    assert (n.value, n.base_unit, n.raw_text) == (D("10642300"), "shares", "1,06,42,300")
    assert not extract_document("rhp", [page(row, section="Our business")]).candidates           # section-scoped
    differ = row.replace("- - 1,06,42,300 18.57", "- - 1,06,42,301 18.57", 1)                   # IV and VII disagree
    res = extract_document("rhp", [page(differ, section="Capital structure")])
    assert not res.candidates and "differs" in res.issues[0].reason
    promoters_only = "(A) Promoters 3 99,82,600 - - 99,82,600 17.43"                            # not the group
    assert not extract_document("rhp", [page(promoters_only, section="Capital structure")]).candidates


def test_employee_reservation_from_the_capital_structure_offer_lines():
    lines = ("C) PRESENT OFFER(2)", "1. Offer for Sale of 12,174,046 Equity Shares of face value of ₹2 each",
             "2. The Offer includes:", "3. Employee Reservation Portion of up to 14,000 Equity Shares of face value of "
             "₹2 each(3) 28,000 [●]", "Net Offer of [●] Equity Shares of face value of ₹2 each [●] [●]")
    res = extract_document("rhp", [page(*lines, index=110, section="Capital structure")])
    (c,) = [c for c in res.candidates if c.field_name == "issue.employee_reservation_shares"]
    assert (c.value, c.base_unit, c.page_index, c.raw_text) == (D("14000"), "shares", 110, "14,000")
    assert not extract_document("rhp", [page(*lines, section="Definitions and abbreviations")]).candidates


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_employee_reservation_14_000_on_printed_page_106():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Capital structure", page_words(doc[i])) for i in range(105, 135)]
    found = [c for c in extract_document("rhp", pages).candidates
             if c.field_name == "issue.employee_reservation_shares"]
    assert [(c.value, c.page_index) for c in found] == [(D("14000"), 110)]


def test_issuer_industry_is_the_rhps_own_wording_in_risk_factors_or_our_business():
    text = ("10. Our Company operates in the defence electronics sector, which is exposed to the complexities of "
            "government procurement processes.")
    res = extract_document("rhp", [page(text, index=26, section="Risk factors")])
    (c,) = [c for c in res.candidates if c.field_name == "issuer.industry"]
    assert (c.value, c.page_index, c.raw_text) == ("defence electronics", 26, "defence electronics")
    assert not extract_document("rhp", [page(text, section="Industry overview")]).candidates  # third-party report
    vague = "Our Company operates in the market for advanced products and the related industry."
    assert not extract_document("rhp", [page(vague, section="Risk factors")]).candidates


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_industry_defence_electronics_on_printed_page_22():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Risk factors", page_words(doc[i])) for i in range(20, 80)]
    found = [c for c in extract_document("rhp", pages).candidates if c.field_name == "issuer.industry"]
    assert [(c.value, c.page_index) for c in found] == [("defence electronics", 26)]


def test_ip_ownership_is_the_issuers_own_statement_in_our_business():
    text = ("Our Company is one of the few companies in India with no dependence on external technology partners as "
            "it owns 100% of its intellectual property since Fiscal 2024, pursuant to assignment agreements.")
    res = extract_document("rhp", [page(text, index=257, section="Our business")])
    (c,) = [c for c in res.candidates if c.field_name == "issuer.ip_ownership"]
    assert (c.value, c.base_unit, c.page_index) == (D("1.00"), "ratio", 257)
    assert c.raw_text == "100" and c.bbox is not None                # the box covers the whole statement
    assert not extract_document("rhp", [page(text, section="Industry overview")]).candidates  # third-party report
    reported = ("As per the F&S Report, our Company is one of the few companies in India with no dependence on "
                "external technology partners as we own 100% of our intellectual property since Fiscal 2024.")
    assert not [c for c in extract_document("rhp", [page(reported, section="Our business")]).candidates
                if c.field_name == "issuer.ip_ownership"]


def test_ip_ownership_has_a_readable_label_and_is_a_placeholder_value():
    from app.pipeline.s8_generate.excel_working import label
    from app.pipeline.s8_generate.narrative import _slice_fields

    assert label("issuer.ip_ownership") == "Share of intellectual property owned"
    assert label("financial.revenue_from_operations") == "Revenue from operations"
    assert "issuer.ip_ownership" in _slice_fields()


AD_ROWS = ("3. Pre-Offer and post-Offer shareholding of our Promoters, the members of our Promoter Group",
           "Promoters (A)",
           "1. Ankit Kumar 3,036,700 5.30 2,456,700 4.29 2,456,700 4.29",
           "2. Cecilia D’Souza 1,977,500 3.45 1,747,500 3.05 1,747,500 3.05",
           "3. Arvind Kondangi Lakshmikumar 4,968,400 8.67 3,818,400 6.67 3,818,400 6.67",
           "Promoter Group (B)",
           "4. Vinimaya Advisory LLP 659,700 1.15 320,000 0.56 320,000 0.56",
           "Public Shareholders (top 10 Shareholders including certain Selling Shareholders) (C)",
           "5. CEAQ Singapore 14,590,200 25.47 10,435,104 18.22 10,435,104 18.22")


def test_promoter_post_offer_shares_sum_the_ads_promoter_and_group_rows_checked_against_the_rhp():
    from app.pipeline.s4_extract.text_fields import promoter_post_offer

    ad = [page(*AD_ROWS, index=4, section=None)]
    res = promoter_post_offer(ad, rhp_pre_shares=D("10642300"))
    (c,) = res.candidates
    assert (c.field_name, c.value, c.base_unit, c.page_index) == ("shareholding.promoter_post_shares",
                                                                  D("8342600"), "shares", 4)
    assert "Vinimaya Advisory LLP 320,000" in c.raw_text and "assuming full subscription" in c.raw_text
    assert "CEAQ" not in c.raw_text                                        # public shareholders are not promoters
    _, y0, _, y1 = c.bbox
    assert y0 < 120 and y1 > 160                                          # the rows, from Promoters (A) to (B)

    for rhp, why in ((D("10642301"), "the RHP prints 10,642,301"), (None, "no RHP pre-offer figure")):
        res = promoter_post_offer(ad, rhp_pre_shares=rhp)                  # nothing stored unless the pre rows
        assert not res.candidates and why in res.issues[0].reason          # add up to the RHP's printed total
    uneven = [page(*[r.replace("320,000 0.56 320,000", "320,000 0.56 321,000") for r in AD_ROWS], index=4,
                   section=None)]
    res = promoter_post_offer(uneven, rhp_pre_shares=D("10642300"))
    assert not res.candidates and "differs between the ends of the price band" in res.issues[0].reason
    assert not promoter_post_offer([page("no such table", section=None)], rhp_pre_shares=D("1")).candidates


OFS_SENTENCE = (
    "INITIAL PUBLIC OFFER OF UP TO 12,174,046 EQUITY SHARES OF FACE VALUE OF ₹2 EACH (“EQUITY SHARES”) OF TONBO",
    "IMAGING INDIA LIMITED FOR CASH AGGREGATING TO ₹[●] MILLION THROUGH AN OFFER FOR SALE (THE “OFFER”) OF UP TO",
    "1,150,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO ₹[●] MILLION BY ARVIND KONDANGI LAKSHMIKUMAR,",
    "UP TO 580,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO ₹[●] MILLION BY ANKIT KUMAR, UP TO 230,000",
    "EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO ₹[●] MILLION BY CECILIA D’SOUZA (COLLECTIVELY REFERRED",
    "TO AS THE “PROMOTER SELLING SHAREHOLDERS”), UP TO 339,700 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING",
    "TO ₹[●] MILLION BY VINIMAYA ADVISORY LLP (THE “PROMOTER GROUP SELLING SHAREHOLDER”), UP TO 9,153,196 EQUITY",
    "SHARES OF FACE VALUE OF ₹2 EACH BY CEAQ TECHNOLOGIES PTE. LTD. (COLLECTIVELY, “INVESTOR SELLING",
    "SHAREHOLDERS”), AND UP TO 721,150 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO ₹[●] MILLION BY",
    "SOME OTHER HOLDER (“OTHER SELLING SHAREHOLDERS” AND TOGETHER WITH THE PROMOTER SELLING SHAREHOLDERS,",
    "REFERRED TO AS THE “SELLING SHAREHOLDERS” AND SUCH EQUITY SHARES, THE “OFFERED SHARES”).")


def test_promoter_offered_sums_the_promoter_and_group_items_of_the_cover_offer_sentence():
    from app.pipeline.s4_extract.text_fields import promoter_offered

    res = promoter_offered([page(*OFS_SENTENCE, index=2)], ofs_shares=D("12174046"))
    (c,) = res.candidates
    assert (c.field_name, c.value, c.base_unit, c.page_index) == ("issue.promoter_ofs_shares", D("2299700"),
                                                                  "shares", 2)
    assert "VINIMAYA ADVISORY LLP 339,700" in c.raw_text and "CEAQ" not in c.raw_text
    assert "all 6 items add up to the offer for sale of 12,174,046" in c.raw_text
    _, y0, _, y1 = c.bbox
    assert y0 < 140 and y1 > 160                                          # the promoter items' lines

    wrong = promoter_offered([page(*OFS_SENTENCE, index=2)], ofs_shares=D("12174047"))
    assert not wrong.candidates and "add up to 12,174,046 but the offer for sale is 12,174,047" in wrong.issues[0].reason
    assert "no offer for sale share count" in promoter_offered([page(*OFS_SENTENCE)], ofs_shares=None).issues[0].reason
    unlabelled = [r.replace("(“OTHER SELLING SHAREHOLDERS” AND TOGETHER", "(AND TOGETHER") for r in OFS_SENTENCE]
    res = promoter_offered([page(*unlabelled)], ofs_shares=D("12174046"))
    assert not res.candidates and "without a group label" in res.issues[0].reason
    assert not promoter_offered([page(*OFS_SENTENCE, section="Risk factors")], ofs_shares=D("12174046")).candidates

    investors = ("OFFER FOR SALE OF UP TO 500 EQUITY SHARES OF FACE VALUE OF ₹10 EACH AGGREGATING TO ₹[●] MILLION",
                 "BY A FUND (THE “INVESTOR SELLING SHAREHOLDER”) AND SUCH SHARES BY THE “SELLING SHAREHOLDERS”")
    (none,) = promoter_offered([page(*investors)], ofs_shares=D("500")).candidates
    assert none.value == D("0") and "no promoter or promoter group selling shareholder" in none.raw_text


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_cover_promoters_and_group_offer_2_299_700_shares():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words
    from app.pipeline.s4_extract.text_fields import promoter_offered

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Cover page", page_words(doc[i])) for i in range(4)]
    (c,) = promoter_offered(pages, ofs_shares=D("12174046")).candidates
    assert c.value == D("2299700")


@pytest.mark.skipif(not (RAW / "price_band_ad_en.pdf").exists(), reason="Tonbo ad not in data/raw (shared via Drive)")
def test_real_price_band_ad_promoter_and_group_post_offer_8_342_600():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words
    from app.pipeline.s4_extract.text_fields import promoter_post_offer

    with pymupdf.open(RAW / "price_band_ad_en.pdf") as doc:
        pages = [TextPage(i, None, page_words(doc[i])) for i in range(len(doc))]
    (c,) = promoter_post_offer(pages, rhp_pre_shares=D("10642300")).candidates
    assert (c.value, c.page_index) == (D("8342600"), 4)


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_promoter_and_group_hold_18_57_percent_pre_offer_on_printed_page_124():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(i, "Capital structure", page_words(doc[i])) for i in range(105, 135)]
    found = [c for c in extract_document("rhp", pages).candidates if c.field_name == "shareholding.promoter_pre_pct"]
    assert [(c.value, c.page_index) for c in found] == [(D("0.1857"), 128)]
    x0, y0, x1, y1 = found[0].bbox
    assert x0 < 140 and x1 > 300 and y1 - y0 < 60                     # the row label to its column VIII cell


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists() or not (RAW / "price_band_ad_en.pdf").exists(),
                    reason="Tonbo documents not in data/raw (shared via Drive)")
def test_real_rhp_and_price_band_ad_match_the_gold_set_with_boxes_on_the_gold_box():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    gold = yaml.safe_load((REPO / "data" / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))["fields"]
    found = {}
    for doc_type, name in (("rhp", "rhp.pdf"), ("price_band_ad_en", "price_band_ad_en.pdf")):
        sections = {g["source"]["pdf_page_index"]: g["source"]["section"] for g in gold.values()
                    if g["source"]["doc"] == doc_type}
        with pymupdf.open(RAW / name) as doc:
            pages = [TextPage(i, sections.get(i), page_words(doc[i])) for i in range(len(doc))]
        for c in extract_document(doc_type, pages).candidates:
            found.setdefault((doc_type, c.field_name), c)
    checked = 0
    for key, g in gold.items():
        c = found.get((g["source"]["doc"], key))
        if g["source"]["doc"] == "anchor_filing" or c is None and key == "issuer.credit_rating":
            continue
        assert c is not None, key
        value = c.value.isoformat() if isinstance(c.value, date) else c.value
        expected = D(g["expected"]) if isinstance(c.value, Decimal) else g["expected"]
        assert value == expected, key
        assert c.page_index == g["source"]["pdf_page_index"], key
        gx0, gy0, gx1, gy1 = g["source"]["bbox"]
        x0, y0, x1, y1 = c.bbox
        assert x0 < gx1 and gx0 < x1 and y0 < gy1 and gy0 < y1, (key, c.bbox, g["source"]["bbox"])
        checked += 1
    assert checked == 16
    assert ("rhp", "issuer.credit_rating") in found


def test_store_candidates_cites_page_label_and_section_once_and_audits(session, tmp_path):
    import pymupdf
    from sqlalchemy import select

    from app.core.storage import LocalStorage
    from app.models.audit_event import AuditEvent
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.models.field_candidate import FieldCandidate
    from app.models.page import Page
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document
    from app.pipeline.s4_extract.text_fields import load_pages, store_candidates

    store = LocalStorage(tmp_path / "storage")
    pdf = pymupdf.open()
    p = pdf.new_page(width=595, height=842)
    for n, line in enumerate(COVER):
        p.insert_text((40, 100 + 14 * n), line.replace("₹", "Rs. "), fontname="helv", fontsize=9)
    case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="user:analyst")
    session.add(case)
    doc = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    for pg in parse_document(session, store, doc):
        pg.section = "Cover page"
    session.flush()
    res = extract_document(doc.doc_type, load_pages(session, store, doc))
    added = store_candidates(session, case.id, doc, res)
    assert {c.field_name for c in added} == {"issuer.legal_name", "issuer.cin", "issue.type", "issue.ofs_shares",
                                             "issue.face_value"}
    for c in added:                                       # the contract: page index, label, box on every candidate
        assert c.page_index == 0 and c.section == "Cover page" and c.bbox and len(c.bbox) == 4
        assert c.method.value == "Text" and c.reporting_basis.value == "Not applicable"
    label = session.scalars(select(Page.printed_label).where(Page.document_id == doc.id)).one()
    assert all(c.page_label == label for c in added)
    assert next(c for c in added if c.field_name == "issue.ofs_shares").value == D("12174046")
    assert next(c for c in added if c.field_name == "issue.type").value == "ofs"
    assert store_candidates(session, case.id, doc, res) == []                    # re-run inserts nothing
    assert len(session.scalars(select(FieldCandidate)).all()) == 5
    (event,) = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.text_fields_read")).all()
    assert event.after_value["candidates"] == 5


TIMETABLE = ("An indicative timetable in respect of the Offer is set out below: Event Indicative Date",
             "Bid/ Offer Closing Date Monday, October 19, 2026",
             "Finalisation of Basis of Allotment with the Designated Stock Exchange On or about Wednesday, October 21, 2026",
             "Initiation of refunds (if any, for Anchor Investors)/unblocking of funds from ASBA Account* On or about",
             "Thursday, October 22, 2026 Credit of Equity Shares to depository accounts On or about Thursday, October",
             "22, 2026 Commencement of trading of the Equity Shares on the Stock Exchanges On or about Friday,",
             "October 23, 2026")


def test_indicative_timetable_gives_the_refund_and_listing_dates_never_the_basis_of_allotment_date():
    got = by_field(extract_document("rhp", [page(*TIMETABLE, index=477, section="Terms of the offer")]))
    assert str(got["issue.refund_date"].value) == "2026-10-22" and str(got["issue.listing_date"].value) == "2026-10-23"
    drhp = ("Initiation of refunds (if any, for Anchor Investors)/unblocking of funds from ASBA Account On or about [●]",
            "Commencement of trading of the Equity Shares on the Stock Exchanges On or about [●]")
    assert "issue.refund_date" not in by_field(extract_document("drhp", [page(*drhp)]))     # blanks: nothing


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists() or not (RAW / "price_band_ad_en.pdf").exists(),
                    reason="Tonbo RHP or ad not in data/raw (shared via Drive)")
def test_real_rhp_and_ad_print_the_same_indicative_timetable():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    for name, kind, at in (("rhp.pdf", "rhp", 477), ("price_band_ad_en.pdf", "price_band_ad_en", 5)):
        with pymupdf.open(RAW / name) as doc:
            pages = [TextPage(i, None, page_words(doc[i])) for i in range(len(doc))]
        got = by_field(extract_document(kind, pages))
        assert (str(got["issue.refund_date"].value), got["issue.refund_date"].page_index) == ("2026-10-22", at), name
        assert str(got["issue.listing_date"].value) == "2026-10-23", name


def test_reservation_percentages_from_the_ad_banner_and_the_rhp_sentences():
    ad = by_field(extract_document("price_band_ad_en", [page(
        "NSE IS THE DESIGNATED STOCK EXCHANGE. QIB PORTION: NOT MORE THAN 50% OF THE NET OFFER | NON-INSTITUTIONAL",
        "PORTION: NOT LESS THAN 15% OF THE NET OFFER RETAIL PORTION: NOT LESS THAN 35% OF THE NET OFFER Our Company",
        section="Price band advertisement")]))
    assert (ad["issue.qib_pct"].value, ad["issue.nib_pct"].value, ad["issue.retail_pct"].value) == (
        D("0.50"), D("0.15"), D("0.35"))
    rhp = by_field(extract_document("rhp", [page(
        "not more than 50% of the Net Offer shall be available for allocation on a proportionate basis to Qualified",
        "Institutional Buyers (QIBs) ... Further, not less than 15% of the Net Offer shall be available for",
        "allocation to Non-Institutional Investors ... not less than 35% of the Net Offer shall be available for",
        "allocation to Retail Individual Investors", index=2)]))
    assert rhp["issue.retail_pct"].value == D("0.35") and rhp["issue.qib_pct"].page_index == 2


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists() or not (RAW / "price_band_ad_en.pdf").exists(),
                    reason="Tonbo RHP or ad not in data/raw (shared via Drive)")
def test_real_rhp_and_ad_print_the_same_category_split():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    for name, kind in (("rhp.pdf", "rhp"), ("price_band_ad_en.pdf", "price_band_ad_en")):
        with pymupdf.open(RAW / name) as doc:
            pages = [TextPage(i, None, page_words(doc[i])) for i in range(min(len(doc), 6))]
        got = by_field(extract_document(kind, pages))
        assert (got["issue.qib_pct"].value, got["issue.nib_pct"].value, got["issue.retail_pct"].value) == (
            D("0.50"), D("0.15"), D("0.35")), name


def test_cover_registered_office_promoters_and_the_objects_sentence():
    cover = page("TONBO IMAGING INDIA LIMITED CORPORATE IDENTITY NUMBER: U26700KA2003PLC033043 REGISTERED OFFICE",
                 "CORPORATE OFFICE CONTACT PERSON TELEPHONE AND E- MAIL WEBSITE No.3 Example Tower, 1st C Main,",
                 "Bengaluru 560 034, Karnataka, India No. 235, 18th Main, Bengaluru 560 095, Karnataka, India A Person",
                 "OUR PROMOTERS: ASHA RAO, VIKRAM MEHTA AND NEHA D’SOUZA DETAILS OF THE OFFER TO PUBLIC")
    got = by_field(extract_document("rhp", [cover]))
    assert got["issuer.registered_office"].value == "No.3 Example Tower, 1st C Main, Bengaluru 560034, Karnataka, India"
    assert got["issuer.promoters"].value == ["Asha Rao", "Vikram Mehta", "Neha D’Souza"]
    objects = by_field(extract_document("rhp", [page(
        "OBJECTS OF THE OFFER The objects of the Offer are to achieve the benefits of listing the Equity Shares on",
        "the Stock Exchanges and for the Offer for Sale. Each Selling Shareholder has", section="Objects of the offer")]))
    assert objects["issue.objects"].value == ("achieve the benefits of listing the Equity Shares on the Stock "
                                              "Exchanges and for the Offer for Sale")


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_cover_office_promoters_and_objects():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        pages = [TextPage(0, "Cover page", page_words(doc[0])), TextPage(138, "Objects of the offer", page_words(doc[138]))]
    got = by_field(extract_document("rhp", pages))
    assert got["issuer.registered_office"].value.endswith("Bengaluru 560034, Karnataka, India")
    assert got["issuer.promoters"].value == ["Ankit Kumar", "Arvind Kondangi Lakshmikumar", "Cecilia D’Souza"]
    assert got["issue.objects"].value.startswith("achieve the benefits of listing") and got["issue.objects"].page_index == 138


def test_nse_issue_information_gives_the_symbol():
    got = by_field(extract_document("official_filing", [page(
        "electronic records relating to such forms for a minimum period of three years.\" Symbol TONBO Issue Period",
        "15-Oct-2026 to 19-Oct-2026 Cut-off time", section=None)]))
    assert got["issuer.nse_symbol"].value == "TONBO"
    assert "issuer.nse_symbol" not in by_field(extract_document("rhp", [page("Symbol TONBO Issue Period", section=None)]))
