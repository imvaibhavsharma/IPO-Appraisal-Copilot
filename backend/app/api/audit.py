"""
Audit endpoints: a case's audit events (seq order, cursor paging, filters), hash-chain verification, and the
audit log export with the problem statement's columns.

The chain is one chain across all cases (core/audit_chain.py), so /verify checks every stored event: an edit or
deletion anywhere breaks it and is reported with the first bad seq.

Figures from documents above the user's clearance are masked in the list and the export (audit_masking.py).

Inputs:   HTTP requests, DB session
Outputs:  { case_id, items: AuditEvent[], next_cursor }; { case_id, ok, events_checked, first_bad_seq }; CSV
Tests:    tests/test_api_read.py (export columns match the problem statement; tampering detected)
Design:   docs/design.md §5.5, §10.2
Status:   in progress (see docs/file-ownership.md)
"""

import csv
import io
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api import deps
from app.api.audit_masking import AuditMask
from app.api.case_view import CaseReader
from app.api.serializers import CaseContext, actor_display, audit_event, iso, paginate, users_by_id
from app.core.audit_chain import verify_stored_chain
from app.models.audit_event import AuditEvent

router = APIRouter()
# Problem statement, audit log columns (design §5.5).
EXPORT_COLUMNS = ["source file", "page/section", "original value", "revised value", "reviewer", "rationale",
                  "timestamp", "version"]


def _events(db: deps.DB, case_id, record_type: str | None, actor: str | None, users) -> list[AuditEvent]:
    q = select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.seq)
    if record_type:
        q = q.where(AuditEvent.record_type == record_type)
    rows = list(db.scalars(q))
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


def _cell(v) -> str:
    return "" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)


@router.get("/cases/{case_id}/audit-events/export")
def export(case: CaseReader, db: deps.DB, user: deps.CurrentUser,
           format: Literal["csv"] = "csv") -> Response:  # noqa: A002
    users = users_by_id(db)
    ctx = CaseContext(db, case.id)
    shown = AuditMask(ctx, user)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLUMNS)
    for e in _events(db, case.id, None, None, users):
        doc, seen = ctx.document(e.source_document_id), shown(e)
        ref = e.page_ref or {}
        page = ref.get("page_label") or (f"PDF page {ref['page_index'] + 1}" if ref.get("page_index") is not None
                                          else "")
        where = " / ".join(x for x in (page, ref.get("section") or "") if x)
        w.writerow([doc.file_name if doc else "", where, _cell(seen["before"]), _cell(seen["after"]),
                    actor_display(e.actor, users)[0], seen["reason"] or "", iso(e.timestamp),
                    "" if e.version is None else e.version])
    name = f"audit-trail-{case.id}.csv"
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",   # BOM: Excel reads UTF-8
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
