"""
Audit endpoints: a case's audit events (seq order, cursor paging, filters), hash-chain verification, and the
audit log export with the problem statement's columns. Which events are a case's, and the export's rows, are defined in
s8_generate/audit_export.py.

The chain is one chain across all cases (core/audit_chain.py), so /verify checks every stored event: an edit or
deletion anywhere breaks it and is reported with the first bad seq.

Figures from documents above the user's clearance are masked in the list and the export (audit_masking.py).

Inputs:   HTTP requests, DB session
Outputs:  { case_id, items: AuditEvent[], next_cursor }; { case_id, ok, events_checked, first_bad_seq }; CSV
Tests:    tests/test_api_read.py (export columns match the problem statement; tampering detected)
Design:   docs/design.md §5.5, §10.2
Status:   in progress (see docs/file-ownership.md)
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api import deps
from app.api.audit_masking import AuditMask
from app.api.case_view import CaseReader
from app.api.serializers import CaseContext, actor_display, audit_event, paginate, users_by_id
from app.core.audit_chain import verify_stored_chain
from app.models.audit_event import AuditEvent
from app.pipeline.s8_generate import audit_export

router = APIRouter()


def _events(db: deps.DB, case_id, record_type: str | None, actor: str | None, users) -> list[AuditEvent]:
    rows = [e for e in audit_export.case_events(db, case_id) if not record_type or e.record_type == record_type]
    if actor:      # the stored actor ("user:<id>", "system:s5_validate") or the name shown for it
        rows = [e for e in rows if actor in (e.actor, actor_display(e.actor, users)[0])]
    return rows


@router.get("/cases/{case_id}/audit-events")
def list_events(case: CaseReader, db: deps.DB, user: deps.CurrentUser, cursor: str | None = None,
                limit: Annotated[int, Query(ge=1, le=500)] = 50, record_type: str | None = None,
                actor: str | None = None) -> dict:
    users = users_by_id(db)
    page, nxt = paginate(_events(db, case.id, record_type, actor, users), cursor, limit)
    ctx = CaseContext(db, case.id)
    shown = AuditMask(ctx, user)
    return {"case_id": str(case.id), "items": [{**audit_event(e, ctx, users), **shown(e)} for e in page],
            "next_cursor": nxt}


@router.get("/cases/{case_id}/audit-events/verify")
def verify(case: CaseReader, db: deps.DB) -> dict:
    ok, bad = verify_stored_chain(db)
    checked = db.scalar(select(func.count()).select_from(AuditEvent))
    return {"case_id": str(case.id), "ok": ok, "events_checked": checked, "first_bad_seq": bad}


@router.get("/cases/{case_id}/audit-events/export")
def export(case: CaseReader, db: deps.DB, user: deps.CurrentUser,
           format: Literal["csv"] = "csv") -> Response:  # noqa: A002
    ctx = CaseContext(db, case.id)
    shown, names = AuditMask(ctx, user), audit_export.names_of(db)
    body = audit_export.to_csv(audit_export.row(e, ctx.document, names, shown)
                               for e in audit_export.case_events(db, case.id))
    name = f"audit-trail-{case.id}.csv"
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
