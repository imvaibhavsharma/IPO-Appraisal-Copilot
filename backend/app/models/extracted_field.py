"""
Extracted Field Record (required record): the resolved value of one field for one basis and period, with
unit, period, source file, page/section, confidence and validation status (problem statement §5).
Availability and validation are separate columns: "missing" and "conflicting" are different questions.
Append-only: a correction is a new version of the same record_id; the original stays.

Inputs:   -
Outputs:  SQLAlchemy model `ExtractedField`
Tests:    tests/test_models.py (append-only, versioning, optimistic lock, exact Decimals)
Design:   docs/design.md §5.1
Status:   done (see docs/file-ownership.md)
"""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, PeriodMixin, SourceRefMixin, TypedValueMixin, VersionedRecordMixin, enum_column
from app.models.enums import Availability, Confidence, ReportingBasis, ValidationBasis, ValidationStatus


class ExtractedField(VersionedRecordMixin, TypedValueMixin, PeriodMixin, SourceRefMixin, Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(120), index=True)
    unit: Mapped[str | None] = mapped_column(String(40))                # base unit: INR, shares, ratio, INR_per_share
    unit_as_printed: Mapped[str | None] = mapped_column(String(40))
    confidence: Mapped[Confidence | None] = enum_column(Confidence, nullable=True)   # None when not available
    validation_status: Mapped[ValidationStatus] = enum_column(ValidationStatus, default=ValidationStatus.EXTRACTED)
    reporting_basis: Mapped[ReportingBasis] = enum_column(ReportingBasis)
    availability: Mapped[Availability] = enum_column(Availability)
    chosen_candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("field_candidates.id"))
    validation_basis: Mapped[ValidationBasis | None] = enum_column(ValidationBasis, nullable=True)
    # A Conflict has no value and no chosen candidate; the top-ranked candidate is suggested for the reviewer.
    suggested_candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("field_candidates.id"))
    # Candidates not used, kept for the DRHP-to-RHP changes view: [{"candidate_id", "kind", "reason"}]
    left_out: Mapped[list[Any] | None]
    note: Mapped[str | None]                                            # e.g. why Not applicable (rule ID)
