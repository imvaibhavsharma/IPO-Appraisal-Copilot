"""Listed industry peers from the RHP's Basis for offer price (s4_extract/peers.py), on the layouts RHPs print."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.pipeline.s4_extract.peers import extract_peers, pe_agrees
from app.pipeline.s4_extract.text_fields import TextPage

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "tonbo"
D = Decimal
SECTION = "Basis for offer price"

SUMMARY = ("Based on the peer group information (excluding our Company) given below in this section, the highest P/E "
           "ratio is 117.74, the lowest P/E ratio is 45.70 and the average P/E ratio is 81.62.")
X = (50, 150, 215, 270, 310, 365, 405, 445, 485, 525)          # name, basis, then the eight columns of figures
HEADER = [[(50, "Name of the"), (150, "Standalone /"), (215, "Revenue"), (270, "Face"), (310, "Closing"),
           (365, "P/E"), (405, "EPS"), (445, "EPS"), (485, "RoNW"), (525, "NAV")],
          [(50, "Company"), (150, "Consolidated"), (215, "(₹ in"), (270, "Value"), (310, "price as on"),
           (405, "(Basic)"), (445, "(Diluted)"), (485, "(%)"), (525, "(₹ per")],
          [(215, "million)"), (270, "(₹)"), (310, "October 7,"), (405, "(₹)"), (445, "(₹)"), (525, "share)")],
          [(310, "2026")]]
OWN = ("Our Company", "Consolidated", "3,626.48", "2.00", "NA", "NA", "9.19", "8.88", "9.75", "96.57")
ROWS = [("Paras Defence and|Space Technologies|Limited", "Consolidated", "4,765.70", "5.00", "1,286.95", "117.74", "10.93",
         "10.93", "NA", "90.02"),
        ("Data Patterns|(India) Limited", "Standalone", "9,247.70", "2.00", "4,231.00", "87.29", "48.47", "48.47", "17.00",
         "310.08"),
        ("Astra Microwave|Products Limited", "Consolidated", "11,628.02", "2.00", "1,701.15", "83.92", "20.32", "20.27", "NA",
         "138.46"),
        ("Zen Technologies|Limited", "Consolidated", "6,876.90", "1.00", "1,580.35", "73.44", "21.52", "21.52", "NA", "209.22"),
        ("Bharat Electronics|Limited", "Consolidated", "2,76,101.10", "1.00", "378.85", "45.70", "8.29", "8.29", "NA",
         "32.82")]


def words(*lines, y0=100.0, step=10.0):
    """Printed lines of (x, text) cells, or of plain text from the left margin; None is an empty line."""
    out, y = [], y0
    for line in lines:
        for x, text in ([(50, line)] if isinstance(line, str) else line or []):
            for w in text.split():
                out.append((x, y, x + 4 * len(w), y + 9, w, 0, 0, 0))
                x += 4 * len(w) + 2
        y += step
    return out


def table(rows, header=HEADER, group="Listed peers", own=OWN, xs=X):
    """The header, the issuer's row, the group's title and the peers, their names wrapped, a gap between two rows."""
    lines = [*header, None]
    for name, *cells in [*([own] if own else []), *([(group,)] if group else []), *rows]:
        first, *more = name.split("|")
        lines += [[(xs[0], first), *((x, c) for x, c in zip(xs[1:], cells, strict=False) if c)], *([(xs[0], m)] for m in more),
                  None]
    return lines


def pages(rows=ROWS, summary=SUMMARY, section=SECTION, **kw):
    return [TextPage(143, section, words(summary)), TextPage(145, section, words(*table(rows, **kw)))]


def peers_of(res):
    (c,) = [c for c in res.candidates if c.field_name == "valuation.peers"]
    return c


def changed(company, column, text):
    return [tuple(text if k == column else v for k, v in enumerate(r)) if r[0].startswith(company) else r for r in ROWS]


def test_peers_are_the_tables_rows_except_the_issuer_with_the_price_date():
    res = extract_peers(pages())
    c = peers_of(res)
    assert c.page_index == 145 and not res.issues
    assert [p["name"] for p in c.value] == ["Paras Defence and Space Technologies Limited", "Data Patterns (India) Limited",
                                            "Astra Microwave Products Limited", "Zen Technologies Limited",
                                            "Bharat Electronics Limited"]
    assert c.value[-1] == {"name": "Bharat Electronics Limited", "basis": "Consolidated", "revenue_inr_mn": "276101.10",
                           "face_value": "1.00", "price": "378.85", "price_as_on": "2026-10-07", "pe": "45.70",
                           "eps_basic": "8.29", "eps_diluted": "8.29", "ronw_pct": None, "nav": "32.82"}
    assert c.value[1]["basis"] == "Standalone" and c.value[1]["ronw_pct"] == "17.00"
    assert "5 listed peers" in c.raw_text and "October 7, 2026" in c.raw_text
    assert "highest, lowest and average P/E match" in c.raw_text
    assert "reported on a standalone basis: Data Patterns (India) Limited" in c.raw_text


def test_of_several_comparisons_the_one_the_sections_summary_describes_is_read_else_the_consolidated_one():
    """Krishna Buildspace and TMC Transformers compare the peers twice, on standalone and on consolidated figures."""
    other = [(*r[:4], f"{50 * D(r[7])}", "50.00", *r[6:]) for r in ROWS]                      # P/Es the summary does not name

    def comparison(index, rows, title):
        return TextPage(index, SECTION, words(title, *table(rows)))

    first, second = comparison(145, ROWS, "On a standalone basis"), comparison(146, other, "On a consolidated basis")
    c = peers_of(extract_peers([TextPage(143, SECTION, words(SUMMARY)), first, second]))
    assert c.page_index == 145 and "one of 2 such tables in the section, on standalone figures" in c.raw_text
    c = peers_of(extract_peers([first, second]))                                             # no summary to go by
    assert c.page_index == 146 and "on consolidated figures" in c.raw_text


def test_the_printed_average_pe_is_its_own_cited_field():
    (avg,) = [c for c in extract_peers(pages()).candidates if c.field_name == "valuation.peer_pe_average"]
    assert (avg.value, avg.base_unit, avg.raw_text, avg.page_index) == (D("81.62"), "x", "81.62", 143)
    assert avg.bbox is not None
    listed = words("Industry peer group P/E ratio", [(60, "Highest"), (400, "117.74")], [(60, "Lowest"), (400, "45.70")],
                   [(60, "Average"), (400, "81.62")])
    res = extract_peers([TextPage(143, SECTION, listed), pages()[1]])                      # the other form RHPs print
    assert [c.value for c in res.candidates if c.field_name == "valuation.peer_pe_average"] == [D("81.62")]
    assert [c.field_name for c in extract_peers(pages(summary="no summary printed")).candidates] == ["valuation.peers"]


def test_one_pe_that_is_not_price_over_eps_is_kept_as_printed_and_named():
    c = peers_of(extract_peers(pages(rows=changed("Zen", 5, "93.44"))))
    assert c.value[3]["pe"] == "93.44"
    assert "Zen Technologies Limited: P/E 93.44 is not the closing price 1580.35 / EPS 21.52 = 73.44" in c.raw_text
    assert "the section prints the average P/E as 81.62; the table gives 85.62" in c.raw_text


def test_columns_that_are_not_what_they_seem_store_nothing():
    shifted = [r[:5] + (r[8] if r[8] != "NA" else "9.99", *r[6:]) for r in ROWS]           # RoNW read as the P/E
    res = extract_peers(pages(rows=shifted))
    assert not res.candidates and "is not the closing price" in res.issues[0].reason


def test_columns_are_known_by_their_headings_in_any_order():
    swap = (0, 1, 2, 3, 4, 6, 7, 5, 8, 9)                                                  # EPS, EPS, P/E
    header = [[(X[swap.index(X.index(x))] if x in X else x, text) for x, text in line] for line in HEADER]
    c = peers_of(extract_peers(pages(rows=[tuple(r[k] for k in swap) for r in ROWS], header=header,
                                     own=tuple(OWN[k] for k in swap))))
    assert (c.value[0]["pe"], c.value[0]["eps_basic"], c.value[2]["eps_diluted"]) == ("117.74", "10.93", "20.27")


def test_without_a_group_title_the_issuer_is_left_out_by_its_name_or_its_placeholder_pe():
    own = ("APPL Containers|Limited", *OWN[1:])
    res = extract_peers(pages(group=None, own=own), issuer="APPL Containers Limited")
    assert len(peers_of(res).value) == 5
    own = ("Some Other Name|Limited", *OWN[1:5], "[●]", *OWN[6:])
    assert len(peers_of(extract_peers(pages(group=None, own=own))).value) == 5


def test_a_table_goes_on_to_the_next_page_and_the_rest_of_a_name_there_is_no_peer():
    first = TextPage(145, SECTION, words(*table([], group="", own=("Sahajanand Medical", *OWN[1:]))))
    second = TextPage(146, SECTION, words([(50, "Technologies Limited&")], None, *table(ROWS, header=[], own=None)))
    c = peers_of(extract_peers([TextPage(143, SECTION, words(SUMMARY)), first, second]))
    assert [p["name"] for p in c.value][0] == "Paras Defence and Space Technologies Limited" and len(c.value) == 5


def test_a_figure_on_a_line_of_its_own_and_a_pe_that_is_not_meaningful():
    lines = table([ROWS[0], ("Bharat Coking|Coal Limited", *ROWS[1][1:5], "Not", *ROWS[1][6:]), ROWS[2]])
    at = next(n for n, line in enumerate(lines) if line and line[0][1] == "Coal Limited")
    lines[at] = [*lines[at], (X[5], "meaningful(10)")]
    last = next(n for n, line in enumerate(lines) if line and line[0][1] == "Astra Microwave")
    lines[last] = [cell for cell in lines[last] if cell[0] != X[5]]                        # its P/E a line lower
    lines[last + 1] = [*lines[last + 1], (X[5], "83.92")]
    c = peers_of(extract_peers([TextPage(145, SECTION, words(*lines))]))
    assert [(p["name"], p["pe"]) for p in c.value] == [("Paras Defence and Space Technologies Limited", "117.74"),
                                                       ("Bharat Coking Coal Limited", None),
                                                       ("Astra Microwave Products Limited", "83.92")]


def test_a_misprinted_figure_is_not_read_and_said_so_the_rest_is():
    c = peers_of(extract_peers(pages(rows=changed("Bharat", 2, "1,4110.85"))))
    assert c.value[4]["revenue_inr_mn"] is None and c.value[4]["pe"] == "45.70"
    assert "Bharat Electronics Limited: revenue '1,4110.85' is no plain figure, not read" in c.raw_text


def test_revenue_is_in_million_whatever_unit_the_heading_names():
    header = [[(x, text.replace("(₹ in", "(₹ in")) for x, text in line] for line in HEADER]
    header[2] = [(x, "lakhs)" if text == "million)" else text) for x, text in header[2]]
    assert peers_of(extract_peers(pages(header=header))).value[0]["revenue_inr_mn"] == "476.570"
    header[2] = [(x, "units)" if text == "lakhs)" else text) for x, text in header[2]]     # no unit known: not read
    assert peers_of(extract_peers(pages(header=header))).value[0]["revenue_inr_mn"] is None


def test_an_rhp_that_says_it_has_no_listed_peers_is_quoted():
    said = "There are no listed companies in India or globally which operate in a similar business model as ours."
    res = extract_peers([TextPage(180, SECTION, words("6. Comparison with listed industry peers", said))])
    (c,) = res.candidates
    assert (c.field_name, c.value, c.raw_text, c.page_index) == ("valuation.no_listed_peers", "yes", said, 180)
    assert not extract_peers([TextPage(180, "Risk factors", words(said))]).candidates
    both = extract_peers([*pages(), TextPage(146, SECTION, words(said))])                  # a table was found
    assert "valuation.no_listed_peers" not in {c.field_name for c in both.candidates}


def test_only_the_basis_for_offer_price_and_only_a_table_with_a_pe_column():
    assert not extract_peers(pages(section="Our business")).candidates
    header = [[(x, "Growth" if text == "P/E" else text) for x, text in line] for line in HEADER]
    res = extract_peers(pages(header=header))
    assert not res.candidates and not res.issues


@pytest.mark.parametrize("pe, price, eps, ok", [("8.05", "406.30", "50.46", True), ("87.29", "4231.00", "48.47", True),
                                                ("220.77", "287.00", "1.30", True), ("22.27", "264.35", "9.56", False),
                                                ("5.00", "10.00", "0", False)])
def test_a_pe_agrees_with_price_over_eps_within_the_rounding_of_the_three(pe, price, eps, ok):
    assert pe_agrees(D(pe), D(price), D(eps)) is ok


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_five_peers_median_pe_83_92_on_printed_page_141():
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words

    with pymupdf.open(RAW / "rhp.pdf") as doc:
        found = [TextPage(i, SECTION, page_words(doc[i])) for i in range(142, 160)]
    res = extract_peers(found, issuer="Tonbo Imaging India Limited")
    c, avg = res.candidates
    assert (avg.field_name, avg.value) == ("valuation.peer_pe_average", D("81.62"))
    assert c.page_index == 145 and len(c.value) == 5 and not res.issues
    pes = sorted(D(p["pe"]) for p in c.value)
    assert pes[2] == D("83.92") and pes[0] == D("45.70") and pes[-1] == D("117.74")


def test_words_cut_in_a_name_are_joined_but_its_own_small_words_are_not():
    rows = [("Tega|Engineer|ing Limited", *ROWS[0][1:]), ("Unicommer|ce eSolutions Limited", *ROWS[1][1:]),
            ("Leela Palaces (formerly known|as Schloss Limited)", *ROWS[2][1:]), *ROWS[3:]]
    xs = (50, 190, 235, 280, 320, 365, 405, 445, 485, 525)
    header = [[(dict(zip(X, xs, strict=True)).get(x, x), text) for x, text in line] for line in HEADER]
    c = peers_of(extract_peers([TextPage(143, SECTION, words(SUMMARY)),
                                TextPage(145, SECTION, words(*table(rows, header=header, xs=xs)))]))
    assert [p["name"] for p in c.value][:3] == ["Tega Engineering Limited", "Unicommerce eSolutions Limited",
                                                "Leela Palaces (formerly known as Schloss Limited)"]


@pytest.mark.parametrize("said", [
    "Our Company does not have any comparable listed peer companies in India or globally.",
    "We do not have any listed peers whose business is comparable with ours."])
def test_a_company_may_say_that_it_has_no_listed_peers(said):
    (c,) = extract_peers([TextPage(180, SECTION, words(said))]).candidates
    assert (c.field_name, c.value) == ("valuation.no_listed_peers", "yes")


def test_a_summary_figure_with_a_footnote_mark():
    listed = words("Industry peer group P/E ratio", [(60, "Highest"), (400, "117.74^")], [(60, "Lowest"), (400, "45.70")],
                   [(60, "Average"), (400, "81.62")])
    res = extract_peers([TextPage(143, SECTION, listed), pages()[1]])
    assert [c.value for c in res.candidates if c.field_name == "valuation.peer_pe_average"] == [D("81.62")]


def test_a_basis_column_is_known_by_what_it_holds_and_a_marked_basis_is_read():
    header = [[(x, {"Standalone /": "Latest", "Consolidated": "year"}.get(text, text)) for x, text in line] for line in HEADER]
    c = peers_of(extract_peers(pages(rows=changed("Data", 1, "Standalone *"), header=header)))
    assert [p["basis"] for p in c.value] == ["Consolidated", "Standalone", "Consolidated", "Consolidated", "Consolidated"]


def test_the_issuers_row_cut_by_the_end_of_the_page_is_no_peer():
    first = TextPage(134, SECTION, words(*table([], group=None, own=("Our", *OWN[1:]))))
    second = TextPage(135, SECTION, words(*HEADER, [(50, "Company")], *table(ROWS, header=[], own=None, group=None)))
    c = peers_of(extract_peers([TextPage(133, SECTION, words(SUMMARY)), first, second]))
    assert [p["name"] for p in c.value][0] == "Paras Defence and Space Technologies Limited" and len(c.value) == 5


@pytest.mark.parametrize("group", ["Listed and unlisted peers", "Listed andunlisted Peers", "Listed Peers:"])
def test_the_line_over_the_peers_is_not_part_of_the_issuers_name(group):
    """German Green heads its peers "Listed and unlisted Peers": its own row was read as one of them."""
    got = {c.field_name: c.value for c in extract_peers(pages(group=group)).candidates}
    assert [p["name"] for p in got["valuation.peers"]] == \
        [p["name"] for p in {c.field_name: c.value for c in extract_peers(pages()).candidates}["valuation.peers"]]
