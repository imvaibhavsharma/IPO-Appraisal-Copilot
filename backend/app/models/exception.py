"""
Exception: type (design §9.2), severity, blocking flag, linked records, status (Open, Resolved, Accepted as
risk), resolution, rationale, resolver and time. Resolving or accepting creates a new version (append-only),
so the open exception stays in history. The class is named ExceptionRecord to avoid shadowing Python's
Exception.

Inputs:   -
Outputs:  SQLAlchemy model `ExceptionRecord`
Tests:    tests/test_models.py
Design:   docs/design.md §5.6, §9.2
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, VersionedRecordMixin, enum_column
from app.models.enums import ExceptionStatus, ExceptionType, Severity


class ExceptionRecord(VersionedRecordMixin, Base):
    __tablename__ = "exceptions"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    type: Mapped[ExceptionType] = enum_column(ExceptionType)
    severity: Mapped[Severity] = enum_column(Severity)
    blocking: Mapped[bool] = mapped_column(default=False)
    clear_before_final: Mapped[bool] = mapped_column(default=False)    # must be resolved before outputs leave Draft
    linked_records: Mapped[list[Any]] = mapped_column(default=list)    # [{"record_type", "record_id", "version"}]
    description: Mapped[str]
    status: Mapped[ExceptionStatus] = enum_column(ExceptionStatus, default=ExceptionStatus.OPEN)
    resolution: Mapped[dict[str, Any] | None]                          # selected value, source, candidate ID
    rationale: Mapped[str | None]                                      # required to resolve or accept
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None]
