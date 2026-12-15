"""Ingest service (design §4.1): safety check, checksum identity, content-addressed storage, Document row, case
link, declared versions, audit events. Fixture PDFs are built in memory."""

import hashlib

import pymupdf
import pytest
from sqlalchemy import select

from app.core.audit_chain import verify_stored_chain
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.document import CaseDocument, Document
from app.models.enums import Confidentiality, DocumentScope, DocumentType, IpoType
from app.pipeline.s1_ingest.service import DocumentMeta, IngestError, IngestRejected, ingest, ingest_upload


def make_pdf(text: str = "Red Herring Prospectus", pages: int = 2, scanned_pages: int = 0) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"{text}, page {i + 1}: Tonbo Imaging India Limited")
    for _ in range(scanned_pages):
        doc.new_page()                                    # no text layer: needs OCR
    return doc.tobytes()


RHP = DocumentMeta(file_name="rhp.pdf", doc_type=DocumentType.RHP, confidentiality=Confidentiality.PUBLIC,
                   version_label="2026-10-10", source_owner="Issuer (SEBI filing)")


@pytest.fixture
def store(tmp_path):
    return LocalStorage(tmp_path / "storage")


def new_case(session, name="Tonbo Imaging India Limited") -> Case:
    case = Case(issuer_name=name, ipo_type=IpoType.MAINBOARD, created_by="user:analyst")
    session.add(case)
    session.flush()
    return case


def events(session, action=None):
    q = select(AuditEvent).order_by(AuditEvent.seq)
    rows = session.scalars(q).all()
    return [e for e in rows if action is None or e.action == action]


def test_new_document_is_stored_registered_linked_and_audited(session, store):
    case = new_case(session)
    data = make_pdf()
    r = ingest(session, store, data, RHP, uploaded_by="user:analyst", case_id=case.id)
    session.commit()

    doc = r.document
    assert r.created and r.linked
    assert doc.checksum == hashlib.sha256(data).hexdigest()
    assert doc.mime_type == "application/pdf" and doc.size_bytes == len(data) and doc.page_count == 2
    assert doc.ocr_flag is False and doc.scope == DocumentScope.CASE and doc.uploaded_by == "user:analyst"
    assert doc.storage_path == f"documents/{doc.checksum[:2]}/{doc.checksum}.pdf"
    assert store.get(doc.storage_path) == data
    assert session.get(CaseDocument, (case.id, doc.id)) is not None

    [ev] = events(session, "document.ingested")
    assert ev.record_id == doc.id and ev.case_id == case.id and ev.source_document_id == doc.id
    assert ev.after_value["checksum"] == doc.checksum and ev.after_value["file_name"] == "rhp.pdf"
    assert verify_stored_chain(session) == (True, None)


def test_scanned_pages_set_the_ocr_flag(session, store):
    r = ingest(session, store, make_pdf(pages=1, scanned_pages=2), RHP, uploaded_by="user:analyst")
    assert r.document.ocr_flag is True
    assert r.pages_needing_ocr == 2


def test_same_checksum_twice_is_one_document(session, store):
    case = new_case(session)
    data = make_pdf()
    first = ingest(session, store, data, RHP, uploaded_by="user:analyst", case_id=case.id)
    renamed = DocumentMeta(**{**RHP.__dict__, "file_name": "tonbo_rhp_final.pdf"})
    again = ingest(session, store, data, renamed, uploaded_by="user:other", case_id=case.id)
    session.commit()
    assert not again.created and not again.linked and again.document.id == first.document.id
    assert again.document.file_name == "rhp.pdf"                      # identity is the checksum, not the name
    assert session.scalars(select(Document)).all() == [first.document]
    assert len(events(session, "document.duplicate")) == 1


def test_identical_upload_in_another_case_is_linked_not_reprocessed(session, store):
    a, b = new_case(session, "Case A"), new_case(session, "Case B")
    data = make_pdf()
    first = ingest(session, store, data, RHP, uploaded_by="user:analyst", case_id=a.id)
    second = ingest(session, store, data, RHP, uploaded_by="user:analyst", case_id=b.id)
    session.commit()
    assert not second.created and second.linked and second.document.id == first.document.id
    assert {cd.case_id for cd in session.scalars(select(CaseDocument)).all()} == {a.id, b.id}
    assert len(events(session, "document.linked")) == 1


def test_rejected_file_is_audited_and_never_stored(session, store, tmp_path):
    case = new_case(session)
    with pytest.raises(IngestRejected) as e:
        ingest(session, store, b"MZ\x90\x00" + b"\x00" * 100, RHP, uploaded_by="user:analyst", case_id=case.id)
    session.commit()
    assert "executable" in str(e.value)
    assert session.scalars(select(Document)).all() == []
    assert not (tmp_path / "storage").exists() or not any((tmp_path / "storage").rglob("*.*"))
    [ev] = events(session, "document.rejected")
    assert ev.record_id is None and "executable" in ev.reason and ev.after_value["file_name"] == "rhp.pdf"
    assert len(ev.after_value["checksum"]) == 64


def test_declared_new_version_links_to_the_one_it_replaces(session, store):
    case = new_case(session)
    old = ingest(session, store, make_pdf("DRHP"), RHP, uploaded_by="user:analyst", case_id=case.id).document
    meta = DocumentMeta(**{**RHP.__dict__, "version_label": "2026-10-12 addendum", "replaces_id": old.id})
    new = ingest(session, store, make_pdf("RHP v2"), meta, uploaded_by="user:analyst", case_id=case.id).document
    session.commit()
    assert new.replaces_id == old.id
    assert session.get(Document, old.id) is not None                  # the old version stays
    [ev] = events(session, "document.ingested")[-1:]
    assert ev.before_value == {"replaces_id": str(old.id)}


def test_replacing_a_different_document_type_is_refused(session, store):
    case = new_case(session)
    ad = DocumentMeta(file_name="ad.pdf", doc_type=DocumentType.PRICE_BAND_AD_EN, confidentiality=Confidentiality.PUBLIC)
    old = ingest(session, store, make_pdf("Price band ad"), ad, uploaded_by="user:analyst", case_id=case.id).document
    meta = DocumentMeta(**{**RHP.__dict__, "replaces_id": old.id})
    with pytest.raises(IngestError, match="same document type"):
        ingest(session, store, make_pdf("RHP"), meta, uploaded_by="user:analyst", case_id=case.id)


def test_replacing_an_unknown_document_is_refused(session, store):
    import uuid
    meta = DocumentMeta(**{**RHP.__dict__, "replaces_id": uuid.uuid4()})
    with pytest.raises(IngestError, match="unknown"):
        ingest(session, store, make_pdf(), meta, uploaded_by="user:analyst")


def test_bank_level_document_is_stored_once_and_shared(session, store):
    a, b = new_case(session, "A"), new_case(session, "B")
    csv = b"limit_name,limit_inr,utilisation_inr\nIssuer,1000,10\n"
    meta = DocumentMeta(file_name="exposure_summary.csv", doc_type=DocumentType.EXPOSURE_SUMMARY,
                        confidentiality=Confidentiality.CONFIDENTIAL, scope=DocumentScope.BANK, simulated=True)
    first = ingest(session, store, csv, meta, uploaded_by="user:analyst", case_id=a.id)
    second = ingest(session, store, csv, meta, uploaded_by="user:analyst", case_id=b.id)
    session.commit()
    assert first.document.id == second.document.id
    assert first.document.scope == DocumentScope.BANK and first.document.simulated is True
    assert first.document.mime_type == "text/csv" and first.document.page_count is None
    assert first.document.storage_path.endswith(".csv")


def test_upload_through_a_staging_key(session, store):
    """Presigned flow: the browser puts the file at an upload key; the service reads it from storage."""
    data = make_pdf()
    store.put("uploads/2026-12-12/abc.pdf", data)
    r = ingest_upload(session, store, "uploads/2026-12-12/abc.pdf", RHP, uploaded_by="user:analyst")
    assert r.created and store.get(r.document.storage_path) == data


def test_document_needs_an_uploader(session, store):
    with pytest.raises(IngestError, match="uploaded_by"):
        ingest(session, store, make_pdf(), RHP, uploaded_by="")


@pytest.mark.parametrize("doc_type", [DocumentType.INVESTMENT_POLICY, DocumentType.EXPOSURE_SUMMARY,
                                      DocumentType.PREVIOUS_NOTE])
def test_a_bank_document_declared_public_is_stored_confidential_and_the_audit_says_so(session, store, doc_type):
    case = new_case(session)
    meta = DocumentMeta(file_name="bank.pdf", doc_type=doc_type, confidentiality=Confidentiality.PUBLIC)
    r = ingest(session, store, make_pdf("Bank file"), meta, uploaded_by="user:analyst", case_id=case.id)
    assert r.document.confidentiality == Confidentiality.CONFIDENTIAL
    [ev] = events(session, "document.ingested")
    assert ev.after_value["confidentiality"] == "Confidential" and "never Public" in ev.after_value[
        "confidentiality_forced"]
    rhp = ingest(session, store, make_pdf("Offer document"), RHP, uploaded_by="user:analyst", case_id=case.id)
    assert rhp.document.confidentiality == Confidentiality.PUBLIC                   # offer documents stay as declared
