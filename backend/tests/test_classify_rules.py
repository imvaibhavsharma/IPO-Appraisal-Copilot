"""Page classifier rules (design §4.3): sections from the RHP's table of contents and the bold upper-case heading
that opens each section; known headings map to the catalogue's sections; front matter is the Cover page; pages
of a section outside the catalogue are labelled by rule with no section (never sent to the LLM)."""

from pathlib import Path

import pymupdf
import pytest
import yaml
from sqlalchemy import select

from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.enums import ClassificationMethod, Confidentiality, DocumentType
from app.models.page import Page
from app.pipeline.s1_ingest.service import DocumentMeta, ingest
from app.pipeline.s2_parse.text_layer import parse_document
from app.pipeline.s3_classify.rules import (
    SECTIONS_PATH,
    TocEntry,
    classify,
    classify_document,
    find_headings,
    find_toc,
    load_sections,
    normalize_heading,
    parse_toc,
)

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
GOLD = Path(__file__).resolve().parents[2] / "data" / "gold" / "tonbo_gold.yaml"
RULE, NONE = ClassificationMethod.RULE, ClassificationMethod.NONE
CAT = load_sections()


def test_catalogue_has_the_design_sections_and_cover_page():
    labels = CAT.labels
    assert labels[0] == "Cover page" and len(labels) == 15
    for label in ("Risk factors", "Capital structure", "Basis for offer price", "Restated financial information",
                  "Outstanding litigation", "Offer structure", "Promoters and promoter group"):
        assert label in labels
    assert CAT.by_heading["CAPITAL STRUCTURE"] == "Capital structure"
    assert CAT.by_heading["SUMMARY FINANCIAL INFORMATION"] == "Restated financial information"
    assert all(h == normalize_heading(h) for h in CAT.by_heading)       # stored already normalised


@pytest.mark.parametrize("raw,expected", [
    ("SECTION II – RISK FACTORS", "RISK FACTORS"),
    ("SECTION VIII - OTHER REGULATORY AND STATUTORY DISCLOSURES", "OTHER REGULATORY AND STATUTORY DISCLOSURES"),
    ("SECTION IV: ABOUT OUR COMPANY", "ABOUT OUR COMPANY"),
    ("MANAGEMENT’S DISCUSSION  AND ANALYSIS", "MANAGEMENT'S DISCUSSION AND ANALYSIS"),
    ("  capital   structure ", "CAPITAL STRUCTURE"),
])
def test_normalize_heading(raw, expected):
    assert normalize_heading(raw) == expected


def test_parse_toc_joins_wrapped_titles_and_reads_printed_pages():
    lines = ["TABLE OF CONTENTS",
             "SECTION I - GENERAL ............................ 1",
             "CERTAIN CONVENTIONS, USE OF FINANCIAL INFORMATION AND MARKET DATA AND",
             "CURRENCY OF PRESENTATION ........................ 16",
             "SECTION II – RISK FACTORS ...................... 21",
             "CAPITAL STRUCTURE ............................. 106"]
    assert parse_toc(lines) == [
        TocEntry("GENERAL", "1"),
        TocEntry("CERTAIN CONVENTIONS, USE OF FINANCIAL INFORMATION AND MARKET DATA AND CURRENCY OF PRESENTATION",
                 "16"),
        TocEntry("RISK FACTORS", "21"), TocEntry("CAPITAL STRUCTURE", "106")]


def test_contents_with_other_leaders():
    """Monomark's RHP prints its leaders as ellipsis characters with dots after them."""
    assert parse_toc(["TABLE OF CONTENTS", "RISK FACTORS………………………………… 31", "THE OFFER ..…….. 72",
                      "OUR BUSINESS … 214"]) == [
        TocEntry("RISK FACTORS", "31"), TocEntry("THE OFFER", "72"), TocEntry("OUR BUSINESS", "214")]


def test_a_title_as_wide_as_the_page_has_no_leaders():
    """Priority Jewels prints its management discussion's page number right after the title."""
    lines = ["TABLE OF CONTENTS", "OTHER FINANCIAL INFORMATION ........ 279",
             "MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND", "RESULTS OF OPERATIONS 280",
             "CAPITALISATION STATEMENT ........ 298"]
    assert parse_toc(lines) == [
        TocEntry("OTHER FINANCIAL INFORMATION", "279"),
        TocEntry("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS", "280"),
        TocEntry("CAPITALISATION STATEMENT", "298")]
    # a number that does not fit between the pages around it is part of the title
    assert parse_toc([lines[0], lines[1], "FORM 16", "AND OTHER STATEMENTS ........ 298"])[-1] == TocEntry(
        "FORM 16 AND OTHER STATEMENTS", "298")


def test_contents_are_read_by_printed_line_even_when_stored_word_by_word():
    """A justified title may be stored one word at a time; read as stored, only its last line would be an entry."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 60), "TABLE OF CONTENTS")
    for x, word in ((72, "MANAGEMENT'S"), (190, "DISCUSSION"), (290, "AND"), (340, "ANALYSIS"), (430, "OF")):
        page.insert_text((x, 100), word)
    page.insert_text((72, 115), "RESULTS OF OPERATIONS ................................ 438")
    page.insert_text((72, 130), "CAPITALISATION STATEMENT ............................. 481")
    page.insert_text((72, 145), "RISK FACTORS ......................................... 21")
    assert find_toc(doc) == (0, [TocEntry("MANAGEMENT'S DISCUSSION AND ANALYSIS OF RESULTS OF OPERATIONS", "438"),
                                 TocEntry("CAPITALISATION STATEMENT", "481"), TocEntry("RISK FACTORS", "21")])


def test_find_headings_needs_bold_upper_case_and_joins_wrapped_lines():
    titles = {"CAPITAL STRUCTURE", "THE OFFER", "CERTAIN CONVENTIONS AND CURRENCY OF PRESENTATION"}
    assert find_headings([("CAPITAL STRUCTURE", True)], titles) == ["CAPITAL STRUCTURE"]
    assert find_headings([("CAPITAL STRUCTURE", False)], titles) == []           # plain text is not a heading
    assert find_headings([("The Offer", True)], titles) == []                    # sub-heading in Terms of the Offer
    assert find_headings([("CERTAIN CONVENTIONS AND", True), ("CURRENCY OF PRESENTATION", True)], titles) == [
        "CERTAIN CONVENTIONS AND CURRENCY OF PRESENTATION"]
    assert find_headings([("SECTION III – INTRODUCTION", True), ("THE OFFER", True)], titles | {"INTRODUCTION"}) == [
        "INTRODUCTION", "THE OFFER"]


def test_classify_follows_toc_and_headings():
    toc = [TocEntry("DEFINITIONS AND ABBREVIATIONS", "1"), TocEntry("RISK FACTORS", "3"),
           TocEntry("CAPITAL STRUCTURE", "5"), TocEntry("OFFER PROCEDURE", "7")]
    labels = [None, None, "1", "2", "3", "4", "5", "6", "7", "8"]
    headings = [[], [], ["DEFINITIONS AND ABBREVIATIONS"], [], ["RISK FACTORS"], [], ["CAPITAL STRUCTURE"], [],
                ["OFFER PROCEDURE"], []]
    out = classify(labels, headings, toc, CAT, toc_page=1)
    assert [a.section for a in out] == ["Cover page", "Cover page", None, None, "Risk factors", "Risk factors",
                                        "Capital structure", "Capital structure", None, None]
    assert [a.method for a in out] == [RULE] * 10
    assert out[3].heading == "DEFINITIONS AND ABBREVIATIONS" and out[9].heading == "OFFER PROCEDURE"


def test_the_pages_before_printed_page_1_are_the_cover_when_the_contents_page_is_a_picture():
    """AceVector's contents page has no text: its first pages were left without a section and the cover was not read."""
    labels = [None, None, None, None, "2", "3", "4"]
    headings = [[], [], [], [], [], ["RISK FACTORS"], []]
    out = classify(labels, headings, [], CAT, toc_page=None)
    assert [a.section for a in out] == ["Cover page"] * 3 + [None, None, "Risk factors", "Risk factors"]
    out = classify(["1", "2", "3"], [[], [], ["RISK FACTORS"]], [], CAT, toc_page=None)          # numbered from the first page
    assert [a.section for a in out] == [None, None, "Risk factors"]


def test_heading_repeated_later_starts_where_the_printed_page_matches():
    toc = [TocEntry("RISK FACTORS", "1"), TocEntry("DECLARATION", "4")]
    labels = ["1", "2", "3", "4", "5"]
    headings = [["RISK FACTORS"], [], ["DECLARATION"], ["DECLARATION"], ["DECLARATION"]]
    out = classify(labels, headings, toc, CAT, toc_page=None)
    assert [a.heading for a in out] == ["RISK FACTORS", "RISK FACTORS", "RISK FACTORS", "DECLARATION", "DECLARATION"]


def test_toc_entry_without_a_found_heading_starts_on_its_printed_page():
    toc = [TocEntry("RISK FACTORS", "1"), TocEntry("CAPITAL STRUCTURE", "3")]
    out = classify(["1", "2", "3", "4"], [["RISK FACTORS"], [], [], []], toc, CAT, toc_page=None)
    assert [a.section for a in out] == ["Risk factors", "Risk factors", "Capital structure", "Capital structure"]


def test_without_toc_only_catalogue_headings_count_and_front_matter_needs_page_numbers():
    headings = [[], ["RISK FACTORS"], [], ["CAPITAL STRUCTURE"]]
    out = classify([None, "1", "2", "3"], headings, [], CAT, toc_page=None)
    assert [a.section for a in out] == ["Cover page", "Risk factors", "Risk factors", "Capital structure"]
    out = classify([None] * 4, headings, [], CAT, toc_page=None)          # no printed page 1 to count from
    assert out[0].section is None and out[0].method == NONE


def test_last_heading_on_a_page_wins():
    toc = [TocEntry("INTRODUCTION", "1"), TocEntry("THE OFFER", "1"), TocEntry("CAPITAL STRUCTURE", "2")]
    out = classify(["1", "2"], [["INTRODUCTION", "THE OFFER"], ["CAPITAL STRUCTURE"]], toc, CAT, toc_page=None)
    assert out[0].section == "Offer document summary" and out[0].heading == "THE OFFER"


# --- end to end ----------------------------------------------------------------------------------------------
def rhp_like_pdf() -> bytes:
    doc = pymupdf.open()
    cover = doc.new_page(width=595, height=842)
    cover.insert_text((72, 100), "RED HERRING PROSPECTUS of Example Limited, cover page text", fontname="helv")
    toc = doc.new_page(width=595, height=842)
    y = 100
    for line in ["TABLE OF CONTENTS", "SECTION I - GENERAL ........................ 1",
                 "SECTION II - RISK FACTORS .................. 2", "CAPITAL STRUCTURE .......................... 4",
                 "OFFER PROCEDURE ............................ 5"]:
        toc.insert_text((72, y), line, fontname="helv", fontsize=9)
        y += 14
    body = [("SECTION I - GENERAL", "Definitions follow."), ("SECTION II - RISK FACTORS", "Risks follow."),
            (None, "More risks. CAPITAL STRUCTURE is discussed later."), ("CAPITAL STRUCTURE", "Share capital."),
            ("OFFER PROCEDURE", "How to bid.")]
    for n, (heading, text) in enumerate(body, start=1):
        page = doc.new_page(width=595, height=842)
        if heading:
            page.insert_text((72, 80), heading, fontname="hebo", fontsize=10)
        page.insert_text((72, 120), text, fontname="helv", fontsize=10)
        page.insert_text((293, 810), str(n), fontname="helv", fontsize=9)
    return doc.tobytes()


@pytest.fixture
def store(tmp_path):
    return LocalStorage(tmp_path / "storage")


def test_classify_document_sets_page_sections_once_and_audits(session, store):
    doc = ingest(session, store, rhp_like_pdf(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    parse_document(session, store, doc)
    pages = classify_document(session, store, doc)
    assert [p.section for p in pages] == ["Cover page", "Cover page", None, "Risk factors", "Risk factors",
                                          "Capital structure", None]
    assert all(p.section_method == RULE for p in pages)
    classify_document(session, store, doc)
    events = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.classified")).all()
    assert len(events) == 1
    assert events[0].after_value["toc_entries"] == 4 and events[0].after_value["sections"]["Risk factors"] == 2


def test_other_documents_get_their_document_type_label(session, store):
    doc = ingest(session, store, rhp_like_pdf(),
                 DocumentMeta("ad.pdf", DocumentType.PRICE_BAND_AD_EN, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    parse_document(session, store, doc)
    pages = classify_document(session, store, doc)
    assert {p.section for p in pages} == {"Price band advertisement"}
    assert all(p.section_method == RULE for p in pages)


def test_templates_and_previous_notes_get_no_section(session, store):
    doc = ingest(session, store, rhp_like_pdf(),
                 DocumentMeta("note.pdf", DocumentType.PREVIOUS_NOTE, Confidentiality.INTERNAL),
                 uploaded_by="analyst").document
    parse_document(session, store, doc)
    assert classify_document(session, store, doc) == []
    assert all(p.section_method == NONE for p in session.scalars(select(Page)).all())


def test_document_without_contents_or_headings_is_classified_once(session, store):
    plain = pymupdf.open()
    plain.new_page(width=595, height=842).insert_text((72, 100), "No headings on this page at all", fontname="helv")
    doc = ingest(session, store, plain.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC),
                 uploaded_by="analyst").document
    parse_document(session, store, doc)
    classify_document(session, store, doc)
    classify_document(session, store, doc)
    events = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.classified")).all()
    assert len(events) == 1 and events[0].after_value["unlabelled"] == 1


def test_every_document_type_label_is_a_known_type():
    assert set(CAT.by_doc_type) <= {t.value for t in DocumentType}
    assert DocumentType.PREVIOUS_NOTE.value not in CAT.by_doc_type
    assert DocumentType.TEMPLATE.value not in CAT.by_doc_type


def sources(node):
    if isinstance(node, dict):
        if isinstance(node.get("source"), dict):
            yield node["source"]
        for v in node.values():
            yield from sources(v)
    elif isinstance(node, list):
        for v in node:
            yield from sources(v)


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="RHP not in data/raw (shared via Drive)")
def test_real_rhp_sections_match_gold_and_contents(session, store):
    doc = ingest(session, store, (RAW / "rhp.pdf").read_bytes(), DocumentMeta(
        "rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC), uploaded_by="analyst").document
    parse_document(session, store, doc)
    pages = classify_document(session, store, doc)
    section = {p.page_index: p.section for p in pages}
    gold = yaml.safe_load(GOLD.read_text(encoding="utf-8"))
    cited = [src for src in sources(gold) if src.get("doc") == "rhp" and "pdf_page_index" in src]
    assert len(cited) >= 12
    for src in cited:
        assert section[src["pdf_page_index"]] == src["section"], src
    expected = {4: "Cover page", 25: "Risk factors", 74: "Risk factors", 88: "Offer document summary",
                91: "Restated financial information", 142: "Basis for offer price", 164: "Industry overview",
                249: "Our business", 304: "Management", 322: "Promoters and promoter group",
                331: "Restated financial information", 409: "Other financial information",
                447: "Other financial information", 451: "Outstanding litigation", 482: "Offer structure",
                138: "Objects of the offer"}
    for idx, label in expected.items():
        assert section[idx] == label, (idx, section[idx])
    for idx in (5, 290, 500, 553):                                  # definitions, history, procedure, declaration
        assert section[idx] is None and pages[idx].section_method == RULE


@pytest.mark.skipif(not (RAW / "drhp.pdf").exists(), reason="DRHP not in data/raw (shared via Drive)")
def test_real_drhp_sections_follow_the_page_number_jump(session, store):
    doc = ingest(session, store, (RAW / "drhp.pdf").read_bytes(), DocumentMeta(
        "drhp.pdf", DocumentType.DRHP, Confidentiality.PUBLIC), uploaded_by="analyst").document
    parse_document(session, store, doc)
    pages = classify_document(session, store, doc)
    labelled = {p.section for p in pages if p.section}
    assert {"Risk factors", "Capital structure", "Restated financial information", "Offer structure"} <= labelled
    assert sum(p.section_method == NONE for p in pages) == 0


def test_gold_sections_are_catalogue_labels():
    gold = yaml.safe_load(GOLD.read_text(encoding="utf-8"))
    known = set(CAT.labels) | set(CAT.by_doc_type.values())
    used = {src["section"] for src in sources(gold) if src.get("section")}
    assert used and used <= known, used - known


def test_sections_file_is_safe_yaml():
    data = yaml.safe_load(SECTIONS_PATH.read_text(encoding="utf-8"))
    assert {s["label"] for s in data["sections"]} == set(CAT.labels)


@pytest.mark.parametrize(("title", "label"), [
    ("SUMMARY FINANCIAL STATEMENTS", "Restated financial information"),
    ("RESTATED CONSOLIDATED AND STANDALONE FINANCIAL INFORMATION", "Restated financial information"),      # Orient Cables
    ("SUMMARY OF RESTATED CONSOLIDATED & STANDALONE FINANCIAL STATEMENTS", "Restated financial information"),
    ("SUMMARY OF RESTATED CONSOLIDATED FINANCIAL INFORMATION", "Restated financial information"),
    ("SUMMARY OF CONSOLIDATED FINANCIAL INFORMATION", "Restated financial information"),
    ("RESTATED IND AS CONSOLIDATED FINANCIAL STATEMENTS", "Restated financial information"),
    ("BASIS FOR THE OFFER PRICE", "Basis for offer price"),
    ("BASIS OF ISSUE PRICE", "Basis for offer price"),
    ("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATION",
     "Other financial information"),
    ("MANAGEMENT DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS", "Other financial information"),
    ("OUTSTANDING LITIGATION AND OTHER MATERIAL DEVELOPMENTS", "Outstanding litigation"),
    ("SECTION VIII: OTHER REGULATORY AND STATUTORY DISCLOSURES", "Regulatory disclosures"),
    ("OTHER REGULATORY AND STATUTORY DISCLOUSRES", "Regulatory disclosures"),          # as one issuer spells it
    ("GOVERNMENT AND OTHER APPROVALS", None),
    ("G6 FINANCIAL STATEMENTS", None),                      # an acquired company's accounts, not the issuer's
    ("OTHER FINANCIAL INFORMATION", "Other financial information"),       # an exact heading beats a pattern
    ("TERMS OF THE OFFER", None),
    ("OUR GROUP COMPANIES", None),
    ("SUMMARY OF RESTATED CONSOLIDATED FINANCIAL INFORMATION AND RESTATED FINANCIAL INFORMATION",       # two sets of accounts
     "Restated financial information"),
    ("FINANCIAL INFORMATION AND OTHER FINANCIAL INFORMATION", None),
])
def test_section_wording_patterns(title, label):
    """The same SEBI section under another issuer's wording is found; look-alikes are not."""
    assert CAT.label(normalize_heading(title)) == label


def test_contents_without_any_leaders():
    """Technocraft Ventures prints "THE OFFER 87"; a title's second line follows its page number."""
    doc = pymupdf.open()
    page = doc.new_page()
    titles = [
        "GENERAL 1",
        "RISK FACTORS 21",
        "INTRODUCTION 80",
        "THE OFFER 87",
        "GENERAL INFORMATION 95",
        "CAPITAL STRUCTURE 104",
        "OBJECTS OF THE OFFER 120",
        "BASIS FOR OFFER PRICE 140",
        "OUR BUSINESS 200",
        "OUR MANAGEMENT 240",
        "FINANCIAL INFORMATION 280",
        "MANAGEMENT'S DISCUSSION AND ANALYSIS OF 360",
        "FINANCIAL CONDITION",
        "LEGAL AND OTHER INFORMATION 400",
    ]
    for i, line in enumerate(["TABLE OF CONTENTS", *titles]):
        page.insert_text((72, 60 + 16 * i), line)
    index, entries = find_toc(doc)
    assert index == 0 and len(entries) == 13
    assert entries[3] == TocEntry("THE OFFER", "87")
    assert entries[11] == TocEntry("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION", "360")


def test_contents_with_numbered_entries_under_named_sections():
    """Rajnandini numbers its entries and names each section on a line of its own; Vibhor and it print the page number
    between the two lines of a long title."""
    doc = pymupdf.open()
    page = doc.new_page()
    lines = [
        "SECTION I GENERAL",
        "1 DEFINITIONS AND ABBREVIATIONS 1",
        "CERTAIN CONVENTIONS, USE OF FINANCIAL INFORMATION AND MARKET",
        "2 15",
        "DATA AND CURRENCY OF FINANCIAL PRESENTATION",
        "3 FORWARD LOOKING STATEMENTS 17",
        "SECTION II RISK FACTORS 18",
        "SECTION III INTRODUCTION",
        "1 THE ISSUE 44",
        "2 SUMMARY OF OUR FINANCIAL STATEMENTS 46",
        "6 CAPITAL STRUCTURE 65",
        "7 OBJECTS OF THE ISSUE 77",
        "SECTION IV ABOUT THE COMPANY",
        "2 OUR BUSINESS 117",
        "7 DIVIDEND POLICY 173",
        "SECTION V FINANCIAL INFORMATION OF THE COMPANY",
        "1 RESTATED FINANCIAL STATEMENTS 174",
        "MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION",
        "252",
        "AND RESULTS OF OPERATIONS",
        "5 CAPITALISATION STATEMENT 271",
        "SECTION VIII DESCRIPTION OF EQUITY SHARES AND TERMS OF THE ARTICLES",
        "432",
        "OF ASSOCIATION",
    ]
    for i, line in enumerate(["TABLE OF CONTENTS", *lines]):
        page.insert_text((72, 60 + 16 * i), line)
    index, entries = find_toc(doc)
    assert index == 0 and [(e.title, e.page) for e in entries] == [
        ("DEFINITIONS AND ABBREVIATIONS", "1"),
        ("CERTAIN CONVENTIONS, USE OF FINANCIAL INFORMATION AND MARKET DATA AND CURRENCY OF FINANCIAL PRESENTATION", "15"),
        ("FORWARD LOOKING STATEMENTS", "17"), ("RISK FACTORS", "18"), ("THE ISSUE", "44"),
        ("SUMMARY OF OUR FINANCIAL STATEMENTS", "46"), ("CAPITAL STRUCTURE", "65"), ("OBJECTS OF THE ISSUE", "77"),
        ("OUR BUSINESS", "117"), ("DIVIDEND POLICY", "173"), ("RESTATED FINANCIAL STATEMENTS", "174"),
        ("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS", "252"),
        ("CAPITALISATION STATEMENT", "271"),
        ("DESCRIPTION OF EQUITY SHARES AND TERMS OF THE ARTICLES OF ASSOCIATION", "432")]


@pytest.mark.parametrize("title, label", [
    ("RESTATED FINANCIAL INFORMAION", "Restated financial information"),                # Ardee
    ("RESTATED CONSOLIDATED SUMMARY STATEMENTS", "Restated financial information"),     # Vikram Solar, another name for it
    ("CAPITAL STRUCTRE", "Capital structure"), ("RISK FACTOR", "Risk factors"),
    ("RISK FACTIONS", None), ("DIVIDEND POLICY", None)])
def test_a_heading_with_one_letter_wrong_is_that_heading(title, label):
    assert CAT.label(title) == label
