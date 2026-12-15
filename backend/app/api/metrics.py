"""
Metric endpoint: the latest Calculated Metric Records of a case on one reporting basis, optionally one metric or
one price basis. Price-dependent metrics come once per band. Results are unrounded strings; display_value is the
formatted figure.

Inputs:   HTTP requests, DB session
Outputs:  { case_id, items: CalculatedMetric[] }
Tests:    tests/test_api_read.py
Design:   docs/api-contract.md (Metrics), docs/design.md §4.7, §5.2
Status:   in progress (see docs/file-ownership.md)
"""

from typing import Literal

from fastapi import APIRouter

from app.api import deps
from app.api.case_view import CaseReader
from app.api.record_views import RecordContext, calculated_metric
from app.api.serializers import CaseContext
from app.models.enums import PriceBasis, ReportingBasis

router = APIRouter()


@router.get("/cases/{case_id}/metrics")
def list_metrics(case: CaseReader, db: deps.DB, user: deps.CurrentUser,
                 basis: Literal["Consolidated", "Standalone"] = "Consolidated",
                 metric: str | None = None,
                 price_basis: Literal["Lower band", "Upper band", "None"] | None = None) -> dict:
    rc = RecordContext(CaseContext(db, case.id), user)
    wanted = {ReportingBasis(basis), ReportingBasis.NOT_APPLICABLE}
    rows = [m for m in rc.metrics.values() if m.reporting_basis in wanted
            and (metric is None or m.metric == metric)
            and (price_basis is None or m.price_basis == PriceBasis(price_basis))]
    order = {PriceBasis.NONE: 0, PriceBasis.LOWER: 1, PriceBasis.UPPER: 2}
    rows.sort(key=lambda m: (m.metric, m.period_end.isoformat() if m.period_end else "", order[m.price_basis]))
    return {"case_id": str(case.id), "items": [calculated_metric(m, rc) for m in rows]}
