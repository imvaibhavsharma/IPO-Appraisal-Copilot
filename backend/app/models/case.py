"""
Case: one IPO appraisal. Issuer, IPO type, issue type, appraisal as-of time, state, pinned versions.

The appraisal as-of time drives point-in-time correctness (design §1 principle 9): data published after it is
excluded. A case pins the policy, rules and template versions and the exposure snapshot it runs with.
State changes are recorded as Audit Events. The amount tested is the analyst's assumption for testing headroom
(R5, R6, limits), never a recommendation; setting it is audited by the API, with the reason.

Inputs:   -
Outputs:  SQLAlchemy model `Case`
Tests:    tests/test_models.py (new case starts in Draft; timestamps are timezone-aware UTC)
Design:   docs/design.md §3, §5.6
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedMixin, IdMixin, enum_column, utcnow
from app.models.enums import IpoType, IssueType
from app.pipeline.states import CaseState


class Case(IdMixin, CreatedMixin, Base):
    __tablename__ = "cases"

    issuer_name: Mapped[str] = mapped_column(String(200))
    ipo_type: Mapped[IpoType] = enum_column(IpoType)
    issue_type: Mapped[IssueType | None] = enum_column(IssueType, nullable=True)   # set from the RHP
    appraisal_as_of: Mapped[datetime | None]          # required before extraction (API enforces)
    state: Mapped[CaseState] = enum_column(CaseState, default=CaseState.DRAFT)

    policy_version: Mapped[str | None] = mapped_column(String(40))
    rules_version: Mapped[str | None] = mapped_column(String(40))
    template_version: Mapped[str | None] = mapped_column(String(40))
    exposure_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    amount_tested: Mapped[Decimal | None]              # INR; the analyst's assumption, not a recommendation

    key_dates: Mapped[dict[str, Any]] = mapped_column(default=dict)   # anchor, bid open/close, allotment, listing
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
