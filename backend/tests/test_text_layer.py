"""Text layer (design §4.2): pages streamed one at a time, words kept with display-space boxes, rotation
normalised, Page rows with printed labels, words stored per page, idempotent, audited."""

import json
import tracemalloc
import types
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from app.core.audit_chain import verify_stored_chain
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.enums import Confidentiality, DocumentType
from app.models.page import Page
from app.pipeline.s1_ingest.service import DocumentMeta, ingest
from app.pipeline.s2_parse.text_layer import detect_language, iter_pages, page_words, parse_document

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "tonbo"
META = DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC)


def numbered_pdf(pages: int = 6, cover: int = 2, scanned: tuple[int, ...] = ()) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        if i in scanned:
            continue
        page.insert_text((72, 100), f"Capital Structure of Tonbo Imaging India Limited, section text {i}")
        if i >= cover:
            page.insert_text((293, 805), str(i - cover + 1))           # printed footer number
    return doc.tobytes()


@pytest.fixture
def store(tmp_path):
    return LocalStorage(tmp_path / "storage")


def test_words_carry_display_space_boxes_on_rotated_pages():
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Rotated table heading")
    page.set_rotation(90)
    [first, *_] = page_words(page)
    x0, y0, x1, y1, text = first[:5]
    assert text == "Rotated"
    assert page.rect.width == 842 and 0 <= x0 < x1 <= 842 and 0 <= y0 < y1 <= 595
    assert x0 > 700                                    # top-left of the unrotated page is top-right when shown


def test_iter_pages_streams_lazily():
    pages = iter_pages(numbered_pdf(3))
    assert isinstance(pages, types.GeneratorType)
    first = next(pages)
    assert first.page_index == 0 and first.width == 595 and first.height == 842 and first.rotation == 0
    assert first.has_text_layer and first.language == "en"


def test_detect_language():
    assert detect_language("Bids can be made for a minimum of 21 Equity Shares") == "en"
    assert detect_language("बोली न्यूनतम 21 इक्विटी शेयरों के लिए लगाई जा सकती है") == "hi"
    assert detect_language("\x01\x02\x03") is None


def test_parse_document_creates_pages_with_labels_and_stored_words(session, store):
    doc = ingest(session, store, numbered_pdf(6, cover=2, scanned=(4,)), META, uploaded_by="user:analyst").document
    pages = parse_document(session, store, doc)
    session.commit()

    assert [p.page_index for p in pages] == list(range(6))
    assert [p.printed_label for p in pages] == [None, None, "1", "2", None, "4"]
    assert [p.has_text_layer for p in pages] == [True, True, True, True, False, True]
    assert pages[4].language is None and pages[0].language == "en"
    stored = json.loads(store.get(pages[2].words_storage_key))
    assert stored["page_index"] == 2 and stored["width"] == 595 and stored["rotation"] == 0
    assert any(w[4] == "Capital" for w in stored["words"])
    assert all(len(w) == 8 for w in stored["words"])

    [ev] = session.scalars(select(AuditEvent).where(AuditEvent.action == "document.parsed")).all()
    assert ev.record_id == doc.id and ev.after_value["pages"] == 6 and ev.after_value["pages_needing_ocr"] == 1
    assert ev.after_value["pages_labelled"] == 3
    assert verify_stored_chain(session) == (True, None)


def test_parse_document_is_idempotent(session, store):
    doc = ingest(session, store, numbered_pdf(4), META, uploaded_by="user:analyst").document
    first = parse_document(session, store, doc)
    again = parse_document(session, store, doc)
    session.commit()
    assert [p.id for p in again] == [p.id for p in first]
    assert len(session.scalars(select(Page)).all()) == 4
    assert len(session.scalars(select(AuditEvent).where(AuditEvent.action == "document.parsed")).all()) == 1


def test_non_pdf_document_has_no_pages(session, store):
    meta = DocumentMeta("exposure_summary.csv", DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL)
    doc = ingest(session, store, b"limit_name,limit_inr\nIssuer,1000\n", meta, uploaded_by="user:analyst").document
    assert parse_document(session, store, doc) == []


def test_python_memory_stays_flat_while_streaming():
    data = numbered_pdf(120)
    tracemalloc.start()
    for i, _page in enumerate(iter_pages(data)):
        if i == 10:
            early = tracemalloc.get_traced_memory()[0]
    late = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert late - early < 2_000_000                    # pages are not accumulated


@pytest.mark.skipif(not (RAW / "rhp.pdf").exists(), reason="Tonbo RHP not in data/raw (shared via Drive)")
def test_real_rhp_554_pages(session, store):
    data = (RAW / "rhp.pdf").read_bytes()
    doc = ingest(session, store, data, META, uploaded_by="user:analyst").document
    pages = parse_document(session, store, doc)          # flat memory is asserted on the synthetic file above
    assert len(pages) == 554
    assert pages[93].printed_label == "89" and pages[110].printed_label == "106"
    assert pages[0].printed_label is None and pages[447].printed_label == "443"
    words = json.loads(store.get(pages[110].words_storage_key))["words"]
    assert any(w[4] == "57,282,100" for w in words)
