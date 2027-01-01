"""
Field Candidate: one value for one field from one source and method (parser, vision, OCR, text), with page
and bounding box. Candidates are never changed (append-only); the Extracted Field Record points to the one
it resolved to, which is how a conflict is shown instead of hidden. `dedupe_key` makes extraction jobs
idempotent: re-running a job cannot insert the same candidate twice.

Inputs:   -
Outputs:  SQLAlchemy model `FieldCandidate`
Tests:    tests/test_models.py
Design:   docs/design.md §4.4, §5 (intro), §5.6, §13.3 (duplicate delivery)
Status:   done (see docs/file-ownership.md)
"""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedMixin, IdMixin, PeriodMixin, SourceRefMixin, TypedValueMixin, enum_column
from app.models.enums import ExtractionMethod, ReportingBasis


class FieldCandidate(IdMixin, CreatedMixin, TypedValueMixin, PeriodMixin, SourceRefMixin, Base):
    __tablename__ = "field_candidates"
    __append_only__ = True

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(120), index=True)    # key from catalogue/fields.yaml
    reporting_basis: Mapped[ReportingBasis] = enum_column(ReportingBasis)
    raw_text: Mapped[str | None]                                        # exactly as printed
    unit_as_printed: Mapped[str | None] = mapped_column(String(40))     # e.g. "₹ million"
    base_unit: Mapped[str | None] = mapped_column(String(40))           # after normalisation: INR, shares, ratio
    table_header_path: Mapped[list[Any] | None]                         # ["Restated ...", "FY25"]
    note: Mapped[str | None]                       # what a reviewer must know: "added up: ...", "printed as ..."
    method: Mapped[ExtractionMethod] = enum_column(ExtractionMethod)
    model_id: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    code_version: Mapped[str | None] = mapped_column(String(40))
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
