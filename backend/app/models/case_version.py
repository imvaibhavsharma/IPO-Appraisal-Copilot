"""
Case Version: frozen manifest of every record ID + version used, and its hash. Outputs are built from one
Case Version only and stamped with its manifest hash (design §1 principle 10). The manifest is frozen;
only the approval status moves.

Inputs:   -
Outputs:  SQLAlchemy model `CaseVersion`
Tests:    tests/test_models.py (manifest frozen, approval status can change)
Design:   docs/design.md §4.9, §5.6
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedMixin, IdMixin, enum_column
from app.models.enums import ApprovalStatus


class CaseVersion(IdMixin, CreatedMixin, Base):
    __tablename__ = "case_versions"
    __table_args__ = (UniqueConstraint("case_id", "version_number"),)
    __immutable_columns__ = ("case_id", "version_number", "manifest", "manifest_hash", "created_at")

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    version_number: Mapped[int]
    manifest: Mapped[dict[str, Any]]                  # {"extracted_fields": [[record_id, version], ...], ...}
    manifest_hash: Mapped[str] = mapped_column(String(64))
    approval_status: Mapped[ApprovalStatus] = enum_column(ApprovalStatus, default=ApprovalStatus.DRAFT)
    approved_by: Mapped[str | None] = mapped_column(String(80))
    approved_at: Mapped[datetime | None]
