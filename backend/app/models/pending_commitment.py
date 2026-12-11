"""
Pending Commitment: an amount approved for another open IPO that is not yet in the exposure snapshot.
Headroom subtracts these, so two IPOs in the same week cannot both use the same headroom. Status changes
(approved, bid placed, allotted, released) are recorded as Audit Events.

Inputs:   -
Outputs:  SQLAlchemy model `PendingCommitment`
Tests:    tests/test_models.py
Design:   docs/design.md §4.8, §5.6, §8.1
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedMixin, IdMixin, enum_column
from app.models.enums import CommitmentStatus


class PendingCommitment(IdMixin, CreatedMixin, Base):
    __tablename__ = "pending_commitments"

    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"), index=True)  # the other IPO's case
    issuer: Mapped[str] = mapped_column(String(200))
    group_name: Mapped[str | None] = mapped_column(String(200))
    industry: Mapped[str | None] = mapped_column(String(120))
    amount: Mapped[Decimal]                                   # INR
    status: Mapped[CommitmentStatus] = enum_column(CommitmentStatus, default=CommitmentStatus.APPROVED)
    as_of: Mapped[datetime]
    simulated: Mapped[bool] = mapped_column(default=False)
