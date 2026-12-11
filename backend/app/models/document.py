"""
Document: one file, identified by its SHA-256 checksum (never its name). Type, scope (case or bank),
confidentiality, "replaces" link for declared new versions. CaseDocument links a document to the cases
that use it, so a bank-level file (policy, exposure) is stored once and an identical upload is linked,
not reprocessed.

Inputs:   -
Outputs:  SQLAlchemy models `Document`, `CaseDocument`
Tests:    tests/test_models.py (same checksum twice is refused)
Design:   docs/design.md §4.1, §5.6, §15 (identity by checksum)
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import date, datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, enum_column, utcnow
from app.models.enums import Confidentiality, DocumentScope, DocumentType


class Document(IdMixin, Base):
    __tablename__ = "documents"
    __immutable_columns__ = ("checksum", "storage_path", "doc_type", "ingested_at")

    file_name: Mapped[str] = mapped_column(String(255))
    doc_type: Mapped[DocumentType] = enum_column(DocumentType)
    scope: Mapped[DocumentScope] = enum_column(DocumentScope, default=DocumentScope.CASE)
    version_label: Mapped[str | None] = mapped_column(String(80))       # "version or date" as declared
    document_date: Mapped[date | None]
    replaces_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    source_owner: Mapped[str | None] = mapped_column(String(120))
    confidentiality: Mapped[Confidentiality] = enum_column(Confidentiality)
    checksum: Mapped[str] = mapped_column(String(64), unique=True)       # SHA-256 hex: the identity
    mime_type: Mapped[str | None] = mapped_column(String(80))           # sniffed from content, not extension
    size_bytes: Mapped[int | None]
    storage_path: Mapped[str] = mapped_column(String(500))
    page_count: Mapped[int | None]
    ocr_flag: Mapped[bool] = mapped_column(default=False)
    simulated: Mapped[bool] = mapped_column(default=False)              # outputs using it say "Simulated data"
    ingested_at: Mapped[datetime] = mapped_column(default=utcnow)
    uploaded_by: Mapped[str] = mapped_column(String(80))


class CaseDocument(Base):
    __tablename__ = "case_documents"

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    linked_at: Mapped[datetime] = mapped_column(default=utcnow)
    linked_by: Mapped[str] = mapped_column(String(80))
