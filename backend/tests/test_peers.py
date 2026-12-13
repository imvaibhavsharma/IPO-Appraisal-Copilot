"""Listed industry peers from the RHP's Basis for offer price (s4_extract/peers.py)."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.pipeline.s4_extract.peers import extract_peers
from app.pipeline.s4_extract.text_fields import TextPage

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
SECTION = "Basis for offer price"

SUMMARY = ("Based on the peer group information (excluding our Company) given below in this section, the highest P/E "
           "ratio is 117.74, the lowest P/E ratio is 45.70 and the average P/E ratio is 81.62.")
HEADER = ("(f) Comparison of accounting ratios with listed industry peers Name of the Company Standalone / "
          "Consolidated Revenue from Operations (₹ in million) Face Value per Equity Share (₹) Closing price as on "
          "October 7, 2026 P/E EPS (Basic) (₹) EPS (Diluted) (₹) RoNW (%) NAV (₹ per share)")
ROWS = ("Our Company Consolidated 3,626.48 2.00 NA NA 9.19 8.88 9.75 96.57",
        "Paras Defence and Space Technologies Limited Consolidated 4,765.70 5.00 1,286.95 117.74 10.93 10.93 NA 90.02",
        "Data Patterns (India) Limited Standalone 9,247.70 2.00 4,231.00 87.29 48.47 48.47 17.00 310.08",
        "Astra Microwave Products Limited Consolidated 11,628.02 2.00 1,701.15 83.92 20.32 20.27 NA 138.46",
        "Zen Technologies Limited Consolidated 6,876.90 1.00 1,580.35 73.44 21.52 21.52 NA 209.22",
        "Bharat Electronics Limited Consolidated 2,76,101.10 1.00 378.85 45.70 8.29 8.29 NA 32.82",
        "Source: All the financial information for listed industry peers is sourced from the filings")


def words(*lines, y0=100.0):
    out = []
    for n, line in enumerate(lines):
        x, y = 50.0, y0 + 12 * n
        for k, w in enumerate(line.split()):
            out.append((x, y, x + 6 * len(w), y + 10, w, n, 0, k))
            x += 6 * len(w) + 6
    return out


def pages(rows=ROWS, summary=SUMMARY, section=SECTION):
    return [TextPage(143, section, words(summary)), TextPage(145, section, words(HEADER, *rows))]


def test_peers_are_the_tables_rows_except_the_issuer_each_cited_with_the_price_date():
    res = extract_peers(pages())
    (c,) = [c for c in res.candidates if c.field_name == "valuation.peers"]
    assert c.page_index == 145 and not res.issues
    peers = c.value
    assert [p["name"] for p in peers] == ["Paras Defence and Space Technologies Limited", "Data Patterns (India) Limited",
                                         "Astra Microwave Products Limited", "Zen Technologies Limited",
                                         "Bharat Electronics Limited"]
    bel = peers[-1]
    assert bel == {"name": "Bharat Electronics Limited", "basis": "Consolidated", "revenue_inr_mn": "276101.10",
                   "face_value": "1.00", "price": "378.85", "price_as_on": "2026-10-07", "pe": "45.70",
                   "eps_basic": "8.29", "eps_diluted": "8.29", "ronw_pct": None, "nav": "32.82"}
    assert peers[1]["basis"] == "Standalone" and peers[1]["ronw_pct"] == "17.00"
    assert "5 listed peers" in c.raw_text and "October 7, 2026" in c.raw_text
    assert "reported on a standalone basis: Data Patterns (India) Limited" in c.raw_text


def test_the_printed_average_pe_is_its_own_cited_field_from_the_summary_sentence():
    res = extract_peers(pages())
    (avg,) = [c for c in res.candidates if c.field_name == "valuation.peer_pe_average"]
    assert (avg.value, avg.base_unit, avg.raw_text, avg.page_index) == (D("81.62"), "x", "81.62", 143)
    assert avg.bbox is not None
    assert not [c for c in extract_peers(pages(summary="no summary printed")).candidates
                if c.field_name == "valuation.peer_pe_average"]


def test_a_pe_that_is_not_price_over_diluted_eps_or_a_summary_that_disagrees_stores_nothing():
    bad_row = [r.replace("73.44", "93.44") if r.startswith("Zen") else r for r in ROWS]
    res = extract_peers(pages(rows=bad_row, summary="no summary on this page"))
    assert not res.candidates and "Zen Technologies Limited" in res.issues[0].reason
    res = extract_peers(pages(summary=SUMMARY.replace("81.62", "80.00")))
    assert not res.candidates and "average" in res.issues[0].reason
    res = extract_peers(pages(summary="no summary printed"))                    # the summary check is optional
    assert len(res.candidates) == 1 and "no printed highest/lowest/average" in res.candidates[0].raw_text


def test_only_the_basis_for_offer_price_and_only_the_known_header():
    assert not extract_peers(pages(section="Our business")).candidates
    odd = [TextPage(145, SECTION, words(HEADER.replace("P/E EPS (Basic)", "EPS (Basic) P/E"), *ROWS))]
    res = extract_peers(odd)
    assert not res.candidates and not res.issues                               # an unknown layout: not read


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_five_peers_median_pe_83_92_on_printed_page_141():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        found = [TextPage(i, SECTION, page_words(doc[i])) for i in range(142, 160)]
    res = extract_peers(found)
    c, avg = res.candidates
    assert (avg.field_name, avg.value) == ("valuation.peer_pe_average", D("81.62"))
    assert c.page_index == 145 and len(c.value) == 5 and not res.issues
    pes = sorted(D(p["pe"]) for p in c.value)
    assert pes[2] == D("83.92") and pes[0] == D("45.70") and pes[-1] == D("117.74")
