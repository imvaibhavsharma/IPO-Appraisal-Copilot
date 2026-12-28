"""
Streams pages through PyMuPDF; keeps words with coordinates; normalises rotation.

Pages are loaded one at a time (iter_pages is a generator), so memory stays flat on a 554-page RHP. Each word is
(x0, y0, x1, y1, text, block_no, line_no, word_no) in display coordinates: PyMuPDF reports boxes on the
unrotated page, and they are mapped through the page's rotation matrix so a highlight lands where the viewer
shows the word (landscape tables included). A page has a text layer only if it holds real letters or digits
(file_safety.has_usable_text): unmapped glyphs in e-paper scans count as none, and the page goes to OCR
(ocr.py, Tesseract): its words are stored in the same form, the Page row records ocr_engine and the OCR language,
and has_text_layer stays False. Without Tesseract installed the page keeps no words (reported in the audit event).

parse_document stores each page's words as JSON (pages/<sha[:2]>/<sha>/<index>.json, write-once) and creates
one Page row per page with its printed label (page_labels), size, rotation, language and text-layer flag. It is
idempotent: a document already parsed is returned as it is, never reprocessed. One audit event per document.

Inputs:   Document (bytes from storage)
Outputs:  Page rows + word boxes
Tests:    tests/test_text_layer.py: 554-page file processed with flat memory
Design:   docs/design.md §4.2
Status:   done (see docs/file-ownership.md)
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage, check_key
from app.models.document import Document
from app.models.enums import DocumentType
from app.models.page import Page
from app.pipeline.s1_ingest.file_safety import has_usable_text
from app.pipeline.s2_parse import ocr as ocr_mod
from app.pipeline.s2_parse.page_labels import assign_labels, footer_candidates

ACTOR = "system:s2_parse"
OCR_TABLE_DOCS = frozenset({DocumentType.ANCHOR_FILING})        # scanned letters of allocation tables
_FILETYPES = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


@dataclass(frozen=True)
class PageText:
    page_index: int
    width: float
    height: float
    rotation: int
    words: list[tuple]
    has_text_layer: bool
    language: str | None
    pdf_label: str | None
    label_candidates: list[str]


def page_words(page: pymupdf.Page) -> list[tuple]:
    """Words with boxes in display coordinates, rounded to 0.01 pt."""
    m = page.rotation_matrix if page.rotation else None             # looked up once: it is slow per word
    out = []
    for x0, y0, x1, y1, text, block, line, word in page.get_text("words"):
        r = pymupdf.Rect(x0, y0, x1, y1) * m if m is not None else pymupdf.Rect(x0, y0, x1, y1)
        r.normalize()
        out.append((round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2), text, block, line, word))
    return out


def detect_language(text: str) -> str | None:
    """'hi' when Devanagari letters are a large share of the letters, 'en' otherwise; None with no usable text."""
    if not has_usable_text(text):
        return None
    letters = [c for c in text if c.isalpha()]
    deva = sum(1 for c in letters if "ऀ" <= c <= "ॿ")
    return "hi" if letters and deva / len(letters) > 0.3 else "en"


def iter_pages(data: bytes, filetype: str = "pdf") -> Iterator[PageText]:
    with pymupdf.open(stream=data, filetype=filetype) as doc:
        for i in range(doc.page_count):
            page = doc.load_page(i)
            words = page_words(page)
            text = " ".join(w[4] for w in words)
            usable = has_usable_text(text)
            yield PageText(
                page_index=i, width=page.rect.width, height=page.rect.height, rotation=page.rotation,
                words=words, has_text_layer=usable, language=detect_language(text),
                pdf_label=(page.get_label() or None) if filetype == "pdf" else None,
                # a blank page may still print its number ("443"): labels are looked for on every page
                label_candidates=footer_candidates(words, page.rect.width, page.rect.height))
            del page


def words_key(checksum: str, page_index: int) -> str:
    return check_key(f"pages/{checksum[:2]}/{checksum}/{page_index:04d}.json")


def parse_document(session: Session, storage: Storage, document: Document, *, ocr: bool = True) -> list[Page]:
    """Create Page rows (and stored word boxes) for a document; return the existing ones if already parsed.
    Pages without a usable text layer are OCR'd (when ocr and Tesseract is installed)."""
    existing = session.scalars(select(Page).where(Page.document_id == document.id).order_by(Page.page_index)).all()
    if existing:
        return list(existing)
    filetype = _FILETYPES.get(document.mime_type or "")
    if filetype is None:
        return []                                       # CSV, Markdown, Office files: read by their own extractors

    rows: list[dict] = []
    candidates: list[list[str]] = []
    pdf_labels: list[str | None] = []
    ocr_notes: list[str] = []
    data = storage.get(document.storage_path)
    for pt in iter_pages(data, filetype):
        key = words_key(document.checksum, pt.page_index)
        words, language, engine, extra = pt.words, pt.language, None, {}
        if not pt.has_text_layer and ocr and filetype == "pdf":
            read = ocr_mod.ocr_page(data, pt.page_index, layout="table" if document.doc_type in OCR_TABLE_DOCS else "page")
            if read.note:
                ocr_notes.append(f"p{pt.page_index}: {read.note}")
            elif read.words:
                words, engine = read.words, read.engine
                language = detect_language(" ".join(w[4] for w in words))
                extra = {"ocr": {"engine": read.engine, "dpi": read.dpi,
                                 "mean_confidence": str(read.mean_confidence)}}
                if read.mean_confidence is not None and read.mean_confidence < ocr_mod.LOW_CONFIDENCE:
                    ocr_notes.append(f"p{pt.page_index}: OCR mean confidence {read.mean_confidence}")
        body = {"document_checksum": document.checksum, "page_index": pt.page_index, "width": round(pt.width, 2),
                "height": round(pt.height, 2), "rotation": pt.rotation, "words": words, **extra}
        storage.put(key, json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        rows.append({"page_index": pt.page_index, "has_text_layer": pt.has_text_layer, "language": language,
                     "rotation": pt.rotation, "width": round(pt.width), "height": round(pt.height),
                     "words_storage_key": key, "ocr_engine": engine})
        candidates.append(pt.label_candidates if engine is None else footer_candidates(words, pt.width, pt.height))
        pdf_labels.append(pt.pdf_label)

    labels = assign_labels(candidates, pdf_labels if any(pdf_labels) else None)
    pages = [Page(document_id=document.id, printed_label=label, **row) for row, label in zip(rows, labels, strict=True)]
    session.add_all(pages)
    session.flush()
    append_event(session, actor=ACTOR, action="document.parsed", record_type="document", record_id=document.id,
                 source_document_id=document.id,
                 after_value={"pages": len(pages), "pages_with_text": sum(p.has_text_layer for p in pages),
                              "pages_needing_ocr": sum(not p.has_text_layer for p in pages),
                              "pages_ocr_read": sum(p.ocr_engine is not None for p in pages),
                              "ocr_notes": ocr_notes,
                              "pages_labelled": sum(p.printed_label is not None for p in pages),
                              "languages": sorted({p.language for p in pages if p.language})})
    return pages
