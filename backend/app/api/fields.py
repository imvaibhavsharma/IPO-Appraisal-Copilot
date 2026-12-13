"""
Field endpoints: list resolved fields (latest version of each Extracted Field Record) on one reporting basis,
a field's candidates, and its version history.

Basis toggle (docs/api-contract.md, Fields): `?basis=` is Consolidated (default) or Standalone. Fields whose
basis is Not applicable (issue, shareholding, anchor) appear on both; financial fields appear once per period on
the requested basis. Values from a document above the user's clearance are masked (design §10.1, T6.3).

POST /cases/{id}/fields/{record_id}/corrections is added with the writes (Step 4).

Inputs:   HTTP requests, DB session
Outputs:  JSON responses (ExtractedField, FieldCandidate)
Tests:    tests/test_api_read.py (basis toggle, filters, candidates, history newest first, masking)
Design:   docs/design.md §4.5, §4.6, §4.10, §5.1
Status:   in progress (see docs/file-ownership.md)
"""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter
from sqlalchemy import select

from app.api import deps, serializers
from app.api.case_view import CaseReader
from app.api.errors import not_found
from app.models.case import Case
from app.models.enums import ReportingBasis
from app.models.extracted_field import ExtractedField
from app.models.user import User

router = APIRouter()
MASKED = "Restricted (Confidential)"


def _order(ctx: serializers.CaseContext):
    keys = list(ctx.catalogue.fields)

    def key(rec: ExtractedField) -> tuple:
        name = rec.field_name
        idx = keys.index(name) if name in keys else next(
            (keys.index(k) for k in keys if name.startswith(k + ".")), len(keys))
        return idx, name, rec.period_end or date.min

    return key


def _mask(item: dict, source_document_id, ctx: serializers.CaseContext, user: User) -> dict:
    doc = ctx.document(source_document_id)
    if doc is not None and not deps.is_cleared(user, doc.confidentiality):
        item.update(value=None, display_value=MASKED)
    return item


def _versions(db: deps.DB, case: Case, record_id: str) -> list[ExtractedField]:
    """Every version of one field record of this case, newest first (404 if it is not this case's)."""
    try:
        rid = uuid.UUID(record_id)
    except ValueError:
        raise not_found("Field", record_id) from None
    rows = list(db.scalars(select(ExtractedField).where(ExtractedField.case_id == case.id,
                                                        ExtractedField.record_id == rid)
                           .order_by(ExtractedField.version.desc())))
    if not rows:
        raise not_found("Field", record_id)
    return rows


@router.get("/cases/{case_id}/fields")
def list_fields(case: CaseReader, db: deps.DB, user: deps.CurrentUser,
                basis: Literal["Consolidated", "Standalone"] = "Consolidated", group: str | None = None,
                availability: str | None = None, validation_status: str | None = None) -> dict:
    ctx = serializers.CaseContext(db, case.id)
    wanted = {ReportingBasis(basis), ReportingBasis.NOT_APPLICABLE}
    recs = [r for r in serializers.latest_versions(db, ExtractedField, case.id) if r.reporting_basis in wanted]
    recs.sort(key=_order(ctx))
    items = []
    for r in recs:
        item = serializers.extracted_field(r, ctx)
        if group and item["group"].casefold() != group.casefold():
            continue
        if availability and item["availability"] != availability:
            continue
        if validation_status and item["validation_status"] != validation_status:
            continue
        items.append(_mask(item, r.source_document_id, ctx, user))
    return {"case_id": str(case.id), "basis": basis, "items": items}


@router.get("/cases/{case_id}/fields/{record_id}/candidates")
def list_candidates(case: CaseReader, record_id: str, db: deps.DB, user: deps.CurrentUser) -> dict:
    rec = _versions(db, case, record_id)[0]
    ctx = serializers.CaseContext(db, case.id)
    return {"items": [_mask(serializers.field_candidate(c, rec, ctx), c.source_document_id, ctx, user)
                      for c in ctx.candidates_of(rec)]}


@router.get("/cases/{case_id}/fields/{record_id}/history")
def field_history(case: CaseReader, record_id: str, db: deps.DB, user: deps.CurrentUser) -> dict:
    ctx = serializers.CaseContext(db, case.id)
    return {"items": [_mask(serializers.extracted_field(r, ctx), r.source_document_id, ctx, user)
                      for r in _versions(db, case, record_id)]}
