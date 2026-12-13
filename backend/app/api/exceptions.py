"""
Exception endpoints: list a case's exceptions (latest version of each) with counts by severity and type,
optionally filtered by status, severity and type.

POST /cases/{id}/exceptions/{exception_id}/resolve is added with the writes (Step 4).

Inputs:   HTTP requests, DB session
Outputs:  { case_id, items: ExceptionRecord[], counts: ExceptionCounts }
Tests:    tests/test_api_read.py (shape, filters, counts); blocking exception cannot be cleared without reason (Step 4)
Design:   docs/design.md §9.2
Status:   in progress (see docs/file-ownership.md)
"""

from fastapi import APIRouter

from app.api import deps
from app.api.case_view import CaseReader, exception_counts
from app.api.record_views import RecordContext, exception_record
from app.api.serializers import CaseContext, actor_display, latest_versions, users_by_id
from app.models.enums import Severity
from app.models.exception import ExceptionRecord

router = APIRouter()
_SEVERITY = {s.value: i for i, s in enumerate(Severity)}          # Critical first


@router.get("/cases/{case_id}/exceptions")
def list_exceptions(case: CaseReader, db: deps.DB, status: str | None = None, severity: str | None = None,
                    type: str | None = None) -> dict:  # noqa: A002  (contract parameter name)
    excs = latest_versions(db, ExceptionRecord, case.id)
    users = users_by_id(db)
    rc = RecordContext(CaseContext(db, case.id))
    shown = [e for e in excs if (status is None or e.status.value == status)
             and (severity is None or e.severity.value == severity) and (type is None or e.type.value == type)]
    shown.sort(key=lambda e: (e.status.value != "Open", _SEVERITY[e.severity.value], e.created_at))
    return {"case_id": str(case.id),
            "items": [exception_record(e, rc, lambda a: actor_display(a, users)[0]) for e in shown],
            "counts": exception_counts(excs)}
