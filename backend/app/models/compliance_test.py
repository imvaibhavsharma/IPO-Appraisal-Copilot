"""
Compliance Test Record (required record): rule, policy clause, threshold, actual value per price basis,
status (Pass, Fail, Conditional, Manual review) and reviewer note (problem statement §5). A failed rule with
an approved deviation stays Fail; the deviation reference is shown beside it. Append-only.

Inputs:   -
Outputs:  SQLAlchemy model `ComplianceTest`
Tests:    tests/test_models.py (status stored as design wording, e.g. "Manual review")
Design:   docs/design.md §4.8, §5.3, §8
Status:   done (see docs/file-ownership.md)
"""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, VersionedRecordMixin, enum_column
from app.models.enums import ReportingBasis, RuleStatus


class ComplianceTest(VersionedRecordMixin, Base):
    __tablename__ = "compliance_tests"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(20), index=True)        # R1..R7, limits
    rule_description: Mapped[str]
    policy_clause: Mapped[str] = mapped_column(String(200))
    policy_version: Mapped[str] = mapped_column(String(40))
    threshold: Mapped[dict[str, Any]]                                   # {"operator", "value", "unit"}
    actual_value: Mapped[dict[str, Any]]                                # {"Lower band": {value, metric ref}, ...}
    status: Mapped[RuleStatus] = enum_column(RuleStatus)
    status_reason: Mapped[str | None]
    reviewer_note: Mapped[str | None]                                   # required on override or deviation
    inputs_used: Mapped[list[Any]] = mapped_column(default=list)
    reporting_basis: Mapped[ReportingBasis] = enum_column(ReportingBasis)
    rules_version: Mapped[str] = mapped_column(String(40))
    deviation_reference: Mapped[str | None] = mapped_column(String(120))
    deviation_approved_by: Mapped[str | None] = mapped_column(String(80))
