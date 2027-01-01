"""Text-layer field extractor (s4_extract/text_fields.py): rules, refusals, rating sentence, real RHP and ad vs gold."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.pipeline.s4_extract import text_fields
from app.pipeline.s4_extract.text_fields import TextPage, extract_document, name_list, reading_text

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
    assert got["issue.type"].value == "both"
    assert got["issue.ofs_shares"].value == D("2515000") and got["issue.face_value"].value == D("10")
    assert got["issuer.promoters"].value == ["Hasmukhbhai Meghjibhai Viradiya", "Tirthraj Hasmukhbhai Viradiya"]
    assert got["issuer.registered_office"].value.startswith("Survey No.131-B") and \
        got["issuer.registered_office"].value.endswith("Gujarat, India")
    assert not res.issues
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


AD_BANDS = [     # the band as eight companies' ads print it; in some the rupee signs stand in a font run of their own, after it
    ("PRICE BAND: `760 TO `800 PER EQUITY SHARE OF FACE VALUE OF `2 EACH.", "760", "800", "2"),
    ("PRICE BAND: `413 TO `435 PER EQUITY SHARE BEARING FACE VALUE OF `10 EACH.", "413", "435", "10"),
    ("PRICE BAND: 1,065 TO 1,119 PER EQUITY SHARE OF FACE VALUE OF 10 EACH. ` ` ` THE FLOOR PRICE IS", "1065", "1119", "10"),
    ("THE ISSUE PRICE BAND: ₹ 21/- to ₹ 23/- PER EQUITY SHARE OF FACE VALUE OF ₹ 1/- EACH THE FLOOR PRICE", "21", "23", "1"),
]


@pytest.mark.parametrize(("line", "lower", "upper", "face"), AD_BANDS)
def test_the_price_band_is_read_however_the_ad_prints_the_rupee_sign(line, lower, upper, face):
    got = by_field(extract_document("price_band_ad_en", [page(line, section="Price band advertisement")]))
    assert [got[f"issue.{f}"].value for f in ("price_band_lower", "price_band_upper", "face_value")] == [
        D(lower), D(upper), D(face)]
    assert got["issue.price_band_upper"].unit_as_printed == "₹"


@pytest.mark.parametrize("line", ["PRICE BAND: `700 TO `665 PER EQUITY SHARE OF FACE VALUE OF `2 EACH.",       # upside down
                                  "PRICE BAND: `65 TO `700 PER EQUITY SHARE OF FACE VALUE OF `2 EACH."])       # a digit lost
def test_a_price_band_that_cannot_be_is_flagged_and_not_read(line):
    res = extract_document("price_band_ad_en", [page(line, section="Price band advertisement")])
    assert not {"issue.price_band_lower", "issue.price_band_upper"} & set(by_field(res))
    assert {i.field_name for i in res.issues} >= {"issue.price_band_lower", "issue.price_band_upper"}


@pytest.mark.parametrize(("line", "lot"), [
    ("BIDS CAN BE MADE FOR A MINIMUM OF 34 EQUITY SHARES BEARING FACE VALUE OF ` 10 EACH. AND IN MULTIPLES OF 34 EQUITY SHARES",
     "34"),
    ("BIDS CAN BE MADE FOR A MINIMUM OF 12,000 EQUITY SHARES AND IN MULTIPLES OF 6,000 EQUITY SHARES THEREAFTER", "6000"),
])
def test_the_lot_is_what_bids_are_made_in_multiples_of(line, lot):
    got = by_field(extract_document("price_band_ad_en", [page(line, section="Price band advertisement")]))
    assert got["issue.lot_size"].value == D(lot)


def test_an_sme_ad_gives_its_allocation_and_its_exchange():
    def read(nib):
        return extract_document("price_band_ad_en", [page(
            "THE EQUITY SHARES ARE PROPOSED TO BE LISTED ON THE SME PLATFORM OF BSE LIMITED (“BSE SME”). ALLOCATION OF THE ISSUE",
            "QIB PORTION NOT MORE THAN 11,83,000 EQUITY SHARES I.E. 49.81% OF THE NET ISSUE",
            "INDIVIDUAL INVESTORS PORTION NOT LESS THAN 8,32,000 EQUITY SHARES I.E. 35.03% OF THE NET ISSUE",
            f"NON-INSTITUTIONAL PORTION NOT LESS THAN 3,60,000 EQUITY SHARES I.E., {nib}% OF THE NET ISSUE",
            section="Price band advertisement")])

    got = by_field(read("15.16"))
    assert (got["issue.qib_pct"].value, got["issue.nib_pct"].value) == (D("0.4981"), D("0.1516"))
    assert "issue.retail_pct" not in got                                            # not the Mainboard's retail category
    assert got["issue.listing_exchanges"].value == ["BSE"]
    wrong = read("16.16")                                                           # 101%: one of the three is misread
    assert "issue.qib_pct" not in by_field(wrong) and {i.field_name for i in wrong.issues} == {"issue.qib_pct", "issue.nib_pct"}


BASED = "BASED ON DILUTED EPS FOR FISCAL 2026 FOR THE COMPANY AT THE"


@pytest.mark.parametrize(("line", "upper", "lower"), [
    (f"THE PRICE TO EARNINGS RATIO (“P/E”) {BASED} UPPER END OF THE PRICE BAND IS AS HIGH AS 220.81 TIMES AND AT THE LOWER "
     "END OF THE PRICE BAND IS 209.64 TIMES AS COMPARED TO THE AVERAGE INDUSTRY PEER GROUP P/E RATIO OF 93.06 TIMES",
     "220.81", "209.64"),
    (f"THE PRICE TO EARNINGS RATIO (P/E) {BASED} UPPER END OF THE PRICE BAND IS AS HIGH AS 44.62 AND AT THE LOWER END OF THE "
     "PRICE BAND IS 42.41 AS COMPARED TO THE AVERAGE INDUSTRY PEER GROUP P/E RATIO OF 148.00", "44.62", "42.41"),
    ("THE PRICE TO EARNING RATIO (“P/E”) BASED ON DILUTED EARNINGS PER SHARE (“EPS”) FOR FISCAL 2026 FOR THE COMPANY AT THE "
     "LOWER END OF THE PRICE BAND IS 31.71 TIMES, AND AT THE UPPER END OF THE PRICE BAND IS 33.31 TIMES, AS COMPARED TO",
     "33.31", "31.71"),
    ("THE PRICE TO EARNINGS RATIO (\"P/E\") BASED ON DILUTED EPS FOR FISCAL 2026 FOR OUR COMPANY AT THE UPPER END OF THE PRICE "
     "BAND (I.E. CAP PRICE) IS 12.05 TIMES AND AT THE LOWER END OF THE PRICE BAND (I.E. FLOOR PRICE) IS 11.39 TIMES",
     "12.05", "11.39"),
    ("THE PRICE TO EARNINGS (“P/E”) RATIO BASED ON DILUTED EPS FOR FINANCIAL YEAR 2024 AT THE UPPER END IS 32.12 TIMES. A "
     "DISCOUNT", "32.12", None),
    ("THE PRICE TO EARNINGS RATIO BASED ON DILUTED EPS FOR FINANCIAL YEAR 2023 FOR THE COMPANY AT THE HIGHER END OF THE PRICE "
     "BAND IS AS HIGH AS 292.74 TIMES AND AT THE LOWER END OF THE PRICE BAND IS 278.77 TIMES AS COMPARED TO", "292.74", "278.77"),
    ("THE PRICE TO EARNING RATIO BASED ON DILUTED EPS FOR FISCAL 2025 AT THE FLOOR PRICE IS 13.38 TIMES AND AT THE CAP PRICE IS "
     "14.65 TIMES. BIDS CAN BE MADE", "14.65", "13.38"),
    ("THE PRICE TO EARNING RATIO AT THE FLOOR PRICE IS 62.19 TIMES AND AT THE CAP PRICE IS 65.39 TIMES BASED ON THE DILUTED EPS "
     "FOR FINANCIAL YEAR ENDED AS MARCH 31, 2023.", "65.39", "62.19"),
])
def test_the_printed_pe_is_read_in_the_wordings_of_other_ads(line, upper, lower):
    got = by_field(extract_document("price_band_ad_en", [page(line, section="Price band advertisement")]))
    assert got["valuation.pe_printed_upper"].value == D(upper)
    assert ("valuation.pe_printed_lower" in got) == (lower is not None)
    if lower:
        assert got["valuation.pe_printed_lower"].value == D(lower)


def test_an_ad_states_the_discount_the_split_and_the_exchanges_in_other_wordings():
    def read(*lines):
        return by_field(extract_document("price_band_ad_en", [page(*lines, section="Price band advertisement")]))

    got = read("A DISCOUNT OF 59 PER EQUITY SHARE IS BEING OFFERED TO ELIGIBLE EMPLOYEES BIDDING IN THE EMPLOYEE RESERVATION",
               "QIB Portion: Not less than 75% of the Offer | Non-Institutional Portion: Not more than 15% of the Offer | Retail",
               "Portion: Not more than 10% of the Offer",
               "Initial Public Offer of equity shares on the main board of BSE Limited (“BSE”) and National Stock Exchange of",
               "India Limited (“NSE”, and together with BSE, the “Stock Exchanges”) in compliance with Chapter II",
               "Commencement of Trading of the Equity Shares On or about Monday, June 2, 2025 on the Stock Exchanges")
    assert got["issue.employee_discount"].value == D("59")
    assert [got[f"issue.{f}_pct"].value for f in ("qib", "nib", "retail")] == [D("0.75"), D("0.15"), D("0.10")]
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]
    assert got["issue.listing_date"].value == date(2025, 6, 2)
    got = read("BID/OFFER OPENS ON : WEDNESDAY, DECEMBER 20, 2023 # BID/OFFER CLOSES ON : FRIDAY, DECEMBER 22, 2023",
               "BID/OFFER PERIOD ANCHOR INVESTOR BIDDING DATE : TUESDAY, DECEMBER 19, 2023*",
               "QIB PORTION: NOT LESS THAT 75% OF THE OFFER | NON-INSTITUTIONAL PORTION: NOT MORE THAN 15% OF THE OFFER",
               "RETAIL PORTION: NOT MORE THAN 10% OF THE OFFER",
               "Commencement of trading of the Equity Shares on the On or about Tuesday, September 23, 2025 Stock Exchanges")
    assert [got[f"issue.{f}"].value for f in ("anchor_date", "bid_open", "bid_close")] == [
        date(2023, 12, 19), date(2023, 12, 20), date(2023, 12, 22)]
    assert got["issue.qib_pct"].value == D("0.75") and got["issue.listing_date"].value == date(2025, 9, 23)
    # a ceiling still to be decided is no discount, and an ad that names one exchange is not read as two
    got = read("MAY OFFER A DISCOUNT OF UP TO 10% OF THE OFFER PRICE TO THE ELIGIBLE EMPLOYEES",
               "THE EQUITY SHARES OF THE COMPANY WILL GET LISTED ON MAIN BOARD PLATFORM OF BSE LIMITED IN COMPLIANCE WITH")
    assert "issue.employee_discount" not in got and got["issue.listing_exchanges"].value == ["BSE"]
    got = read("THE EQUITY SHARES WILL GET LISTED ON THE MAIN BOARD OF BSE LIMITED (“BSE”) AND NATIONAL STOCK EXCHANGE OF INDIA",
               "LIMITED (“NSE”).")
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]
    got = read("THE EQUITY SHARES WILL GET LISTED ON THE MAIN BOARD OF BSE, NSE.")
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]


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


def test_the_instrument_a_neighbouring_sentence_says_was_rated():
    before = ("As at September 2026, CRISIL Ratings Limited had rated our total bank loan facilities of ₹440 crore. ",
              "Our long-term rating was CRISIL BBB/Stable and our short-term rating was CRISIL A3+.")
    for c in rating(*before):
        assert [r["instrument"] for r in c.value] == ["long-term bank facilities", "short-term bank facilities"], c.rule
        assert any("had" not in n and "rated our total bank loan facilities" in n for n in c.notes)
    own = "We have been assigned a long term rating of CRISIL BBB+/Stable by CRISIL on November 9, 2026. "
    after = "The table below sets out the credit ratings assigned by CRISIL to our long-term bank facilities for the period."
    assert {c.value[0]["instrument"] for c in rating(own, after)} == {"long-term bank facilities"}
    # several kinds, or another company's: which one this rating is for is not said
    several = "The ratings assigned by CRISIL to our bank facilities and non-convertible debentures are set out below."
    other = "The ratings assigned by CRISIL to its bank facilities are set out below."
    for text in (several, other, "A downgrade may raise the cost of our bank facilities."):
        assert {c.value[0]["instrument"] for c in rating(own, text)} == {None}, text


def test_the_cover_date_is_the_headlines_wherever_the_reading_order_puts_it():
    late = ("EXAMPLE LIMITED", "certified by their certificate dated " + "x" * 400,
            "auditors, by way of their certificate dated November 2, 2026.", "RED HERRING PROSPECTUS",
            "Dated: November 12, 2026", "(Please read Section 32 of the Companies Act, 2013)")
    (c,) = rating(SENTENCE, cover=late)
    assert c.value[0]["as_on"] == "2026-11-12"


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


def test_the_fresh_issue_by_the_company_is_no_selling_shareholder():
    """Gujarat Victory's cover: a fresh issue "by our Company" and one promoter's offer for sale in one sentence."""
    from app.pipeline.s4_extract.text_fields import promoter_offered

    cover = ("COMPRISING A FRESH ISSUE OF UP TO 6,500 EQUITY SHARES OF FACE VALUE OF ₹10/- EACH AGGREGATING UP TO ₹ [●]",
             "MILLION BY OUR COMPANY (THE “FRESH ISSUE”) AND AN OFFER FOR SALE OF UP TO 12,000 EQUITY SHARES OF FACE",
             "VALUE OF ₹ 10/- EACH AGGREGATING UP TO ₹ [●] MILLION BY A PROMOTER (“PROMOTER SELLING SHAREHOLDER”)")
    (c,) = promoter_offered([page(*cover, index=2)], ofs_shares=D("12000")).candidates
    assert (c.value, c.page_index) == (D("12000"), 2) and "A PROMOTER 12,000" in c.raw_text


def test_promoter_offered_from_the_covers_table_of_selling_shareholders():
    from app.pipeline.s4_extract.text_fields import promoter_offered

    table = ("NAME OF SELLING SHAREHOLDER TYPE NUMBER OF EQUITY SHARES OFFERED WEIGHTED AVERAGE COST",
             "Asha Rao Promoter Selling Shareholder Up to 700 Equity Shares of face value of ₹1 each aggregating up to",
             "₹[●] million 0.18",
             "Rao Family Trust Promoter Group Selling Shareholder Up to 100 Equity Shares of face value of ₹1 each",
             "Fund One Ltd. Investor Selling Shareholder Up to 200 Equity Shares of face value of ₹1 each 14.71")
    (c,) = promoter_offered([page(*table)], ofs_shares=D("1000")).candidates
    assert (c.field_name, c.value, c.rule) == ("issue.promoter_ofs_shares", D("800"), "cover.selling_shareholders")
    assert "all 3 rows add up to the offer for sale of 1,000 shares" in c.raw_text and "Investor" not in c.raw_text

    # a cover that lists only the ten largest sellers never adds up, so nothing is stored
    short = promoter_offered([page(*table)], ofs_shares=D("1500"))
    assert not short.candidates and "add up to 1,000 shares but the offer for sale is 1,500" in short.issues[0].reason

    of1 = "Up to [●] Equity Shares of face value of ₹1 each aggregating up to"
    amounts = (f"Asha Rao Promoter Selling Shareholder {of1} ₹18,300 million",
               f"Fund One Investor Selling Shareholder {of1} ₹10,000 million")
    (a,) = promoter_offered([page(*amounts)], ofs_shares=None, ofs_amount=D("28300000000")).candidates
    assert (a.field_name, a.value, a.base_unit) == ("issue.promoter_ofs_amount", D("18300000000"), "INR")

    plain = ("A Holdings Private Limited Promoter Selling Shareholder 13,63,000 26.67",      # a count on its own
             "B Khanna Other Selling Shareholder 60,000 83.33")
    (p,) = promoter_offered([page(*plain)], ofs_shares=D("1423000")).candidates
    assert p.value == D("1363000")


def _offer(kind, fresh, ofs, total, *more):
    return page("RED HERRING PROSPECTUS Dated October 10, 2026", "DETAILS OF THE OFFER TO PUBLIC",
                "TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY AND SHARE RESERVATION",
                kind, fresh, ofs, total, *more)


def test_the_offers_parts_are_read_as_shares_or_as_amounts_whichever_is_printed():
    def read(*cells):
        res = extract_document("rhp", [_offer(*cells)])
        return {k: v.value for k, v in by_field(res).items() if k.startswith("issue.") and k != "issue.face_value"}, res

    of1 = "Equity Shares of face value of ₹1 each aggregating up to"
    got, _ = read("Fresh Issue and Offer for Sale", f"Up to 1,000 {of1} ₹[●] million", f"Up to 500 {of1} ₹[●] million",
                  f"Up to 1,500 {of1} ₹[●] million")
    assert got == {"issue.type": "both", "issue.fresh_issue_shares": D("1000"), "issue.ofs_shares": D("500")}
    got, _ = read("Fresh Issue and Offer for Sale", f"Up to [●] {of1} ₹3,000.00 million", f"Up to 500 {of1} ₹[●] million",
                  f"Up to [●] {of1} ₹[●] million")
    assert got == {"issue.type": "both", "issue.fresh_issue_amount": D("3000000000"), "issue.ofs_shares": D("500")}
    got, _ = read("Offer for Sale", "Not Applicable", f"Up to [●] {of1} ₹2,020 million", f"Up to [●] {of1} ₹2,020 million")
    assert got == {"issue.type": "ofs", "issue.ofs_amount": D("2020000000")}

    # parts that do not add up to the printed total are an issue, never two values that cannot both be right
    got, res = read("Fresh Issue and Offer for Sale", f"Up to 1,000 {of1} ₹[●] million", f"Up to 500 {of1} ₹[●] million",
                    f"Up to 1,600 {of1} ₹[●] million")
    assert got == {"issue.type": "both"}
    assert {i.field_name for i in res.issues} == {"issue.fresh_issue_shares", "issue.ofs_shares"}
    assert "do not add up to the total offer of 1,600" in res.issues[0].reason


def test_reservations_as_printed_and_what_the_net_offer_leaves_out():
    offer = ("Fresh Issue", "Up to 1,000 Equity Shares of face value of ₹1 each", "Not Applicable",
             "Up to 1,000 Equity Shares of face value of ₹1 each")

    def read(*lines):
        res = extract_document("rhp", [_offer(*offer), page(*lines, index=1)])
        return {k: v.value for k, v in by_field(res).items() if "reserv" in k}

    employees = ("THE OFFER INCLUDES A RESERVATION OF UP TO 100 EQUITY SHARES OF FACE VALUE OF ₹1 EACH FOR SUBSCRIPTION BY",
                 "ELIGIBLE EMPLOYEES (THE “EMPLOYEE RESERVATION PORTION”).")
    less = "THE OFFER LESS THE EMPLOYEE RESERVATION PORTION IS HEREINAFTER REFERRED TO AS THE “NET OFFER”."
    assert read(*employees, less) == {"issue.employee_reservation_shares": D("100"), "issue.reservations": "employees"}

    both = ("THE ISSUE INCLUDES A RESERVATION OF UP TO [●] EQUITY SHARES OF FACE VALUE OF ₹1 EACH AGGREGATING UP TO ₹250",
            "MILLION FOR SUBSCRIPTION BY ELIGIBLE EMPLOYEES (THE “EMPLOYEE RESERVATION PORTION”) AND A RESERVATION OF UP TO",
            "[●] EQUITY SHARES OF FACE VALUE OF ₹1 EACH AGGREGATING UP TO ₹900 MILLION FOR SUBSCRIPTION BY ELIGIBLE A LIMITED",
            "SHAREHOLDERS (THE “SHAREHOLDERS RESERVATION PORTION”). THE ISSUE LESS THE EMPLOYEE RESERVATION PORTION AND THE",
            "SHAREHOLDERS RESERVATION PORTION IS HEREINAFTER REFERRED TO AS THE “NET ISSUE”.")
    assert read(*both) == {"issue.employee_reservation_amount": D("250000000"),
                           "issue.shareholder_reservation_amount": D("900000000"),
                           "issue.reservations": "employees_and_shareholders"}

    amount = {"issue.employee_reservation_amount": D("20000000")}
    assert read("THE OFFER INCLUDES A RESERVATION UP TO [●] EQUITY SHARES OF FACE VALUE OF ₹ 5 EACH, AGGREGATING UP TO ₹ 2.00",
                "CRORES (CONSTITUTING UP TO [●]% OF THE POST-OFFER PAID-UP EQUITY SHARE CAPITAL), FOR SUBSCRIPTION BY",
                "ELIGIBLE EMPLOYEES (“EMPLOYEE RESERVATION PORTION”).") == amount                     # no "of" (Powerica)
    assert read("THE OFFER INCLUDES A RESERVATION OF UP TO [●] EQUITY SHARES OF FACE VALUE OF ₹ 10 EACH (CONSTITUTING UP TO",
                "[●]% OF THE POST-OFFER PAID-UP CAPITAL OF OUR COMPANY) AGGREGATING UP TO ₹ 20.00 MILLION FOR SUBSCRIPTION BY",
                "ELIGIBLE EMPLOYEES (AS DEFINED HEREINAFTER) (THE “EMPLOYEE RESERVATION PORTION”).") == amount    # SEDEMAC
    assert read("THE ISSUE INCLUDES A RESERVATION OF UP TO [●] EQUITY SHARES OF FACE VALUE ₹[●] EACH, AGGREGATING UP TO",
                "₹20.00 MILLION, FOR SUBSCRIPTION BY ELIGIBLE EMPLOYEES (“EMPLOYEE RESERVATION PORTION”).") == amount  # PNGS Reva

    split = ("NOT MORE THAN 50% OF THE {0} SHALL BE AVAILABLE FOR ALLOCATION TO QUALIFIED INSTITUTIONAL BUYERS, NOT LESS",
             "THAN 15% OF THE {0} SHALL BE AVAILABLE FOR ALLOCATION TO NON-INSTITUTIONAL BIDDERS AND NOT LESS THAN 35% OF THE",
             "{0} SHALL BE AVAILABLE FOR ALLOCATION TO RETAIL INDIVIDUAL BIDDERS")
    assert read(*(s.format("OFFER") for s in split)) == {"issue.reservations": "none"}     # nothing is set aside first
    assert read(*(s.format("NET OFFER") for s in split)) == {}                             # something is, not said what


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


def test_a_date_that_stands_above_its_label_belongs_to_the_row_above():
    """OCR of Tonbo's Hindi ad gives the date of the basis of allotment after the label of the refunds row."""
    def scanned(refunds_at: float) -> dict:
        res = extract_document("price_band_ad_hi", [TextPage(5, None, [
            *words("Finalisation of Basis of Allotment with the Designated Stock Exchange", y0=100),
            *words("Initiation of refunds (if any, for Anchor Investors)/unblocking of funds", y0=refunds_at),
            *words("On or about Wednesday, October 21, 2026", y0=112)])])
        return by_field(res), [i.reason for i in res.issues]

    got, said = scanned(131)
    assert "issue.refund_date" not in got and "stands above the words that name it" in said[0]
    got, said = scanned(110)                                         # beside its label, a little lower or higher: its own
    assert got["issue.refund_date"].value == date(2026, 10, 21) and not said
    got, said = scanned(116)
    assert got["issue.refund_date"].value == date(2026, 10, 21) and not said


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


CIN = "U15400MH2009PLC193047"


@pytest.mark.parametrize("line, name", [
    (f"EXAMPLE FOODS LIMITED 1 CORPORATE IDENTITY NUMBER: {CIN}", "Example Foods Limited"),       # a stray page number
    (f"EXAMPLE FOODS LIMITED (FORMERLY KNOWN AS EXAMPLE FOODS (INDIA) PRIVATE LIMITED) CIN: {CIN}", "Example Foods Limited"),
    (f"100% Book Built Offer Example Foods Limited Corporate Identification Number (CIN): {CIN}", "Example Foods Limited"),
    (f"EXAMPLE FOODS & CO. LTD. CORPORATE IDENTITY NUMBER {CIN}", "Example Foods & Co. Ltd.")])
def test_the_name_before_the_cin_in_the_forms_covers_print(line, name):
    got = by_field(extract_document("rhp", [page("RED HERRING PROSPECTUS Dated October 10, 2026", line)]))
    assert (got["issuer.legal_name"].value, got["issuer.cin"].value) == (name, CIN)


def test_the_definitions_settle_the_name_and_give_the_office_the_cover_does_not():
    said = ("“our Company”, “the Company” or “the Issuer” Example Foods Limited, a company incorporated under the Companies",
            "Act, 1956 and having its Registered Office at Mumbai.",
            "Registered Office The registered office of our Company, situated at 12, Example House, Mill Road, Mumbai 400 013,",
            "Maharashtra, India. Registrar of Companies")
    definitions = page(*said, index=3, section=None)
    # other capitals run into the name on the cover: the definitions tell where it starts
    run_on = page(f"SCAN THIS QR CODE EXAMPLE FOODS LIMITED CORPORATE IDENTITY NUMBER: {CIN}")
    got = by_field(extract_document("rhp", [run_on, definitions]))
    assert got["issuer.legal_name"].value == "Example Foods Limited" and got["issuer.legal_name"].page_index == 0
    assert got["issuer.registered_office"].value == "12, Example House, Mill Road, Mumbai 400013, Maharashtra, India"
    # a cover that prints no name before its CIN: the name is the definitions' own
    got = by_field(extract_document("rhp", [page(f"CORPORATE IDENTITY NUMBER: {CIN}"), definitions]))
    assert (got["issuer.legal_name"].value, got["issuer.legal_name"].page_index) == ("Example Foods Limited", 3)
    assert got["issuer.cin"].value == CIN
    # the last short form of the first column runs into the name of the second; a name's own first word stays
    for before, name in (("EFL Example Foods Limited", "Example Foods Limited"), ("BLS Foods Limited", "BLS Foods Limited"),
                         ("Example Example Foods Limited", "Example Foods Limited")):
        runs_in = page(f"“our Company” / the Issuer / {before}, a public limited company incorporated under the Companies Act",
                       index=3, section=None)
        got = by_field(extract_document("rhp", [page(f"CORPORATE IDENTITY NUMBER: {CIN}"), runs_in]))
        assert got["issuer.legal_name"].value == name
    # two different names: both are kept, so the resolver asks the reviewer instead of one being chosen here
    other = extract_document("rhp", [page(f"OTHER FOODS LIMITED CORPORATE IDENTITY NUMBER: {CIN}"), definitions])
    assert {c.value for c in other.candidates if c.field_name == "issuer.legal_name"} == {"Other Foods Limited",
                                                                                         "Example Foods Limited"}


@pytest.mark.parametrize("printed, names", [
    ("MR. ASHA RAO, SMT. NEHA RAO AND RAO HOLDINGS PRIVATE LIMITED", ["Asha Rao", "Neha Rao", "Rao Holdings Private Limited"]),
    ("Asha Rao, Vandana Rubber and Chemicals Private Limited and Neha Rao",
     ["Asha Rao", "Vandana Rubber and Chemicals Private Limited", "Neha Rao"]),
    ("Asha Rao and Vandana Rubber and Chemicals Private Limited", ["Asha Rao", "Vandana Rubber and Chemicals Private Limited"]),
    ("RUBBER AND CHEMICALS PRIVATE LIMITED", ["Rubber and Chemicals Private Limited"]),
    ("Asha Rao and Rao Family Trust", ["Asha Rao", "Rao Family Trust"]), ("Asha Rao and Neha Rao*", ["Asha Rao", "Neha Rao"]),
    ("RAO HOSPITALITY HOLDINGS (“RA Co”) AND THE PRESIDENT OF INDIA, ACTING THROUGH THE MINISTRY OF COAL, GOVERNMENT OF INDIA",
     ["Rao Hospitality Holdings", "The President of India, acting through the Ministry of Coal, Government of India"])])
def test_a_list_of_names_is_split_only_at_the_lists_own_and(printed, names):
    assert name_list(printed) == names


@pytest.mark.parametrize("label", [
    "ANCHOR INVESTOR BIDDING DATE", "ANCHOR INVESTOR BID/ OFFER PERIOD OPENS AND CLOSES ON*", "ANCHOR PORTION OPENS/CLOSES ON",
    "ANCHOR INVESTOR BID/ISSUE PERIOD:", "ANCHOR INVESTOR BID/OFFER DATE(1)"])
def test_the_anchor_date_under_each_label_and_the_bid_dates_without_one(label):
    bids = "BID/ISSUE OPENS ON Tuesday, December 22, 2026 BID/ISSUE CLOSES ON**# Thursday, December 24, 2026^"
    got = by_field(extract_document("rhp", [page(f"{label} Monday, December 21, 2026 {bids}", index=2)]))
    assert got["issue.anchor_date"].value == date(2026, 12, 21)
    assert (got["issue.bid_open"].value, got["issue.bid_close"].value) == (date(2026, 12, 22), date(2026, 12, 24))
    got = by_field(extract_document("rhp", [page(bids, index=2)]))
    assert "issue.anchor_date" not in got and got["issue.bid_open"].value == date(2026, 12, 22)


def test_the_definitions_give_a_second_reading_of_dates_lead_managers_and_registrar():
    got = by_field(extract_document("rhp", [page(
        "Bid/Offer Opening Date Except in relation to Anchor Investors, the date on which the Designated Intermediaries "
        "shall start",
        "accepting Bids, being Tuesday, December 22, 2026, which shall be published in all editions of a newspaper.",
        "Bid/Offer Closing Date The date after which the Designated Intermediaries will not accept any Bids, being Thursday,",
        "December 24, 2026, which shall be published. “Book Running Lead Managers” or “BRLMs” The book running lead managers to",
        "the Offer, namely, Alpha Capital Limited (formerly known as Alpha (India) Securities Limited), Beta Advisors Private",
        "Limited and Gamma Markets Limited “Broker Centres” Centres notified by the Stock Exchanges.",
        "“Registrar to the Offer” or “Registrar” Delta Technologies Limited", index=8, section=None)]))
    assert (got["issue.bid_open"].value, got["issue.bid_close"].value) == (date(2026, 12, 22), date(2026, 12, 24))
    assert got["issue.brlms"].value == ["Alpha Capital Limited", "Beta Advisors Private Limited", "Gamma Markets Limited"]
    assert got["issue.registrar"].value == "Delta Technologies Limited"


def test_a_lead_managers_name_printed_in_pieces_is_an_issue_not_a_company():
    res = extract_document("rhp", [page(
        "NAME AND LOGO OF THE BOOK RUNNING LEAD MANAGERS CONTACT PERSON TELEPHONE AND E-MAIL Alpha Capital Limited A Person",
        "Beta Securities A Second Person India Private Limited REGISTRAR TO THE OFFER NAME CONTACT PERSON TELEPHONE",
        "Delta Technologies Limited", index=1)])
    assert "issue.brlms" not in by_field(res)
    assert any(i.field_name == "issue.brlms" and "printed in pieces" in i.reason for i in res.issues)


def test_a_timetable_that_runs_over_a_page_and_dates_that_cannot_be_right():
    bids = page("BID/OFFER OPENS ON Tuesday, December 22, 2026 BID/OFFER CLOSES ON Thursday, December 24, 2026")
    refund = ("Initiation of Allotment / Refunds for Anchor Investors/ unblocking of funds from ASBA Account "
              "On or about Tuesday, {}")
    listing = "Commencement of trading of the Equity Shares on the Stock Exchanges On or about Wednesday, {}"
    got = by_field(extract_document("rhp", [bids,
                                            page(refund.format("December 29, 2026"), index=300, section="Terms of the offer"),
                                            page(listing.format("December 30, 2026"), index=301, section="Terms of the offer")]))
    assert (got["issue.refund_date"].value, got["issue.refund_date"].page_index) == (date(2026, 12, 29), 300)
    assert (got["issue.listing_date"].value, got["issue.listing_date"].page_index) == (date(2026, 12, 30), 301)
    # last year's dates left in the timetable: neither a value nor silently dropped
    res = extract_document("rhp", [bids, page(refund.format("December 29, 2025"), index=300, section="Terms of the offer"),
                                   page(listing.format("December 30, 2026"), index=301, section="Terms of the offer")])
    assert "issue.refund_date" not in by_field(res) and "issue.listing_date" in by_field(res)
    assert ["does not fit the day the offer closes (24 Dec 2026)" in i.reason for i in res.issues] == [True]


@pytest.mark.parametrize("cell", [
    "Up to 1,000 Equity Shares of ₹10 each aggregating up to ₹[●] million",
    "Up to 1,000 Equity Shares of face value of ₹10/- each aggregating to ₹[●] million",
    "Fresh Issue of up to 1,000* Equity Shares bearing face value of ₹10 each for cash at a price of ₹[●] per Equity Share "
    "(including a share premium of ₹[●] per Equity Share), aggregating up to ₹[●] million",
    "Up to 1,000 Equity Shares of face value ₹10 each aggrega ting up to ₹ [●] m illion",
    "Up to 1,000 Equity Shares of face value of ₹ 10/-each aggregating up to ₹ [●] millions"])
def test_an_offer_cell_in_each_printed_form(cell):
    res = extract_document("rhp", [_offer("Fresh Issue", cell, "Not Applicable", cell)])
    got = {k: c.value for k, c in by_field(res).items() if k in ("issue.type", "issue.fresh_issue_shares", "issue.face_value")}
    assert got == {"issue.type": "fresh", "issue.fresh_issue_shares": D("1000"), "issue.face_value": D("10")}
    assert not res.issues


@pytest.mark.parametrize("text, shares", [
    ("ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL BEFORE THE OFFER 57,300,250 Equity Shares of face value of ₹2 each",
     "57300250"),
    ("B. ISSUED, SUBSCRIBED AND PAID UP CAPITAL PRIOR TO THE ISSUE (AS ON THE DATE OF THIS RHP)(1) 1,37,28,570 fully paid-up "
     "Equity Shares of ₹10 each", "13728570"),
    ("ISSUED, SUBSCRIBED AND FULLY PAID-UP EQUITY SHARE CAPITAL (BEFORE THE OFFER)(2) (i) 1,37,28,570^ Equity Shares",
     "13728570"),
    ("B Issued, Subscribed and Paid-Up Share Capital before the Offer 247,454,368 shares 1,247.27 - Comprising of 245,454,368 "
     "Equity Shares of face value of ₹ 5 each 1,227.27 - 2,000,000 Preference Shares", "245454368"),
    ("B. ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL AS ON THE DATE OF THIS RED HERRING PROSPECTUS 70,858,059 Equity Shares of "
     "face value ₹ 10 each 708,580,590 -", "70858059")])
def test_pre_issue_shares_in_each_printed_form(text, shares):
    got = by_field(extract_document("rhp", [page(text, index=90, section="Capital structure")]))
    assert got["shareholding.pre_issue_shares"].value == D(shares)
    rupees = "ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL BEFORE THE OFFER Preference 57,300,250 preference shares"
    assert "shareholding.pre_issue_shares" not in by_field(extract_document("rhp", [page(rupees, section="Capital structure")]))


@pytest.mark.parametrize("row, held, pct", [
    ("(A) Promoters & Promoter Group 12 1,298,109,44 5 - - 1,298,109,44 5 74.67", "1298109445", "0.7467"),
    ("(A) Promoter & Promoter Group% 20 101,021,0 30 - - 101,021,03 0 95.61%", "101021030", "0.9561"),        # Lohia
    ("(A) Promoter s and Promoter Group(1) 7 6,618,363,000 Nil Nil 6,618,363,000 100.00", "6618363000", "1"),
    ("(A) Promoter and promoter group 10 47,259,68 8 - - 47,259,68 8 96.87 47,259,68 8", "47259688", "0.9687"),    # Indogulf
    ("(A) Promoter and Promoters’ Group 9* 41,00,000 0 0 41,00,000 82.00% 41,00,000", "4100000", "0.82"),
    ("(A) Promoter and Promoter Group 3 19,28 0, 000 - - 19,280, 000 28.26", "19280000", "0.2826"),
    ("(A) Promoter and Promoter Group 9 243, 578, 096 - - 243,57 8,096 100", "243578096", "1")])
def test_the_promoter_row_in_each_printed_form(row, held, pct):
    got = by_field(extract_document("rhp", [page(row, index=100, section="Capital structure")]))
    assert got["shareholding.promoter_pre_shares"].value == D(held)
    assert got["shareholding.promoter_pre_pct"].value == D(pct)


def marked(*lines, index=50):
    res = extract_document("rhp", [page("EXAMPLE FOODS LIMITED CORPORATE IDENTITY NUMBER: " + CIN),
                                   page(*lines, index=index, section="Risk factors")])
    found = [c for c in res.candidates if c.field_name == "issuer.credit_rating"]
    return [[(r["grade"], r["outlook"], r["term"], r["rating_date"] or r["as_on"]) for r in c.value] for c in found], res


def test_of_several_dated_ratings_the_latest_is_the_one_in_force():
    lead = "The table below sets out the credit ratings of our Company for bank facilities:"
    after, _ = marked(lead, "CARE BBB+; Stable CARE A2 December 2, 2026 CARE BBB; Stable CARE A3+ March 4, 2025")
    before, _ = marked(lead, "December 2, 2026 CARE BBB+; Stable CARE A2 March 4, 2025 CARE BBB; Stable CARE A3+")
    assert after == before == [[("BBB+", "Stable", "long", "2026-12-02"), ("A2", None, "short", "2026-12-02")]]
    # one column per date, and what a rating was raised from, is not in force
    columns, _ = marked("The credit ratings of our Company as at June 30, 2026 as at March 31, 2026 were as follows:",
                        "Long term CRISIL A-/Stable CRISIL BBB+/Stable")
    assert columns == [[("A-", "Stable", "long", "2026-06-30")]]
    raised, res = marked(lead, "December 2, 2026 CARE BBB+; Stable (upgraded from CARE BBB; Stable)")
    assert raised == [[("BBB+", "Stable", "long", "2026-12-02")]]
    # only a month is printed: the rating is read, its date is left to the reviewer
    month, _ = marked(lead, "October 2026 CARE BBB+; Stable March 2025 CARE BBB; Stable")
    assert month == [[("BBB+", "Stable", "long", None)]]


def test_ratings_that_cannot_be_told_apart_or_are_anothers_go_to_the_reviewer():
    lead = "The table below sets out the credit ratings of our Company for bank facilities:"
    got, res = marked(lead, "CARE BBB+; Stable CARE BBB; Stable")
    assert not got and "none carries a date" in res.issues[0].reason
    got, res = marked("The table below sets out the credit ratings of our Subsidiary for bank facilities:",
                      "December 2, 2026 CARE BBB+; Stable")
    assert not got and "rates another company too (a subsidiary)" in res.issues[0].reason
    got, res = marked("The table below sets out our credit ratings and those of Other Foods Private Limited:",
                      "December 2, 2026 CARE BBB+; Stable")
    assert not got and "Other Foods Private Limited" in res.issues[0].reason
    got, res = marked(lead, "December 2, 2026 CARE BBB+; Stable CARE A-; Stable")
    assert not got and "several ratings of one agency" in res.issues[0].reason
    got, res = marked("Our products meet these specifications:", "Grade CARE A1 December 2, 2026")
    assert not got and not res.issues                                      # nothing here is a credit rating


@pytest.mark.parametrize("text, value", [
    ("Our Company proposes to utilise the Net Proceeds towards funding the following objects: 1. Repayment of certain "
     "borrowings; and 2. General corporate purposes. (collectively, the “Objects”)",
     "1. Repayment of certain borrowings; and 2. General corporate purposes"),
    ("The Net Proceeds are proposed to be used in accordance with the details set forth below: "
     "Sr. No. Particulars Amount (₹ million) "
     "1. Capital expenditure 900.00 2. General corporate purposes(1) [●]",
     "1. Capital expenditure 900.00 2. General corporate purposes"),
    ("We intend to use the proceeds for the following purposes: • Working capital • General corporate purposes",
     "• Working capital • General corporate purposes"),
    ("Our Company proposes to utilise the Net Proceeds towards funding the following objects: a. Repayment of certain "
     "borrowings; and b. General corporate purposes. (collectively, the “Objects”)",
     "a. Repayment of certain borrowings; and b. General corporate purposes")])
def test_the_objects_a_fresh_issue_lists(text, value):
    got = by_field(extract_document("rhp", [page(text, index=140, section="Objects of the offer")]))
    assert (got["issue.objects"].value, got["issue.objects"].rule) == (value, "objects.list")
    other = extract_document("rhp", [page(text, index=140, section="Risk factors")])
    assert "issue.objects" not in by_field(other)


@pytest.mark.parametrize("section, text, value", [
    ("Risk factors", "We operate in the highly competitive and regulated specialty chemicals industry and may lose customers.",
     "specialty chemicals"),
    ("Our business", "Overview We are a crop solutions company that offers seeds.", "a crop solutions company"),
    ("Our business", "Overview Our Company is primarily engaged in the business of rice milling and export. We",
     "engaged in the business of rice milling and export"),
    ("Our business", "Overview We operate StayWell, India’s largest budget hotel platform (Source: a report), with",
     "India’s largest budget hotel platform"),
    ("Our business", "Overview Example Foods Limited (“EFL”) is a leading manufacturer of transformers12 in India, with over",
     "a leading manufacturer of transformers in India"),
    ("Our business", "Overview We are a deep-tech1 appliances company (Source: a report on the consumer",
     "a deep-tech appliances company"),
    ("Our business", "Overview We are an engineering company engaged in the design, manufacture and supply of hydraulic "
     "fittings catering to diverse applications, with over",
     "an engineering company engaged in the design, manufacture and supply of hydraulic fittings"),
    ("Our business", "Overview We are an AI-enabled cloud, managed services, Data Centre and software solutions provider in "
     "India.", "an AI-enabled cloud, managed services, Data Centre and software solutions provider in India"),
    ("Our business", "Overview We are actively engaged in providing a comprehensive suite of services, including air freight "
     "forwarding, trucking and warehousing to support the needs of our clientele.",
     "engaged in providing a comprehensive suite of services, including air freight forwarding, trucking and warehousing"),
    ("Our business", "Overview Our Company is a For-Profit Social Enterprise providing intervention plans for children. We",
     "a For-Profit Social Enterprise providing intervention plans for children"),
    ("Risk factors", "We operate in the nascent and evolving lab-grown diamond industry and may lose customers.",
     "lab-grown diamond")])
def test_the_issuers_own_words_for_its_industry(section, text, value):
    cover = page("EXAMPLE FOODS LIMITED CORPORATE IDENTITY NUMBER: " + CIN)
    got = by_field(extract_document("rhp", [cover, page(text, index=30, section=section)]))
    assert got["issuer.industry"].value == value


def test_words_that_fit_any_industry_are_not_one():
    for text in ("If a provider determines that we are a competitor, our access to its platform may be limited.",
                 "We are a limited liability company incorporated under the laws of India.",
                 "We operate in a highly competitive industry and may lose customers.", "We are a public limited undertaking.",
                 "We operate in a highly competitive and commoditized industry.",
                 "We operate in a high-value, precious commodity sector.",
                 # sentences about something else: the market, the page, another company, a group
                 "There is a notable scarcity of retail stores outside India that offer a selection.",
                 "Below is a comprehensive overview of the business activities conducted by our subsidiaries.",
                 "Other Foods Limited is a leading manufacturer of rice in India.",
                 "Our Company is the parent and controlling company of Other Foods Limited."):
        assert "issuer.industry" not in by_field(extract_document("rhp", [page(text, section="Risk factors")])), text


def test_a_sentence_about_our_company_is_not_a_description_of_it():
    """Ellenbarrie: whether it is a passive foreign investment company "is a factual determination ..."."""
    text = ("Whether our Company is a PFIC is a factual determination that is made annually after the end of each taxable year, "
            "and there can be no assurance that our Company will not be considered a PFIC in the current year.")
    assert "issuer.industry" not in by_field(extract_document("rhp", [page(text, section="Risk factors")]))
    text = "It affects the businesses in which our Company is engaged in the geographies in which our Company operates."
    assert "issuer.industry" not in by_field(extract_document("rhp", [page(text, section="Risk factors")]))
    for text in ("Overview We are one of the few companies in India to refurbish laptops at this scale.",             # GNG
                 "Overview We are one of the preferred partners to resellers, distributors and other customers alike.",
                 "Overview We are one of the companies engaged in this line for long."):                              # Tolins
        assert "issuer.industry" not in by_field(extract_document("rhp", [page(text, index=200, section="Our business")]))
    text = "Overview We are one of the few flexible workspace operators in India backed by a developer."              # WeWork
    assert by_field(extract_document("rhp", [page(text, index=200, section="Our business")]))["issuer.industry"].value == \
        "one of the few flexible workspace operators in India backed by a developer"
    text = "Overview We are a Company with domestic and international operations. We sell in many countries."          # GNG
    assert "issuer.industry" not in by_field(extract_document("rhp", [page(text, index=200, section="Our business")]))


def test_nse_issue_information_gives_the_symbol():
    got = by_field(extract_document("official_filing", [page(
        "electronic records relating to such forms for a minimum period of three years.\" Symbol TONBO Issue Period",
        "15-Oct-2026 to 19-Oct-2026 Cut-off time", section=None)]))
    assert got["issuer.nse_symbol"].value == "TONBO"
    assert "issuer.nse_symbol" not in by_field(extract_document("rhp", [page("Symbol TONBO Issue Period", section=None)]))


def test_the_timetable_in_the_wordings_of_other_offers():
    """A comma after "On or about" (Deepa Jewellers); no anchor investors, so nothing but the unblocking (Annu Projects)."""
    bids = page("BID/OFFER OPENS ON Tuesday, December 22, 2026 BID/OFFER CLOSES ON Thursday, December 24, 2026")
    got = by_field(extract_document("rhp", [bids, page(
        "Initiation of refunds (if any, for Anchor Investors)/ unblocking of funds On or about, Tuesday, December 29, 2026",
        "Commencement of trading of the Equity Shares on the Stock Exchanges On or about, Wednesday, December 30, 2026",
        index=300, section="Terms of the offer")]))
    assert (got["issue.refund_date"].value, got["issue.listing_date"].value) == (date(2026, 12, 29), date(2026, 12, 30))
    got = by_field(extract_document("rhp", [bids, page(
        "Finalisation of Basis of Allotment with the Designated Stock Exchange On or about Monday, December 28, 2026",
        "Unblocking of funds from ASBA Account* On or about Tuesday, December 29, 2026", index=300,
        section="Terms of the offer")]))
    assert got["issue.refund_date"].value == date(2026, 12, 29)


def test_names_with_footnote_marks_or_another_definition_after_them():
    got = by_field(extract_document("rhp", [page(
        "“Book Running Lead Managers” or “BRLMs” The book running lead managers to the Offer, namely, Alpha Capital Limited,",
        "Beta Advisors Private Limited^^ and Gamma Markets Limited “Broker Centres” Centres notified by the Stock Exchanges.",
        "“Promoters” Promoters of our Company namely Sanjay Kumar and Krishna Ranjan as per the definition provided in",
        "Regulation 2(1)(oo) of the SEBI ICDR Regulations.", index=8, section=None)]))
    assert got["issue.brlms"].value == ["Alpha Capital Limited", "Beta Advisors Private Limited", "Gamma Markets Limited"]
    assert got["issuer.promoters"].value == ["Sanjay Kumar", "Krishna Ranjan"]


def test_a_cover_that_prints_the_lead_managers_name_before_its_contact_row_and_a_social_enterprises_listing():
    got = by_field(extract_document("rhp", [page(
        "The Equity Shares are proposed to be listed on the stock exchanges being BSE Limited (“BSE”) and National Stock",
        "Exchange of India Limited (“NSE”) as a For Profit Social Enterprise. BOOK RUNNING LEAD MANAGER Alpha Capital Advisors",
        "Private Limited Contact Person Telephone and Email A Person E-mail: ipo@alpha.in Telephone: +91 87775 64648")]))
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]
    assert got["issue.brlms"].value == ["Alpha Capital Advisors Private Limited"]


def test_a_net_offer_nothing_is_taken_out_of():
    """Skyways splits "the Net Offer" without defining it; its definitions name every portion and no reservation."""
    split = ("Not more than 50% of the Net Offer shall be available for allocation to Qualified Institutional Buyers, not",
             "less than 15% of the Net Offer shall be available for allocation to Non - Institutional Bidders and not less than",
             "35% of the Net Offer shall be available for allocation to Retail Individual Bidders")
    portions = ("“QIB Portion” The portion of the Offer, being not more than 50% of the Net Offer, which shall be allotted to",)

    def reserved(*lines):
        got = by_field(extract_document("rhp", [page(*split), page(*lines, index=12, section=None)]))
        assert got["issue.nib_pct"].value == D("0.15")                      # "Non - Institutional" is the same word
        return got["issue.reservations"].value if "issue.reservations" in got else None

    assert reserved(*portions) == "none"
    assert reserved(*portions, "“Employee Reservation Portion” The portion of the Offer reserved for employees") is None
    assert reserved("“Bid Lot” 21 Equity Shares") is None                                 # the portions are not defined there


def test_a_name_with_a_small_word_in_it_and_a_manager_named_twice():
    """Rays of Belief: the definitions' name was cut at "of"; the lead manager's logo repeats its name in capitals."""
    got = by_field(extract_document("rhp", [
        page("100% Book Built Issue RAYS OF BELIEF LIMITED Corporate Identity Number: " + CIN,
             "BOOK RUNNING LEAD MANAGER LOGO OF BOOK RUNNING LEAD MANAGER NAME OF BOOK RUNNING LEAD MANAGER CONTACT PERSON EMAIL",
             "AND TELEPHONE ALPHA CAPITAL LIMITED Alpha Capital Limited A Person Email: ipo@alpha.in REGISTRAR TO THE ISSUE"),
        page("“our Company”, “the Company” or “the Issuer” Rays of Belief Limited, a company incorporated under the Companies",
             "Act, 2013", index=4, section=None)]))
    assert got["issuer.legal_name"].value == "Rays of Belief Limited"
    assert got["issue.brlms"].value == ["Alpha Capital Limited"]


def test_objects_bulleted_in_a_symbol_font_are_stored_with_a_bullet_every_font_has():
    text = ("Our Company proposes to utilise the Net Proceeds towards funding the following objects: \uf0d8 Repayment of certain "
            "borrowings \uf0d8 General corporate purposes. (collectively, the “Objects”)")
    got = by_field(extract_document("rhp", [page(text, index=140, section="Objects of the offer")]))
    assert got["issue.objects"].value == "• Repayment of certain borrowings • General corporate purposes"


def test_one_joined_letter_is_read_as_its_letters():
    assert reading_text(words("Oﬀer of ﬁve shares")).text == "Offer of five shares"


def test_promoters_listed_by_their_defined_short_names_are_the_covers():
    """Nephrocare's definitions say "BVP Trust, ... HPL"; the cover prints the names in full. ORIX
    Corporation Europe N.V. is "OCE"."""
    cover = (
        "OUR PROMOTERS: VIKRAM RAO, BESSEMER VENTURE PARTNERS TRUST, ORIX CORPORATION EUROPE N.V. AND HEALTHCARE PARENT LIMITED",
        "DETAILS OF THE OFFER TO PUBLIC",
    )

    def promoters(short):
        return [
            c.value
            for c in extract_document(
                "rhp",
                [
                    page(*cover),
                    page(
                        f"“Promoters” The promoters of our Company, being {short}. For details, see “Our Promoters”",
                        index=5,
                        section=None,
                    ),
                ],
            ).candidates
            if c.field_name == "issuer.promoters"
        ]
    first, second = promoters("Vikram Rao, BVP Trust, OCE and HPL")
    assert first == second and len(first) == 4
    first, second = promoters("Vikram Rao, BVP Trust, OCE and XYZ")                      # one of them is somebody else
    assert first != second


def test_a_date_after_a_weekday_and_a_listing_row_cut_short():
    got = by_field(extract_document("rhp", [page(
        "Finalisation of Basis of Allotment with the Designated Stock Exchange Monday, December 15, 2025",
        "Initiation of refunds (if any, for Anchor Investors) / unblocking of funds from ASBA Account Tuesday, December 16, 2025",
        "Commencement of trading Wednesday, December 17, 2025", index=70, section="Terms of the issue")]))
    assert got["issue.refund_date"].value == date(2025, 12, 16)
    assert got["issue.listing_date"].value == date(2025, 12, 17)


def test_definitions_are_not_looked_for_in_the_articles_at_the_end():
    """Bharat Coking's articles, on page 480, define "the Company" once more and "CIL"."""
    late = page(
        "“our Company”, “the Company” or “the Issuer” Example Coal India Limited, a company incorporated under the Companies Act",
        index=480,
        section=None,
    )
    assert "issuer.legal_name" not in by_field(extract_document("rhp", [late]))


# --- layouts of other issuers' covers, second batch ----------------------------------------------------------
def cover(*lines: str):
    return extract_document("rhp", [page(*lines)])


def test_the_face_value_from_the_covers_own_sentence():
    """BMW Ventures: the table of the offer does not print it."""
    r = cover("The face value of the Equity Shares is ₹10. The Floor Price and Cap Price, determined by our Company")
    assert [(c.value, c.unit_as_printed) for c in r.candidates if c.field_name == "issue.face_value"] == [(D("10"), "₹")]


def test_the_registered_office_without_india_from_the_covers_line():
    """Park Medi ends its address with the state, in all five places that print it."""
    r = cover("Registered Office: 12, Meera Enclave Near Keshopur, Bus Depot, Outer Ring Road, New Delhi 110 018, Delhi "
              "Corporate Office: Park Tower, Plot no. 521, Udyog Vihar Phase 3, Gurugram 122 022, Haryana Contact Person: A")
    assert [c.value for c in r.candidates if c.field_name == "issuer.registered_office"] \
        == ["12, Meera Enclave Near Keshopur, Bus Depot, Outer Ring Road, New Delhi 110018, Delhi"]


BESIDE = (
    "BOOK RUNNING LEAD MANAGERS REGISTRAR TO THE OFFER Alpha Wealth Management Limited Contact Person: A B Tel.: +91 22 4009 "
    "E-mail: a@alpha.com Beta Capital Markets Limited Contact Person: C D Tel.: +91 22 4006 E-mail: b@beta.com {last} Contact "
    "Person: E F Tel.: +91 810 811 E-mail: c@reg.com BID/OFFER PROGRAMME ANCHOR INVESTOR BIDDING DATE"
)


def test_lead_managers_printed_beside_the_registrar():
    r = cover(BESIDE.format(last="MUFG Intime India Private Limited"))
    assert [c.value for c in r.candidates if c.field_name == "issue.brlms"] \
        == [["Alpha Wealth Management Limited", "Beta Capital Markets Limited"]]


def test_a_list_that_does_not_end_with_a_registrar_is_not_split():
    r = cover(BESIDE.format(last="Gamma Advisors Private Limited"))
    assert not [c for c in r.candidates if c.field_name == "issue.brlms"]
    assert [i.field_name for i in r.issues if i.field_name == "issue.brlms"] == ["issue.brlms"]


@pytest.mark.parametrize("day", ["On or around Monday, September 29, 2025", "On or about Monday. September 29, 2025",
                                 "Monday, September 29, 2025"])
def test_listing_dates_other_issuers_print(day):
    r = extract_document(
        "rhp",
        [
            page(
                "Commencement of trading of the Equity Shares on the Stock Exchanges " + day, index=460, section="Offer structure"
            )
        ],
    )
    assert [c.value for c in r.candidates if c.field_name == "issue.listing_date"] == [date(2025, 9, 29)]


def test_an_offer_cell_without_the_rupee_sign_and_a_face_value_of_up_to():
    """Unimech: "aggregating up to 2,500.00 million"; Acme Solar: "of face value of up to ₹ 2 each"."""
    got = by_field(extract_document("rhp", [_offer(
        "Fresh Issue and Offer for Sale", "Up to [●] Equity Shares of face value of ₹ 5 each aggregating up to 2,500.00 million",
        "[●] Equity Shares of face value of up to ₹ 5 each aggregating up to ₹ 1,500.00 million",
        "Up to [●] Equity Shares of face value of ₹ 5 each aggregating up to ₹ 4,000.00 million")]))
    assert (
        got["issue.type"].value,
        got["issue.fresh_issue_amount"].value,
        got["issue.ofs_amount"].value,
        got["issue.face_value"].value,
    ) == ("both", D("2500000000"), D("1500000000"), D("5"))


def test_exchanges_named_in_the_approval_when_the_listing_names_only_the_stock_exchanges():
    got = by_field(
        extract_document(
            "rhp",
            [
                page(
                    "LISTING The Equity Shares to be offered are proposed to be listed on the Stock Exchanges.",
                    "Our Company received an in-principle approval from each of the BSE and the NSE for the listing of the",
                    "Equity Shares pursuant to letters dated October 24, 2024.",
                )
            ],
        )
    )
    assert got["issue.listing_exchanges"].value == ["BSE", "NSE"]


def test_a_page_number_run_into_a_month_costs_nothing():
    """Sanstar's page 59 opens with "February 2023 to March 2024", which reads "59 February 2023": no such day."""
    got = extract_document(
        "rhp",
        [
            page("SANSTAR EXAMPLE LIMITED Corporate Identity Number: " + CIN),
            page(
                "Our long term bank facilities were rated CRISIL A-/Stable 59 February 2023 to March 2024. Pursuant to the",
                "recent report",
                "dated June 18, 2024, we have received an upgrade to CRISIL A/Stable for our long term bank facilities.",
                index=58,
                section="Risk factors",
            ),
        ],
    )
    assert not any("stopped" in i.reason for i in got.issues)


def test_a_reader_that_breaks_costs_only_its_own_field(monkeypatch):
    def broken(*_):
        raise IndexError("tuple index out of range")

    monkeypatch.setattr(text_fields, "offer_objects", broken)
    got = extract_document("rhp", [_offer("Offer for Sale", "Not Applicable", "Up to 500 Equity Shares of face value of ₹1 each",
                                          "Up to 500 Equity Shares of face value of ₹1 each")])
    assert by_field(got)["issue.ofs_shares"].value == D("500")
    assert [(i.field_name, i.reason) for i in got.issues if "stopped" in i.reason] == [
        ("issue.objects", "the reader of this field stopped (IndexError): read it by hand")]


def test_the_anchor_date_from_the_note_when_the_timetable_misprints_it():
    """Standard Glass: "FRIDAY, JANAURY 3, 2025" in the timetable, spelt right in the note below it."""
    got = by_field(
        extract_document(
            "rhp",
            [
                page(
                    "BID/ OFFER PERIOD ANCHOR INVESTOR BID/OFFER PERIOD* FRIDAY, JANAURY 3, 2025",
                    "BID/OFFER OPENS ON* MONDAY, JANUARY 6, 2025",
                    "BID/OFFER CLOSES ON# WEDNESDAY, JANUARY 8, 2025 *Our Company may consider participation",
                    "by Anchor Investors. The Anchor Investor",
                    "Bid/Offer Period shall be one Working Day prior to the Bid/Offer Opening Date i.e. Friday, January 3, 2025.",
                )
            ],
        )
    )
    assert (got["issue.anchor_date"].value, got["issue.bid_open"].value) == (date(2025, 1, 3), date(2025, 1, 6))


@pytest.mark.parametrize("raw, names", [
    ("RAMNEEK SEHGAL, RAMNEEK SEHGAL AND SONS HUF AND RS FAMILY TRUST",
     ["Ramneek Sehgal", "Ramneek Sehgal and Sons HUF", "RS Family Trust"]),
    ("Asha Rao and Vikram Mehta", ["Asha Rao", "Vikram Mehta"])])
def test_a_family_undivided_with_its_sons_is_one_promoter(raw, names):
    assert [n.lower() for n in name_list(raw)] == [n.lower() for n in names]


def test_ratings_on_both_sides_of_the_last_date_are_left_to_the_reviewer():
    """Sanstar's table centres its dates between the rows: the last date stood right after the ratings of the row above."""
    got = extract_document("rhp", [page(
        "Our Company has received the following credit ratings: CARE BBB; Stable / CARE A3+ Care Ratings Limited March 2024",
        "Capital Limits CARE BB+; Stable / CARE A4+ Care Ratings Limited June 18, 2024 facilities CARE BBB; Stable CARE A3+",
        index=61, section="Risk factors")])
    assert "issuer.credit_rating" not in by_field(got)
    assert any("both sides of the last date" in i.reason for i in got.issues)


@pytest.mark.parametrize("said, industry", [
    ("Overview We are a value fashion retailer with a market share of 3.03% and 2.22%, respectively in West Bengal.",
     "a value fashion retailer"),
    ("Overview We are a company incorporated under the laws of India. We are the largest renewable energy enterprise in "
     "the business of solar power.", "the largest renewable energy enterprise in the business of solar power"),
    ("Overview We are India’s largest multi-channel retailing platform for babies’ products, in terms of value.",
     "India’s largest multi-channel retailing platform for babies’ products")])
def test_what_the_issuer_says_it_is(said, industry):
    got = by_field(extract_document("rhp", [page(said, index=200, section="Our business")]))
    assert got["issuer.industry"].value == industry


@pytest.mark.parametrize("said, industry", [
    ("Overview We are a differentiated and research-oriented pure play nutrition Company. We sell in India.",     # Hexagon
     "a differentiated and research-oriented pure play nutrition Company"),
    ("Overview We are a retail focused jewellery brand involved in the business of sale of gold ornaments.",      # PNGS Reva
     "a retail focused jewellery brand involved in the business of sale of gold ornaments"),
    ("Overview We are a supplier of control-intensive, critical-to-the-application electronic control units (“ECUs”) to OEMs.",
     "a supplier of control-intensive, critical-to-the-application electronic control units to OEMs"),            # SEDEMAC
    ("Overview We are India’s largest renewable energy provider with 2.80 GW of operational capacity.",           # Clean Max
     "India’s largest renewable energy provider"),
    ("Overview We are one of the key manufacturers of high precision engineered components supplying to customers.",   # Omnitech
     "one of the key manufacturers of high precision engineered components"),
    ("Overview We are one of the largest coal consultancy companies in India in terms 61 of market share.",  # a page number
     "one of the largest coal consultancy companies in India")])
def test_what_the_issuer_says_it_is_is_never_cut_short(said, industry):
    got = by_field(extract_document("rhp", [page(said, index=200, section="Our business")]))
    assert got["issuer.industry"].value == industry


@pytest.mark.parametrize("listed, names", [
    ("namely, Alpha Securities Limited, Beta India Private Limited and, Gamma Capital Limited Broker Centres",     # Shadowfax
     ["Alpha Securities Limited", "Beta India Private Limited", "Gamma Capital Limited"]),
    ("being Alpha Capital Private Limited (“ACPL” or “Alpha”) and Beta Partners Private Limited (“BPPL” or “Beta”, a "   # Hexagon
     "registered Merchant Banker.", ["Alpha Capital Private Limited", "Beta Partners Private Limited"]),
    ("being Alpha Capital Private Limited (“ACPL”) and Beta Partners LLP", None)])                   # not one we can read
def test_lead_managers_defined_with_a_short_name_or_a_stray_comma(listed, names):
    got = by_field(extract_document("rhp", [page(f"“Book Running Lead Managers” The book running lead managers to the Offer, "
                                                 f"{listed}", section=None)]))
    assert ("issue.brlms" in got) == bool(names) and (not names or got["issue.brlms"].value == names)


def test_promoter_directors_are_the_next_term_not_more_promoters():
    """Clean Max defines "Promoters", then "Promoter Directors", with nothing between the two."""
    got = by_field(extract_document("rhp", [page(
        "Promoters Promoters of our Company, being Asha Rao, Vikram Mehta, Example One Holdings (DIFC) Limited, and SAMPLE LLP",
        "Promoter Directors Promoters on the Board of our Company, being Vikram Mehta and Asha Rao Promoter Group Individuals",
        section=None)]))
    assert got["issuer.promoters"].value == ["Asha Rao", "Vikram Mehta", "Example One Holdings (DIFC) Limited", "Sample LLP"]


@pytest.mark.parametrize("printed, office", [
    ("Plot 7, Mine Road, Ranchi, Jharkhand, India – 834 008", "Plot 7, Mine Road, Ranchi, Jharkhand, India – 834008"),
    ("8 Sector 44, Gurugram, Haryana, India, 122003", "8 Sector 44, Gurugram, Haryana, India, 122003"),
    ("8 Sector 44, Gurugram 122003, Haryana, India", "8 Sector 44, Gurugram 122003, Haryana, India")])
def test_a_pin_code_printed_after_india_belongs_to_the_address(printed, office):
    cover = page("EXAMPLE LIMITED CORPORATE IDENTITY NUMBER: U26700KA2003PLC033043 REGISTERED OFFICE",
                 f"CORPORATE OFFICE CONTACT PERSON TELEPHONE AND E- MAIL WEBSITE {printed}",
                 "235, 18th Main, Bengaluru 560 095, Karnataka, India A Person",
                 "OUR PROMOTERS: ASHA RAO AND VIKRAM MEHTA DETAILS OF THE OFFER TO PUBLIC")
    assert by_field(extract_document("rhp", [cover]))["issuer.registered_office"].value == office


def test_an_offer_table_without_a_column_for_the_fresh_issue():
    """Carraro sells only existing shares and prints no column for new ones."""
    cells = "Up to [●] Equity Shares of face value of ₹10 each aggregating up to ₹12,500.00 million"
    r = cover("DETAILS OF THE OFFER", "TYPE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY AND SHARE RESERVATION",
              "Offer for Sale", cells, cells)
    got = {k: v.value for k, v in by_field(r).items() if k.startswith("issue.")}
    assert got == {"issue.type": "ofs", "issue.ofs_amount": D("12500000000"), "issue.face_value": D("10")}


def test_offer_cells_of_other_issuers():
    """Enviro Infra breaks a count over two lines; Western Carriers writes "of our Company" before the definition."""
    each = "Equity Shares of face value of ₹10 each"
    r = extract_document("rhp", [_offer("Fresh Issue and Offer for Sale", f"Up to 3,86,80,0 00 {each}", f"Up to 52,68,000 {each}",
                                        f"Up to 4,39,48,000 {each}")])
    got = {k: v.value for k, v in by_field(r).items()}
    assert (got["issue.fresh_issue_shares"], got["issue.ofs_shares"]) == (D("38680000"), D("5268000"))
    r = extract_document("rhp", [_offer(
        "Fresh Issue and Offer for Sale",
        "Up to [●] equity shares of face value of ₹5 each of our Company (“Equity Shares”) aggregating up to ₹4,000 million",
        "Up to 5,400,000 Equity Shares of face value of ₹5 each aggregating up to ₹[●] million",
        "Up to [●] Equity Shares of face value of ₹5 each aggregating up to ₹[●] million")])
    got = {k: v.value for k, v in by_field(r).items()}
    want = {"issue.type": "both", "issue.fresh_issue_amount": D("4000000000"), "issue.ofs_shares": D("5400000")}
    assert {k: got[k] for k in want} == want


def test_promoters_named_before_the_words_that_say_so():
    """Unicommerce: "... AND ROHIT KUMAR BANSAL ARE THE PROMOTERS OF OUR COMPANY"."""
    r = cover("Telephone: +91 9311 www.example.com ALPHA LIMITED (FORMERLY KNOWN AS BETA LIMITED), GAMMA I PTE. LTD., ASHA RAO",
              "AND VIKRAM KUMAR SHAH ARE THE PROMOTERS OF OUR COMPANY DETAILS OF THE OFFER OF EQUITY SHARES")
    [names] = [c.value for c in r.candidates if c.field_name == "issuer.promoters"]
    assert names[-2:] == ["Asha Rao", "Vikram Kumar Shah"] and len(names) == 4


def test_a_foreign_companys_form_in_a_list_in_capitals():
    r = cover("OUR PROMOTERS: ASHA RAO, ALPHA S.p.A. AND ALPHA INTERNATIONAL S.E. DETAILS OF THE OFFER",
              "Type Offer for Sale size")
    [names] = [c.value for c in r.candidates if c.field_name == "issuer.promoters"]
    assert len(names) == 3 and names[0] == "Asha Rao"


def test_an_and_inside_the_first_companys_name():
    """Waterways: only the list's last "and" separates names, also where a person comes last."""
    assert name_list("GLOBAL SHIPPING AND LEISURE LIMITED AND RAJESH HOTWANI") == ["Global Shipping and Leisure Limited",
                                                                                  "Rajesh Hotwani"]
    assert name_list("ALPHA LIMITED AND ASHA RAO") == ["Alpha Limited", "Asha Rao"]
    assert len(name_list("ASHA RAO AND VIKRAM SHAH AND RAJESH HOTWANI")) == 3


def test_the_business_a_lead_manager_took_over_is_not_a_second_manager():
    from app.pipeline.s4_extract.text_fields import _lead_managers
    assert _lead_managers("Centrum Broking Limited (as successor to the Merchant Banking Business of Centrum Capital Limited)"
                          ) == ["Centrum Broking Limited"]


def test_the_offer_paragraph_is_read_where_the_table_cannot_be():
    """Knack's offer table runs its columns into each other; the sentence on the next page says the same."""
    said = ("INITIAL PUBLIC OFFERING OF UP TO [●] EQUITY SHARES OF FACE VALUE OF ₹ 10 EACH COMPRISING OF A FRESH ISSUE OF",
            "UP TO [●] EQUITY SHARES, AGGREGATING UP TO ₹ 3,800.00 MILLION (THE “FRESH ISSUE”) AND AN OFFER FOR SALE OF",
            "UP TO",
            "3,500,000 EQUITY SHARES, AGGREGATING UP TO ₹ [●] MILLION BY THE SELLING SHAREHOLDERS")
    got = {k: v.value for k, v in by_field(cover(*said)).items() if k.startswith("issue.")}
    assert got == {"issue.type": "both", "issue.fresh_issue_amount": D("3800000000"), "issue.ofs_shares": D("3500000")}
    table = _offer("Fresh Issue and Offer for Sale", "Up to 100 Equity Shares of face value of ₹10 each",
                   "Up to 50 Equity Shares of face value of ₹10 each", "Up to 150 Equity Shares of face value of ₹10 each")
    r = extract_document("rhp", [table, page(*said, index=1)])       # the table comes first, and nothing is read twice
    assert [c.rule for c in r.candidates if c.field_name == "issue.type"] == ["cover.offer_row"]


EACH = "Equity Shares of face value of ₹ 10 each"


@pytest.mark.parametrize("cells, want", [
    (("Issue", f"Up to [●] {EACH} aggregating up to ₹ 2,200.00 million", "Not Applicable",          # Scoda
      f"Up to [●] {EACH} aggregating up to ₹ 2,200.00 million"), {"type": "fresh", "fresh_issue_amount": D("2200000000")}),
    (("Fresh Issue", f"16,298,000 {EACH} aggregating up to ₹ [●] million", "Not Applicabl e",                 # Shreeji
      f"16,298,000 {EACH} aggregating up to ₹ [●] million"), {"type": "fresh", "fresh_issue_shares": D("16298000")}),
    (("Fresh Issue and Offer of Sale", f"Fresh issue of up to [●] {EACH} aggregating up to ₹ 7,210 million",   # Vikran
      f"Offer for Sale of up to [●] {EACH} aggregating up to ₹ 510 million",
      f"Up to [●] {EACH} aggregating up to ₹ 7,720 million"),
     {"type": "both", "fresh_issue_amount": D("7210000000"), "ofs_amount": D("510000000")})])
def test_offer_kinds_as_three_issuers_of_2025_word_them(cells, want):
    got = {k[6:]: v.value for k, v in by_field(extract_document("rhp", [_offer(*cells)])).items() if k.startswith("issue.")}
    kinds = ("type", "fresh_issue_amount", "fresh_issue_shares", "ofs_amount", "ofs_shares")
    assert {k: got[k] for k in kinds if k in got} == want


def test_the_shares_outstanding_in_the_offers_own_lines_where_the_capital_structure_gives_none():
    said = ("Equity Shares outstanding prior to the Offer (as at the date of this Red Herring Prospectus)",
            "6,14,66,514 Equity Shares of face value of ₹. 10 each",
            "Equity Shares outstanding after the Offer 7,93,25,254 Equity Shares")
    got = by_field(extract_document("rhp", [page(*said, index=67, section="Offer document summary")]))
    assert (got["shareholding.pre_issue_shares"].value, got["shareholding.pre_issue_shares"].rule) == (
        D("61466514"), "offer.outstanding_shares")
    both = [page(*said, index=67, section="Offer document summary"),
            page("ISSUED, SUBSCRIBED AND PAID-UP CAPITAL BEFORE THE OFFER 6,14,66,514 Equity Shares", index=79,
                 section="Capital structure")]
    rules = [c.rule for c in extract_document("rhp", both).candidates if c.field_name == "shareholding.pre_issue_shares"]
    assert rules == ["capital.pre_issue_shares"]


@pytest.mark.parametrize("text, listed", [
    ("are proposed to be utilized towards the following objects. a. Funding Working Capital Requirements b. General Corporate "
     "Purposes. (collectively, the “Objects”)", "a. Funding Working Capital Requirements b. General Corporate Purposes"),
    ("are proposed to be utilized in the following manner: 1) Funding working capital requirements; 2) General Corporate "
     "Purposes (Collectively", "1) Funding working capital requirements; 2) General Corporate Purposes")])
def test_lists_of_objects_after_a_full_stop_or_numbered_with_a_bracket(text, listed):
    got = by_field(extract_document("rhp", [page(text, index=89, section="Objects of the offer")]))
    assert got["issue.objects"].value == listed


def test_a_bank_without_limited_in_its_name_is_a_lead_manager_and_a_missing_name_is_never_silent():
    """Aegis Vopak, Carraro and ICICI Prudential: BNP Paribas was left out of the list without a word."""
    from app.pipeline.s4_extract.text_fields import Refused, _lead_managers
    table = ("ICICI Securities Limited Ramesh Rao Email: a.ipo@icici.com Telephone: +91 22 6807 7100 BNP Paribas Asha Shah "
             "Email: dl.a.ipo@bnp.com Telephone: +91 22 3370 4000 HDFC Bank Limited Bharti Rao "
             "Email: a.ipo@hdfc.com Tel: 33958233")
    assert _lead_managers(table) == ["ICICI Securities Limited", "BNP Paribas", "HDFC Bank Limited"]
    with pytest.raises(Refused, match="3 e-mail addresses but 2 names"):
        _lead_managers(table.replace("BNP Paribas", "Example Bank"))


def test_a_former_name_in_brackets_is_no_part_of_a_company_name_however_limited_is_spelt():
    """Laxmi Dental's cover: "MUFG INTIME INDIA PRIVATE LIMTIED (FORMERLY KNOWN AS LINK INTIME ... LIMITED)"."""
    from app.pipeline.s4_extract.text_fields import companies
    raw = "SAMPLE INDIA PRIVATE LIMTIED (FORMERLY KNOWN AS OTHER INDIA PRIVATE LIMITED"
    assert not [raw[a:b] for a, b in companies(raw) if raw[a:b].startswith("SAMPLE")]


@pytest.mark.parametrize("raw, names", [
    ("SHAZAD RUSTOMJI, MANIHSA SHAZAD RUSTOMJI & ROHAN SHAZAD RUSTOMJI",                                      # Stallion
     ["Shazad Rustomji", "Manihsa Shazad Rustomji", "Rohan Shazad Rustomji"]),
    ("ASHA RAO, BATLIVALA & KARANI SECURITIES INDIA PRIVATE LIMITED",
     ["Asha Rao", "Batlivala & Karani Securities India Private Limited"]),
    ("ASHA RAO, R K JAIN & SONS HUF", ["Asha Rao", "R K Jain & Sons Huf"])])
def test_an_ampersand_between_two_people_separates_them(raw, names):
    assert name_list(raw) == names
