"""
Document endpoints: list a case's documents, read one, download the file (Range requests for react-pdf), read a
page's metadata, and render a page image on demand (cached in storage, design §4.2).

Access (design §10.1): a document is readable when it is linked to a case the user may read. Confidential
documents are listed for everyone who may read the case, but their file, pages and images need clearance, and
every such access is an audit event.

Upload (POST /cases/{id}/documents, Analyst): the file goes through ingest (safety check, SHA-256 identity, stored
once, linked to the case, audited). A file already stored returns 200 with "duplicate": true. Policy extracts and
exposure summaries are bank-scope documents (design §4.1). An approved snapshot also records its two timestamps
(data as-of, retrieved at); its stale and post-decision flags are set later by s5_validate, not here.

Inputs:   HTTP requests, DB session, storage
Outputs:  JSON (Document, Page), application/pdf bytes, image/png
Tests:    tests/test_api_read.py (listing, Range, clearance + log, page image cached);
          tests/test_api_jobs.py (upload, duplicate, rejected file, snapshot timestamps)
Design:   docs/design.md §4.1, §4.2, §10.1
Status:   in progress (see docs/file-ownership.md)
"""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from app.api import deps, serializers
from app.api.case_view import CaseReader, can_read_case
from app.api.errors import ApiError, bad_request, forbidden, not_found, validation_error
from app.core.audit_chain import append_event
from app.core.storage import Storage
from app.models.case import Case
from app.models.document import CaseDocument, Document
from app.models.enums import Confidentiality, DocumentScope, DocumentType, Role
from app.models.page import Page
from app.models.snapshot import Snapshot
from app.models.user import User
from app.pipeline.s1_ingest.service import DocumentMeta, IngestError, IngestRejected, ingest

router = APIRouter()
StorageDep = Annotated[Storage, Depends(deps.get_storage)]
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
Analyst = Annotated[User, Depends(deps.require_role(Role.ANALYST))]
BANK_DOCUMENTS = {DocumentType.INVESTMENT_POLICY, DocumentType.EXPOSURE_SUMMARY}   # stored once at bank level


# --- access ----------------------------------------------------------------------------------------------------
def readable_document(db: deps.DB, user: deps.CurrentUser, document_id: str) -> Document:
    """The document, if it is linked to a case this user may read (404 unknown, 403 otherwise)."""
    try:
        doc = db.get(Document, uuid.UUID(document_id))
    except ValueError:
        doc = None
    if doc is None:
        raise not_found("Document", document_id)
    cases = db.scalars(select(Case).join(CaseDocument, CaseDocument.case_id == Case.id)
                       .where(CaseDocument.document_id == doc.id))
    if not any(can_read_case(user, c) for c in cases):
        raise forbidden("No case you can read uses this document")
    return doc


DocReader = Annotated[Document, Depends(readable_document)]


def _open_content(db: deps.DB, user: User, doc: Document, what: str) -> None:
    """Clearance for a document's content; a Confidential read is logged (design §10.1)."""
    deps.ensure_cleared(user, doc.confidentiality)
    if doc.confidentiality == Confidentiality.CONFIDENTIAL:
        deps.log_confidential_access(db, user, record_type="document", record_id=doc.id, what=what)


# --- serialisation ---------------------------------------------------------------------------------------------
def _document_json(db: deps.DB, doc: Document, case_id: uuid.UUID | None) -> dict:
    snap = None
    if case_id is not None:
        snap = db.scalars(select(Snapshot).where(Snapshot.case_id == case_id, Snapshot.document_id == doc.id)).first()
    ocr = list(db.scalars(select(Page.page_index).where(Page.document_id == doc.id, Page.ocr_engine.is_not(None))
                          .order_by(Page.page_index)))
    return serializers.document(doc, snapshot=snap, ocr_page_indexes=ocr)


# --- endpoints -------------------------------------------------------------------------------------------------
@router.get("/cases/{case_id}/documents")
def list_documents(case: CaseReader, db: deps.DB, cursor: str | None = None,
                   limit: Annotated[int, Query(ge=1, le=200)] = 100) -> dict:
    docs = list(db.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                           .where(CaseDocument.case_id == case.id).order_by(Document.ingested_at, Document.file_name)))
    page, nxt = serializers.paginate(docs, cursor, limit)
    return {"items": [_document_json(db, d, case.id) for d in page], "next_cursor": nxt}


def _aware(v: datetime | None, name: str) -> datetime | None:
    if v is not None and v.tzinfo is None:
        raise validation_error(f"{name} needs a time zone (for example 2026-10-13T18:00:00+05:30)", field=name)
    return v.astimezone(UTC) if v is not None else None


@router.post("/cases/{case_id}/documents", status_code=201)
def upload_document(case_id: str, user: Analyst, db: deps.DB, storage: StorageDep,
                    file: Annotated[UploadFile, File()],
                    doc_type: Annotated[DocumentType, Form()],
                    source_owner: Annotated[str, Form(min_length=1)],
                    confidentiality: Annotated[Confidentiality, Form()],
                    version_or_date: Annotated[str | None, Form()] = None,
                    replaces: Annotated[uuid.UUID | None, Form()] = None,
                    data_as_of: Annotated[datetime | None, Form()] = None,
                    retrieved_at: Annotated[datetime | None, Form()] = None,
                    url: Annotated[str | None, Form()] = None,
                    simulated: Annotated[bool, Form()] = False) -> JSONResponse:
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    snapshot = doc_type == DocumentType.APPROVED_SNAPSHOT
    data_as_of, retrieved_at = _aware(data_as_of, "data_as_of"), _aware(retrieved_at, "retrieved_at")
    if snapshot and retrieved_at is None:
        raise validation_error("An approved snapshot needs retrieved_at (when it was captured)", field="retrieved_at")
    if not snapshot and (data_as_of or retrieved_at or url):
        raise validation_error("data_as_of, retrieved_at and url are for approved snapshots only", field="doc_type")
    if replaces is not None and db.get(CaseDocument, (case.id, replaces)) is None:
        raise bad_request("replaces must name a document of this case", replaces=str(replaces))
    version_or_date = (version_or_date or "").strip() or None
    try:
        document_date = date.fromisoformat(version_or_date) if version_or_date else None
    except ValueError:
        document_date = None                          # a version label, not a date
    meta = DocumentMeta(file_name=file.filename or "upload", doc_type=doc_type, confidentiality=confidentiality,
                        scope=DocumentScope.BANK if doc_type in BANK_DOCUMENTS else DocumentScope.CASE,
                        version_label=version_or_date, document_date=document_date,
                        source_owner=source_owner.strip(), replaces_id=replaces, simulated=simulated)
    actor = deps.actor_of(user)
    try:
        result = ingest(db, storage, file.file.read(), meta, uploaded_by=actor, case_id=case.id)
    except IngestRejected as e:
        db.commit()                                   # the rejection is an audit event
        raise validation_error(f"File rejected: {e}", field="file") from None
    except IngestError as e:
        db.rollback()
        raise bad_request(str(e)) from None
    doc = result.document
    if snapshot and db.scalars(select(Snapshot).where(Snapshot.case_id == case.id,
                                                      Snapshot.document_id == doc.id)).first() is None:
        snap = Snapshot(case_id=case.id, document_id=doc.id, source_name=source_owner.strip(), url=url,
                        data_as_of=data_as_of, retrieved_at=retrieved_at, captured_by=actor)
        db.add(snap)
        db.flush()
        append_event(db, actor=actor, action="snapshot.registered", record_type="snapshot", record_id=snap.id,
                     case_id=case.id, source_document_id=doc.id,
                     after_value={"source_name": snap.source_name, "url": url, "data_as_of": serializers.iso(data_as_of),
                                  "retrieved_at": serializers.iso(retrieved_at)})
    db.commit()
    body = {**_document_json(db, doc, case.id), "duplicate": not result.created}
    return JSONResponse(body, status_code=201 if result.created else 200)


@router.get("/documents/{document_id}")
def get_document(doc: DocReader, db: deps.DB) -> dict:
    link = db.scalars(select(CaseDocument.case_id).where(CaseDocument.document_id == doc.id)).first()
    return _document_json(db, doc, link)


@router.get("/documents/{document_id}/file")
def get_file(doc: DocReader, db: deps.DB, user: deps.CurrentUser, storage: StorageDep,
             range_: Annotated[str | None, Header(alias="Range")] = None) -> Response:
    _open_content(db, user, doc, "file")
    data = storage.get(doc.storage_path)
    return bytes_response(data, doc.mime_type or "application/pdf", range_, doc.file_name)


@router.get("/documents/{document_id}/pages/{page_index}")
def get_page(doc: DocReader, page_index: int, db: deps.DB, user: deps.CurrentUser) -> dict:
    _open_content(db, user, doc, "page")
    return serializers.page(_page(db, doc, page_index))


@router.get("/documents/{document_id}/pages/{page_index}/image")
def get_page_image(doc: DocReader, page_index: int, db: deps.DB, user: deps.CurrentUser, storage: StorageDep,
                   dpi: Annotated[int, Query(ge=36, le=200)] = 110) -> Response:
    _open_content(db, user, doc, "page_image")
    if doc.page_count is not None and not 0 <= page_index < doc.page_count:
        raise not_found("Page", f"{doc.id}:{page_index}")
    key = f"page-images/{doc.checksum}/{page_index}-{dpi}dpi.png"
    if storage.exists(key):
        png = storage.get(key)
    else:
        png = render_page(storage.get(doc.storage_path), page_index, dpi)
        storage.put(key, png)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


# --- helpers ---------------------------------------------------------------------------------------------------
def _page(db: deps.DB, doc: Document, page_index: int) -> Page:
    p = db.scalars(select(Page).where(Page.document_id == doc.id, Page.page_index == page_index)).first()
    if p is None:
        raise not_found("Page", f"{doc.id}:{page_index}")
    return p


def render_page(pdf: bytes, page_index: int, dpi: int) -> bytes:
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        if not 0 <= page_index < d.page_count:
            raise not_found("Page", page_index)
        return d[page_index].get_pixmap(dpi=dpi).tobytes("png")


def bytes_response(data: bytes, media_type: str, range_header: str | None, file_name: str) -> Response:
    """The whole file (200) or one byte range (206); a range past the end is 416."""
    size = len(data)
    headers = {"Accept-Ranges": "bytes", "Content-Disposition": f'inline; filename="{_safe(file_name)}"'}
    m = _RANGE.match(range_header.strip()) if range_header else None
    if m is None or (not m.group(1) and not m.group(2)):
        return Response(data, media_type=media_type, headers=headers)
    if m.group(1):
        start = int(m.group(1))
        end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    else:                                       # bytes=-N: the last N bytes
        start, end = max(size - int(m.group(2)), 0), size - 1
    if start >= size or start > end:
        raise ApiError(416, "bad_request", "Requested range not satisfiable", {"size": size},
                       headers={"Content-Range": f"bytes */{size}"})
    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(data[start:end + 1], status_code=206, media_type=media_type, headers=headers)


def _safe(name: str) -> str:
    """File names in a header: ASCII only, no quotes (design §16.6: display name unchanged elsewhere)."""
    return re.sub(r'[^A-Za-z0-9._ -]', "_", name)
