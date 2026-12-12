"""
Calculated Metric Record (required record): metric, unrounded result or NM, formula (and its Excel formula),
inputs with their versions, period, unit and exception status (problem statement §5). One row per
metric x reporting basis x price basis x period. Append-only.

Inputs:   -
Outputs:  SQLAlchemy model `CalculatedMetric`
Tests:    tests/test_models.py
Design:   docs/design.md §4.7, §5.2
Status:   done (see docs/file-ownership.md)
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, PeriodMixin, VersionedRecordMixin, enum_column
from app.models.enums import MetricExceptionStatus, PriceBasis, ReportingBasis


class CalculatedMetric(VersionedRecordMixin, PeriodMixin, Base):
    __tablename__ = "calculated_metrics"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), index=True)
    metric: Mapped[str] = mapped_column(String(120), index=True)        # key from catalogue/calculations.yaml
    result: Mapped[Decimal | None]                                      # unrounded; None when NM or unsupported
    is_nm: Mapped[bool] = mapped_column(default=False)                  # "not meaningful"
    formula: Mapped[str]
    excel_formula: Mapped[str | None]
    inputs: Mapped[list[Any]] = mapped_column(default=list)             # [{"kind","record_id","version"}]
    unit: Mapped[str] = mapped_column(String(40))                       # INR, shares, ratio, x, days
    exception_status: Mapped[MetricExceptionStatus] = enum_column(MetricExceptionStatus,
                                                                  default=MetricExceptionStatus.NONE)
    reporting_basis: Mapped[ReportingBasis] = enum_column(ReportingBasis)
    price_basis: Mapped[PriceBasis] = enum_column(PriceBasis, default=PriceBasis.NONE)
    calc_code_version: Mapped[str] = mapped_column(String(40))
    note: Mapped[str | None]                                            # e.g. why a growth is Non-comparable
