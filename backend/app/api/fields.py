"""
Field endpoints: list resolved fields (latest version of each Extracted Field Record) on one reporting basis,
a field's candidates, its version history, and the case's version diff (GET .../version-diff: what an earlier
document version, a DRHP the RHP supersedes or a declared replaced document, printed differently; read only,
s1_ingest/version_diff.py; each side masked like a field value when its document is above the user's clearance).

Basis toggle (docs/api-contract.md, Fields): `?basis=` is Consolidated (default) or Standalone. Fields whose
basis is Not applicable (issue, shareholding, anchor) appear on both; financial fields appear once per period on
the requested basis. Values from a document above the user's clearance are masked (design §10.1, T6.3).

Corrections (POST .../corrections; Analyst or Reviewer, a Conflict needs a Reviewer): a new version of the record,
never an edit, with a mandatory reason and the version the user saw (409 when someone saved first):
  select_candidate  the chosen reading: Reviewer-confirmed when it is the suggested (or current) one, else
                    Overridden; on a Conflict this resolves its Conflicting value exception
  correct           a typed value: Reviewer-entered, with the citation the reviewer gives or unsourced
  confirm           the current value: Reviewer-confirmed
A reviewer's decision clears a Low confidence band (Low makes the rules give Manual review "until confirmed",
design §9.2). Open Conflicting value, Low confidence and Missing field exceptions on the record are resolved with
the same reason. Then stages 6-7 run again (writes.rerun_downstream) and the response says what changed. The
resolver keeps human statuses, so a later run does not undo the correction.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses (ExtractedField, FieldCandidate)
Tests:    tests/test_api_read.py (basis toggle, filters, candidates, history newest first, masking);
          tests/test_api_writes.py (corrections); tests/test_version_diff.py (version diff)
Design:   docs/design.md §4.5, §4.6, §4.10, §5.1
Status:   in progress (see docs/file-ownership.md)
"""

import uuid
from datetime import date
from decimal import InvalidOperation
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api import deps, serializers, writes
from app.api.case_view import CaseReader
from app.api.errors import bad_request, forbidden, not_found, validation_error
from app.core.audit_chain import append_event
from app.core.decimal_ctx import D
from app.models.base import utcnow
from app.models.case import Case
from app.models.enums import (Availability, Confidence, ExceptionStatus, ExceptionType, ReportingBasis, Role,
                              ValidationStatus)
from app.models.exception import ExceptionRecord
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


_COUNT_KEYS = {"changed": "changed", "later in conflict": "later_in_conflict",
               "only in the earlier version": "only_in_earlier", "unchanged": "unchanged"}


def _reading(r: Any, db: deps.DB, ctx: serializers.CaseContext, user: User) -> tuple[dict | None, bool]:
    """One side of a change as JSON, and whether the user may see its value."""
    from app.models.field_candidate import FieldCandidate

    if r is None:
        return None, True
    fc = db.get(FieldCandidate, uuid.UUID(r.candidate_id))
    item = {"candidate_id": r.candidate_id, "value": serializers.jsonable(r.value), "raw_text": r.raw_text,
            "display_value": serializers.display_value(r.value, fc.base_unit if fc else None),
            "source": serializers.citation(fc, ctx) if fc is not None else None}
    doc = ctx.document(fc.source_document_id) if fc is not None else None
    if doc is not None and not deps.is_cleared(user, doc.confidentiality):
        item.update(value=None, raw_text=None, display_value=MASKED)
        return item, False
    return item, True


@router.get("/cases/{case_id}/version-diff")
def version_diff(case: CaseReader, db: deps.DB, user: deps.CurrentUser) -> dict:
    from app.pipeline.s1_ingest.version_diff import KINDS, case_diff

    diff = case_diff(db, case.id)
    ctx = serializers.CaseContext(db, case.id)
    items = []
    for ch in diff.changes:
        earlier, seen_e = _reading(ch.earlier, db, ctx, user)
        later, seen_l = _reading(ch.later, db, ctx, user)
        both = seen_e and seen_l
        items.append({"field_name": ch.field_name, "label": serializers.label(ch.field_name),
                      "reporting_basis": ch.reporting_basis, "period_label": ch.period_label,
                      "record_id": ch.record_id, "record_version": ch.record_version, "kind": ch.kind,
                      "status": ch.status, "earlier": earlier, "later": later,
                      "difference": serializers.jsonable(ch.difference) if both else None,
                      "relative_change": serializers.jsonable(ch.relative_change) if both else None,
                      "note": ch.note})
    return {"case_id": str(case.id),
            "documents": [{"file_name": name, "kind": kind, "reason": KINDS.get(kind, kind)}
                          for name, kind in diff.documents],
            "counts": {_COUNT_KEYS[k]: n for k, n in diff.counts().items()}, "items": items}


# --- corrections -----------------------------------------------------------------------------------------------
class CitationIn(BaseModel):
    document_id: uuid.UUID
    page_index: int | None = Field(default=None, ge=0)
    page_label: str | None = None
    section: str | None = None
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)   # page points, not money


class SelectCandidate(BaseModel):
    action: Literal["select_candidate"]
    base_version: int
    candidate_id: uuid.UUID
    reason: str | None = None


class Correct(BaseModel):
    action: Literal["correct"]
    base_version: int
    value: Any
    reason: str | None = None
    source: CitationIn | None = None


class Confirm(BaseModel):
    action: Literal["confirm"]
    base_version: int
    reason: str | None = None


Correction = Annotated[SelectCandidate | Correct | Confirm, Field(discriminator="action")]
Corrector = Annotated[User, Depends(deps.require_role(Role.ANALYST, Role.REVIEWER))]
RESOLVED_BY_CORRECTION = {ExceptionType.CONFLICTING_VALUE, ExceptionType.LOW_CONFIDENCE, ExceptionType.MISSING_FIELD}


def parse_value(kind: str, raw: Any) -> Any:
    """A typed value as the contract sends it: decimals as strings (never JSON numbers), ISO dates, lists."""
    if kind == "decimal":
        if isinstance(raw, bool) or not isinstance(raw, (str, int)):
            raise validation_error("A number is sent as a string, for example \"21\"", field="value")
        try:
            v = D(str(raw).strip().replace(",", ""))
        except (InvalidOperation, ValueError):
            raise validation_error(f"Not a number: {raw!r}", field="value") from None
        if not v.is_finite():
            raise validation_error(f"Not a number: {raw!r}", field="value")
        return v
    if kind == "date":
        try:
            return date.fromisoformat(str(raw).strip())
        except ValueError:
            raise validation_error("A date is sent as YYYY-MM-DD", field="value") from None
    if kind == "list":
        if isinstance(raw, dict) or (isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw)):
            return raw
        raise validation_error("A list value is sent as an array of strings", field="value")
    if not isinstance(raw, str) or not raw.strip():
        raise validation_error("A text value is a non-empty string", field="value")
    return raw.strip()


def _is_table(value: Any) -> bool:
    """Rows with named columns (directors, credit ratings, peers, anchor allocations)."""
    return isinstance(value, list) and any(isinstance(x, dict) for x in value)


def _kind(rec: ExtractedField, ctx: serializers.CaseContext) -> str:
    if rec.value_kind is not None:
        return serializers._MODEL_KINDS[rec.value_kind.value]
    return ctx.catalogue.value_kind(rec.field_name)


def _cleared_for(user: User, ctx: serializers.CaseContext, document_id: Any) -> None:
    doc = ctx.document(document_id)
    if doc is not None:
        deps.ensure_cleared(user, doc.confidentiality)


def _close_exceptions(db: deps.DB, case: Case, rec: ExtractedField, row: ExtractedField, action: str, reason: str,
                      actor: str) -> list[str]:
    closed = []
    for exc in serializers.latest_versions(db, ExceptionRecord, case.id):
        if exc.status != ExceptionStatus.OPEN or exc.type not in RESOLVED_BY_CORRECTION:
            continue
        if not any(link.get("record_type") == "field" and link.get("record_id") == str(rec.record_id)
                   for link in exc.linked_records or ()):
            continue
        if exc.type == ExceptionType.MISSING_FIELD and row.value is None:
            continue
        new = writes.new_version(exc, actor, status=ExceptionStatus.RESOLVED, rationale=reason, resolved_by=actor,
                                 resolved_at=utcnow(),
                                 resolution={"action": action, "record_id": str(row.record_id),
                                             "version": row.version,
                                             "candidate_id": serializers.idstr(row.chosen_candidate_id)})
        db.add(new)
        db.flush()
        append_event(db, actor=actor, action="exception.resolved", record_type="exception", record_id=exc.record_id,
                     version=new.version, case_id=case.id, reason=reason,
                     before_value={"status": exc.status.value}, after_value={"status": new.status.value,
                                                                            "by": f"field.{action}"})
        closed.append(str(exc.record_id))
    return closed


@router.post("/cases/{case_id}/fields/{record_id}/corrections", status_code=201)
def correct_field(case_id: str, record_id: str, body: Correction, user: Corrector, db: deps.DB) -> JSONResponse:
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    rec = _versions(db, case, record_id)[0]
    deps.check_base_version(rec.version, body.base_version)
    reason = deps.require_reason(body.reason)
    if rec.validation_status == ValidationStatus.CONFLICT and user.role != Role.REVIEWER:
        raise forbidden("Resolving a Conflict needs a Reviewer", required_role=Role.REVIEWER.value)
    ctx = serializers.CaseContext(db, case.id)
    _cleared_for(user, ctx, rec.source_document_id)
    actor = deps.actor_of(user)
    confidence = None if rec.confidence == Confidence.LOW else rec.confidence

    if isinstance(body, SelectCandidate):
        fc = next((c for c in ctx.candidates_of(rec) if c.id == body.candidate_id), None)
        if fc is None:
            raise bad_request("candidate_id is not a candidate of this field", candidate_id=str(body.candidate_id))
        _cleared_for(user, ctx, fc.source_document_id)
        same = fc.id in (rec.suggested_candidate_id, rec.chosen_candidate_id)
        row = writes.new_version(
            rec, actor, validation_status=ValidationStatus.REVIEWER_CONFIRMED if same else ValidationStatus.OVERRIDDEN,
            availability=Availability.AVAILABLE, chosen_candidate_id=fc.id, unit=fc.base_unit or rec.unit,
            unit_as_printed=fc.unit_as_printed, source_document_id=fc.source_document_id, page_index=fc.page_index,
            page_label=fc.page_label, section=fc.section, bbox=fc.bbox, note=reason,
            confidence=confidence if rec.validation_status != ValidationStatus.CONFLICT else None)
        row.value = fc.value
    elif isinstance(body, Correct):
        if any(_is_table(v) for v in (rec.value, *(c.value for c in ctx.candidates_of(rec)))):
            raise validation_error("This value is a table of rows, which typed text cannot replace; choose one of its "
                                   "readings", field="value")
        value = parse_value(_kind(rec, ctx), body.value)
        src = body.source
        if src is not None:
            if src.document_id not in ctx.documents:
                raise bad_request("source.document_id is not a document of this case")
            _cleared_for(user, ctx, src.document_id)
        row = writes.new_version(
            rec, actor, validation_status=ValidationStatus.REVIEWER_ENTERED, availability=Availability.AVAILABLE,
            unit=rec.unit or ctx.catalogue.unit(rec.field_name),
            chosen_candidate_id=None, unit_as_printed=None, confidence=None, note=reason,
            source_document_id=src.document_id if src else None, page_index=src.page_index if src else None,
            page_label=src.page_label if src else None, section=src.section if src else None,
            bbox=list(src.bbox) if src and src.bbox else None)
        row.value = value
    else:
        if rec.value is None:
            raise validation_error("Nothing to confirm: this field has no value; select a candidate or enter one",
                                   field="action")
        row = writes.new_version(rec, actor, validation_status=ValidationStatus.REVIEWER_CONFIRMED, note=reason,
                                 confidence=confidence)
    db.add(row)
    db.flush()
    append_event(db, actor=actor, action=f"field.{body.action}", record_type="field", record_id=rec.record_id,
                 version=row.version, case_id=case.id, reason=reason, source_document_id=row.source_document_id,
                 page_ref={"page_index": row.page_index, "page_label": row.page_label, "section": row.section}
                 if row.source_document_id else None,
                 before_value={"version": rec.version, "value": serializers.jsonable(rec.value),
                               "validation_status": rec.validation_status.value},
                 after_value={"version": row.version, "value": serializers.jsonable(row.value),
                              "validation_status": row.validation_status.value,
                              "chosen_candidate_id": serializers.idstr(row.chosen_candidate_id)})
    affected = writes.Affected()
    affected.exceptions_resolved = _close_exceptions(db, case, rec, row, body.action, reason, actor)
    writes.rerun_downstream(db, case, actor, changed_records={str(rec.record_id)}, out=affected)
    db.commit()
    ctx = serializers.CaseContext(db, case.id)
    return JSONResponse({"field": _mask(serializers.extracted_field(row, ctx), row.source_document_id, ctx, user),
                         "affected": affected.json()}, status_code=201)
