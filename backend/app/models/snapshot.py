"""
Snapshot: an approved, time-stamped capture of public market data (NSE/BSE, aggregators) for a case.
Two timestamps: data as-of (published) and retrieved at (captured). Stale and post-decision flags are set
against the case's appraisal as-of time by s5_validate/snapshots.py.

Inputs:   -
Outputs:  SQLAlchemy model `Snapshot`
Tests:    tests/test_models.py
Design:   docs/design.md §3 (public inputs), §5.6, §16.5
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin


class Snapshot(IdMixin, Base):
    __tablename__ = "snapshots"
    __table_args__ = (UniqueConstraint("case_id", "document_id"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    source_name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str | None] = mapped_column(String(1000))
    data_as_of: Mapped[datetime | None]                  # None = no visible data timestamp (unknown)
    retrieved_at: Mapped[datetime]
    captured_by: Mapped[str] = mapped_column(String(80))
    approved_source: Mapped[bool] = mapped_column(default=True)   # unapproved sources are excluded
    stale: Mapped[bool] = mapped_column(default=False)
    post_decision: Mapped[bool] = mapped_column(default=False)    # published after appraisal as-of: excluded
