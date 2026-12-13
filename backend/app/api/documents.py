"""
Document endpoints: list a case's documents, read one, download the file (Range requests for react-pdf), read a
page's metadata, and render a page image on demand (cached in storage, design §4.2).

Access (design §10.1): a document is readable when it is linked to a case the user may read. Confidential
documents are listed for everyone who may read the case, but their file, pages and images need clearance, and
every such access is an audit event.

POST /cases/{id}/documents (upload through ingest) is added with the pipeline jobs (Step 3).

Inputs:   HTTP requests, DB session, storage
Outputs:  JSON (Document, Page), application/pdf bytes, image/png
Tests:    tests/test_api_read.py (listing, Range, clearance + log, page image cached)
Design:   docs/design.md §4.1, §4.2, §10.1
Status:   in progress (see docs/file-ownership.md)
"""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import Response
from sqlalchemy import select

from app.api import deps, serializers
from app.api.case_view import CaseReader, can_read_case
from app.api.errors import ApiError, forbidden, not_found
from app.core.storage import Storage
from app.models.case import Case
from app.models.document import CaseDocument, Document
from app.models.enums import Confidentiality
from app.models.page import Page
from app.models.snapshot import Snapshot
from app.models.user import User

router = APIRouter()
StorageDep = Annotated[Storage, Depends(deps.get_storage)]
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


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
