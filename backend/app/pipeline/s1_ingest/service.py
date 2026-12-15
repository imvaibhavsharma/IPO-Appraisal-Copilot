"""
Registers uploaded files: checksum, metadata, scope, confidentiality; links duplicates.

  1. File safety check (file_safety.check_file). A rejection is audited (with the checksum and file name) and
     raises IngestRejected; nothing is stored.
  2. Identity is the SHA-256 checksum, never the file name. A checksum already stored is not stored or
     processed again: it is linked to the case if it is not yet, and the attempt is audited.
  3. New file: stored write-once under a content-addressed key (documents/<sha[:2]>/<sha>.<ext>), Document row
     created with the analyst's metadata, linked to the case, audited as document.ingested.
  4. A new version is declared by the analyst (replaces_id), never inferred from a file name; it must replace
     a document of the same type. The old version stays.
Bank-level documents (policy extract, exposure summary) use scope "bank": stored once and linked to each case
that uses it. The bank's own document types (investment policy, exposure summary, previous IC notes) are never
Public: declared Public, they are stored as Confidential and the audit event says so, so no hosted model (Public
documents only, llm/router.py) can ever receive them. Whether a document is dated after the appraisal as-of time
is decided later (s5 snapshots), not here.

Inputs:   file bytes (API upload) or a storage key (presigned upload) + analyst-entered metadata
Outputs:  IngestResult (Document row, created/linked flags, pages needing OCR) + audit event
Tests:    tests/test_ingest.py: same checksum twice → one Document
Design:   docs/design.md §4.1
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage, document_key
from app.models.document import CaseDocument, Document
from app.models.enums import Confidentiality, DocumentScope, DocumentType
from app.pipeline.s1_ingest.file_safety import check_file

ACTOR = "system:s1_ingest"


class IngestError(ValueError):
    """The request is invalid (bad metadata or version link)."""


class IngestRejected(IngestError):
    """The file failed the safety check."""


@dataclass(frozen=True)
class DocumentMeta:
    """What the analyst enters with an upload (design §4.1)."""
    file_name: str
    doc_type: DocumentType
    confidentiality: Confidentiality
    scope: DocumentScope = DocumentScope.CASE
    version_label: str | None = None             # "version or date" as declared
    document_date: date | None = None
    source_owner: str | None = None
    replaces_id: uuid.UUID | None = None         # declared new version of this document
    simulated: bool = False                       # outputs using it are labelled "Simulated data"


@dataclass(frozen=True)
class IngestResult:
    document: Document
    created: bool                                 # a new Document row was stored
    linked: bool                                  # a new case link was made
    pages_needing_ocr: int = 0


NEVER_PUBLIC = frozenset({DocumentType.INVESTMENT_POLICY, DocumentType.EXPOSURE_SUMMARY, DocumentType.PREVIOUS_NOTE})


def _link(session: Session, case_id: uuid.UUID | None, doc: Document, by: str) -> bool:
    if case_id is None or session.get(CaseDocument, (case_id, doc.id)) is not None:
        return False
    session.add(CaseDocument(case_id=case_id, document_id=doc.id, linked_by=by))
    session.flush()
    return True


def _metadata(meta: DocumentMeta, checksum: str) -> dict:
    return {"file_name": meta.file_name, "doc_type": meta.doc_type.value, "checksum": checksum,
            "scope": meta.scope.value, "confidentiality": meta.confidentiality.value,
            "version_label": meta.version_label, "simulated": meta.simulated}


def ingest(session: Session, storage: Storage, data: bytes, meta: DocumentMeta, *, uploaded_by: str,
           case_id: uuid.UUID | None = None) -> IngestResult:
    """Register one uploaded file. The caller commits the session."""
    if not uploaded_by:
        raise IngestError("uploaded_by is required: every document records who uploaded it")
    checksum = hashlib.sha256(data).hexdigest()
    forced = meta.doc_type in NEVER_PUBLIC and meta.confidentiality == Confidentiality.PUBLIC
    if forced:
        meta = replace(meta, confidentiality=Confidentiality.CONFIDENTIAL)

    safety = check_file(data, meta.file_name)
    if not safety.ok:
        append_event(session, actor=ACTOR, action="document.rejected", record_type="document", record_id=None,
                     case_id=case_id, reason=safety.reason,
                     after_value={**_metadata(meta, checksum), "uploaded_by": uploaded_by, "size_bytes": len(data)})
        raise IngestRejected(f"{meta.file_name}: {safety.reason}")

    existing = session.scalars(select(Document).where(Document.checksum == checksum)).first()
    if existing is not None:
        linked = _link(session, case_id, existing, uploaded_by)
        append_event(session, actor=ACTOR, action="document.linked" if linked else "document.duplicate",
                     record_type="document", record_id=existing.id, case_id=case_id, source_document_id=existing.id,
                     after_value={**_metadata(meta, checksum), "uploaded_by": uploaded_by},
                     reason="identical file already stored (same SHA-256); not processed again")
        return IngestResult(existing, created=False, linked=linked)

    if meta.replaces_id is not None:
        old = session.get(Document, meta.replaces_id)
        if old is None:
            raise IngestError(f"replaces_id {meta.replaces_id} is an unknown document")
        if old.doc_type != meta.doc_type:
            raise IngestError(f"a new version must replace a document of the same document type "
                              f"({old.doc_type.value} is not {meta.doc_type.value})")

    key = document_key(checksum, safety.mime_type)
    storage.put(key, data)
    pages_needing_ocr = (safety.page_count - safety.pages_with_text) if safety.page_count else 0
    doc = Document(file_name=meta.file_name, doc_type=meta.doc_type, scope=meta.scope,
                   version_label=meta.version_label, document_date=meta.document_date, replaces_id=meta.replaces_id,
                   source_owner=meta.source_owner, confidentiality=meta.confidentiality, checksum=checksum,
                   mime_type=safety.mime_type, size_bytes=len(data), storage_path=key, page_count=safety.page_count,
                   ocr_flag=pages_needing_ocr > 0, simulated=meta.simulated, uploaded_by=uploaded_by)
    session.add(doc)
    session.flush()
    linked = _link(session, case_id, doc, uploaded_by)
    append_event(session, actor=ACTOR, action="document.ingested", record_type="document", record_id=doc.id,
                 version=1, case_id=case_id, source_document_id=doc.id,
                 before_value={"replaces_id": str(meta.replaces_id)} if meta.replaces_id else None,
                 after_value={**_metadata(meta, checksum), "uploaded_by": uploaded_by, "mime_type": safety.mime_type,
                              "size_bytes": len(data), "page_count": safety.page_count,
                              "pages_needing_ocr": pages_needing_ocr, "storage_key": key,
                              "malware_scan": safety.malware_scan,
                              **({"confidentiality_forced": "declared Public; a bank document is never Public: "
                                                            "stored as Confidential"} if forced else {})})
    return IngestResult(doc, created=True, linked=linked, pages_needing_ocr=pages_needing_ocr)


def ingest_upload(session: Session, storage: Storage, upload_key: str, meta: DocumentMeta, *, uploaded_by: str,
                  case_id: uuid.UUID | None = None) -> IngestResult:
    """Presigned flow: the file was put at upload_key by the browser; register it from there."""
    return ingest(session, storage, storage.get(upload_key), meta, uploaded_by=uploaded_by, case_id=case_id)
