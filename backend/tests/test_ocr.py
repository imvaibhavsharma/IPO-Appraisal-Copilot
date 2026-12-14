"""OCR (design §4.2): Tesseract words in PDF points, the documented clean-ups, rule removal, the second pass for
missed words, the render resolution; OCR'd pages flow through parse_document and load_pages and their candidates
carry method OCR. With Tesseract installed (the API image, CI) and the Tonbo files present, the scanned anchor
letter reads row by row as the text-layer letter does, and the Jansatta ad's fields equal the English ad's."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from app.core.storage import LocalStorage
from app.models.case import Case
from app.models.enums import Confidentiality, DocumentType, ExtractionMethod, IpoType
from app.models.field_candidate import FieldCandidate
from app.models.page import Page
from app.pipeline.s1_ingest.service import DocumentMeta, ingest
from app.pipeline.s2_parse import ocr
from app.pipeline.s2_parse.text_layer import iter_pages, parse_document
from app.pipeline.s4_extract import anchor, text_fields
from app.pipeline.s4_extract.text_fields import TextPage

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def tsv(*rows: tuple) -> str:
    return "\n".join([HEAD, *("\t".join(str(v) for v in r) for r in rows)])


def word(text, left, top, width=40, height=20, block=1, par=1, line=1, num=1, conf="95.5"):
    return (5, 1, block, par, line, num, left, top, width, height, conf, text)


def test_tsv_words_are_converted_to_pdf_points_with_their_confidences():
    words, confs = ocr.parse_tsv(tsv(word("PRICE", 100, 200), (4, 1, 1, 1, 1, 0, 0, 0, 10, 10, "-1", ""),
                                     word("BAND:", 150, 200, num=2, conf="88")), dpi=144)
    assert words == [(50.0, 100.0, 70.0, 110.0, "PRICE", 1, 1001, 1), (75.0, 100.0, 95.0, 110.0, "BAND:", 1, 1001, 2)]
    assert confs == [Decimal("95.5"), Decimal("88")]


def test_clean_up_rupee_split_numbers_and_repeated_fragments():
    w = [(10, 10, 40, 20, "%665.00", 1, 1, 1), (45, 10, 60, 20, "TO", 1, 1, 2), (65, 10, 95, 20, "@700.00", 1, 1, 3),
         (10, 30, 50, 40, "10,00,04,", 1, 2, 1), (52, 30, 80, 40, "100.00", 1, 2, 2),
         (10, 50, 40, 60, "1.56%", 1, 3, 1), (35, 51, 38, 54, "°", 1, 4, 1),
         (10, 70, 30, 80, "12.50%", 1, 5, 1), (10, 90, 30, 100, "₹2", 1, 6, 1)]
    out = [x[4] for x in ocr.clean(w)]
    assert out == ["₹665.00", "TO", "₹700.00", "10,00,04,100.00", "1.56%", "12.50%", "₹2"]
    # a number is joined only with its neighbour on the same line, never across a wide gap
    far = [(10, 30, 50, 40, "10,00,", 1, 2, 1), (120, 30, 150, 40, "100", 1, 2, 2)]
    assert [x[4] for x in ocr.clean(far)] == ["10,00,", "100"]


def test_rules_are_removed_but_glyph_strokes_stay():
    width, height = 60, 50
    px = bytearray(b"\xff" * width * height)
    for x in range(5, 55):
        px[10 * width + x] = 0                             # a 50 px horizontal rule
    for y in range(0, 50):
        px[y * width + 40] = 90                            # a grey vertical rule
    for y in range(20, 30):
        px[y * width + 20] = 0                             # a 10 px stroke of a glyph
    out = ocr.remove_rules(bytes(px), width, height, min_run=30)
    assert all(out[10 * width + x] == 255 for x in range(5, 55))
    assert all(out[y * width + 40] == 255 for y in range(50))
    assert all(out[y * width + 20] == 0 for y in range(20, 30))


def test_the_second_pass_adds_only_words_the_first_missed():
    first = [(10, 10, 40, 20, "SBI", 1, 1, 1)]
    second = [(11, 10, 41, 20, "SB1", 1, 1, 1), (2, 30, 8, 40, "8.", 1, 2, 1)]
    assert ocr.merge_passes(first, second) == [first[0], (2, 30, 8, 40, "8.", 10_001, 2, 1)]


def test_render_resolution():
    assert ocr.dpi_for(595, 842) == ocr.RENDER_DPI                        # A4: 400 dpi stays under 6000 px
    assert ocr.dpi_for(1500, 2350.9) == 183                               # a newspaper page: capped by its side
    assert ocr.dpi_for(1500, 2350.9, image_dpi=72) == 144                 # its 72 dpi scan: a whole factor, 2x


def test_without_tesseract_the_page_is_reported_not_read(monkeypatch):
    monkeypatch.setattr(ocr, "tesseract_path", lambda: None)
    doc = pymupdf.open()
    doc.new_page()
    page = ocr.ocr_page(doc.tobytes(), 0)
    assert page.words == [] and "not installed" in page.note


def scanned_ad() -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)                   # no text layer: OCR's
    return doc.tobytes()


def test_ocr_pages_flow_through_parse_and_extraction_as_method_ocr(session, tmp_path, monkeypatch):
    words = [(72.0, 100.0, 120.0, 110.0, w, 1, 1, i) for i, w in enumerate(
        "PRICE BAND: ₹665.00 TO ₹700.00 PER EQUITY SHARE BEARING FACE VALUE OF ₹2 EACH.".split())]
    monkeypatch.setattr(ocr, "ocr_page", lambda data, i, layout="page": ocr.OcrPage(i, words, Decimal("91.0"), 144))
    store = LocalStorage(tmp_path / "s")
    doc = ingest(session, store, scanned_ad(), DocumentMeta("jansatta.pdf", DocumentType.PRICE_BAND_AD_HI,
                                                            Confidentiality.PUBLIC), uploaded_by="user:a").document
    [page] = parse_document(session, store, doc)
    assert not page.has_text_layer and page.ocr_engine == "tesseract" and page.language == "en"
    body = json.loads(store.get(page.words_storage_key))
    assert body["ocr"] == {"engine": "tesseract", "dpi": 144, "mean_confidence": "91.0"} and len(body["words"]) == 14

    pages = text_fields.load_pages(session, store, doc)
    res = text_fields.extract_document(DocumentType.PRICE_BAND_AD_HI, pages)
    got = {c.field_name: c.value for c in res.candidates}
    assert got["issue.price_band_lower"] == Decimal("665.00") and got["issue.face_value"] == Decimal("2")
    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
                appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(case)
    session.flush()
    text_fields.store_candidates(session, case.id, doc, res)
    stored = session.scalars(select(FieldCandidate).where(FieldCandidate.source_document_id == doc.id)).all()
    assert stored and {c.method for c in stored} == {ExtractionMethod.OCR}


def test_parse_without_ocr_keeps_the_page_wordless(session, tmp_path):
    store = LocalStorage(tmp_path / "s")
    doc = ingest(session, store, scanned_ad(), DocumentMeta("j.pdf", DocumentType.PRICE_BAND_AD_HI,
                                                            Confidentiality.PUBLIC), uploaded_by="user:a").document
    [page] = parse_document(session, store, doc, ocr=False)
    assert page.ocr_engine is None and text_fields.load_pages(session, store, doc) == []
    assert session.scalars(select(Page)).one().has_text_layer is False


needs_tesseract = pytest.mark.skipif(ocr.tesseract_path() is None or not (RAW / "anchor_letter_scanned.pdf").exists(),
                                     reason="Tesseract or the Tonbo scans not available here")


def ocr_pages(path: Path, layout: str) -> list[TextPage]:
    data = path.read_bytes()
    return [TextPage(pt.page_index, None, ocr.ocr_page(data, pt.page_index, layout=layout).words)
            for pt in iter_pages(data)]


def text_pages(path: Path) -> list[TextPage]:
    return [TextPage(pt.page_index, None, pt.words) for pt in iter_pages(path.read_bytes())]


def fields(res) -> dict:
    """Each field's values (a field may be printed on several pages)."""
    out: dict = {}
    for c in res.candidates:
        out.setdefault(c.field_name, []).append(c.value)
    return {k: v[0] if len(v) == 1 else sorted(map(repr, v)) for k, v in out.items()}


@needs_tesseract
def test_scanned_anchor_letter_matches_the_text_letter_row_by_row():
    scan = fields(anchor.extract_anchor(ocr_pages(RAW / "anchor_letter_scanned.pdf", "table")))
    text = fields(anchor.extract_anchor(text_pages(RAW / "anchor_letter.pdf")))
    assert scan["anchor.total_shares"] == text["anchor.total_shares"] == Decimal("3648013")
    assert scan["anchor.total_amount"] == text["anchor.total_amount"]
    rows_s, rows_t = scan["anchor.allocations"], text["anchor.allocations"]
    assert len(rows_s) == len(rows_t) == 43
    for s, t in zip(rows_s, rows_t, strict=True):
        assert (s["shares"], s["price"], s["amount"], s["page_index"]) == \
               (t["shares"], t["price"], t["amount"], t["page_index"])
        assert s["category"] in (t["category"], None)                    # a misread never names another category
        n_s, n_t = anchor._norm_name(s["name"]), anchor._norm_name(t["name"])
        assert SequenceMatcher(None, n_s, n_t).ratio() >= 0.75, (s["name"], t["name"])
    assert sum(s["category"] == t["category"] for s, t in zip(rows_s, rows_t, strict=True)) >= 42


@needs_tesseract
def test_jansatta_scan_reads_the_same_terms_as_the_english_ad():
    scan = text_fields.extract_document(DocumentType.PRICE_BAND_AD_HI,
                                        ocr_pages(RAW / "price_band_ad_jansatta.pdf", "page"))
    english = text_fields.extract_document(DocumentType.PRICE_BAND_AD_EN, text_pages(RAW / "price_band_ad_en.pdf"))
    assert fields(scan) == fields(english)
    assert {"issue.price_band_lower", "issue.price_band_upper", "issue.face_value", "issue.lot_size",
            "issue.anchor_date", "issue.bid_open", "issue.bid_close", "issue.listing_exchanges"} <= set(fields(scan))
