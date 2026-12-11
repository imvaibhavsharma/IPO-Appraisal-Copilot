"""
IC Note Section (required record): section name, verified facts, calculated facts, narrative, sources and
reviewer status (problem statement §5). The narrative is generated from a placeholder template (numbers filled
by code); once a reviewer edits it, `locked` is set and regeneration only refreshes its numbers. An approval
stores the record versions it saw; if any changes, the section returns to "Changes since approval".
Append-only.

Inputs:   -
Outputs:  SQLAlchemy model `IcNoteSection`
Tests:    tests/test_models.py
Design:   docs/design.md §4.9, §4.10, §5.4
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, VersionedRecordMixin, enum_column
from app.models.enums import SectionReviewStatus


class IcNoteSection(VersionedRecordMixin, Base):
    __tablename__ = "ic_note_sections"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    case_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("case_versions.id"))
    section_name: Mapped[str] = mapped_column(String(120))              # from catalogue/ic_note_template.yaml
    order: Mapped[int]
    verified_facts: Mapped[list[Any]] = mapped_column(default=list)     # [{"record_id", "version"}] fields
    calculated_facts: Mapped[list[Any]] = mapped_column(default=list)   # [{"record_id", "version"}] metrics
    narrative_template: Mapped[str | None]                              # text with {{placeholder}} IDs
    narrative: Mapped[str] = mapped_column(default="")                  # placeholders resolved by code
    paragraph_tags: Mapped[list[Any]] = mapped_column(default=list)     # Extracted | Calculated | AI narrative
    sources: Mapped[list[Any]] = mapped_column(default=list)            # [{"document_id", "page_label"}]
    reviewer_status: Mapped[SectionReviewStatus] = enum_column(SectionReviewStatus, default=SectionReviewStatus.DRAFT)
    locked: Mapped[bool] = mapped_column(default=False)                 # reviewer-edited narrative
    approved_by: Mapped[str | None] = mapped_column(String(80))
    approved_at: Mapped[datetime | None]
    approved_record_versions: Mapped[list[Any] | None]
