"""
Page: one page of a document. PDF page index and printed page label (citations show the label), section,
text-layer or OCR, rotation and size, and the storage key of its word boxes.

Inputs:   -
Outputs:  SQLAlchemy model `Page`
Tests:    tests/test_models.py (foreign key to documents enforced)
Design:   docs/design.md §4.2, §4.3, §15 (citation uses the printed label)
Status:   done (see docs/file-ownership.md)
"""

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, enum_column
from app.models.enums import ClassificationMethod


class Page(IdMixin, Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("document_id", "page_index"),)

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    page_index: Mapped[int]                                       # 0-based PDF index
    printed_label: Mapped[str | None] = mapped_column(String(32))  # e.g. "308", "xii"
    section: Mapped[str | None] = mapped_column(String(80))        # from catalogue/sections.yaml
    section_method: Mapped[ClassificationMethod] = enum_column(ClassificationMethod,
                                                               default=ClassificationMethod.NONE)
    has_text_layer: Mapped[bool] = mapped_column(default=True)
    ocr_engine: Mapped[str | None] = mapped_column(String(40))     # textract | tesseract | vision
    language: Mapped[str | None] = mapped_column(String(8))        # en | hi
    rotation: Mapped[int] = mapped_column(default=0)
    width: Mapped[int | None]
    height: Mapped[int | None]
    words_storage_key: Mapped[str | None] = mapped_column(String(500))   # JSON of words with boxes
