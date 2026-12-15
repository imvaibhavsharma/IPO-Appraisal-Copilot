"""
Case-level views shared by several routers: who may read a case, the Case and CaseSummary objects, stage status,
exception counts and the conclusion. Everything is derived from stored records (decided 13 Dec 2026: no stage or
job columns); the conclusion comes from pipeline/s7_policy/conclusion.conclude, never from logic here.

Stage status (contract `Case.stages`): Ingestion done when documents are linked; Public inputs done when a snapshot
is linked, and also done (finished_at null, with a `note`) when none is filed but a later stage has finished, since
snapshots are optional (fixed 14 Dec 2026: the stage showed pending for ever on cases without one);
Extraction, Analytics, Compliance and Output done when field, metric, compliance test and case version
records exist; Review running while In review, done when Approved. The case state marks the running stage, and a
Failed: <stage> state marks the stage that failed.

Inputs:   DB session, Case
Outputs:  `CaseReader` dependency, `case_summary`, `case_detail`, `exception_counts`, `conclusion_of`
Tests:    tests/test_api_read.py
Design:   docs/api-contract.md (Cases), docs/design.md §3, §8.2, §10.1
Status:   in progress (see docs/file-ownership.md)
"""

from collections import Counter
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.errors import forbidden
from app.api.serializers import (CaseContext, actor_display, dec, display_value, iso, latest_versions,
                                 users_by_id)
from app.models.audit_event import AuditEvent
from app.models.calculated_metric import CalculatedMetric
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.enums import DocumentType, ExceptionStatus, Role, Severity
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.user import User
from app.pipeline.s7_policy.conclusion import conclude
from app.pipeline.s7_policy.loader import load_rules
from app.pipeline.s7_policy.records import latest_tests
from app.pipeline.states import CaseState

NO_SNAPSHOT_NOTE = "No approved snapshots filed; nothing to add at this stage"
STAGES = ("Ingestion", "Public inputs", "Extraction", "Analytics", "Compliance", "Output", "Review")
AMOUNT_NOTE = ("Application amount entered by the reviewer; R5 and R6 test the expected allotment "
               "(application / 25); not a recommendation")
_RUNNING = {CaseState.INGESTING: "Ingestion", CaseState.EXTRACTING: "Extraction", CaseState.ANALYSING: "Analytics"}
_FAILED = {CaseState.FAILED_OCR: "Extraction", CaseState.FAILED_EXTRACTION: "Extraction",
           CaseState.FAILED_GENERATION: "Output"}
_CASE_ROLES = (Role.ANALYST, Role.REVIEWER, Role.IC_MEMBER, Role.DEMO_VIEWER)   # Admin: no case data (§10.1)
_APPROVED = {CaseState.APPROVED, CaseState.ARCHIVED}


# --- access ----------------------------------------------------------------------------------------------------
def can_read_case(user: User, case: Case) -> bool:
    if user.role not in _CASE_ROLES:
        return False
    return user.role != Role.DEMO_VIEWER or case.state in _APPROVED


def readable_case(db: deps.DB, user: deps.CurrentUser, case_id: str) -> Case:
    """Dependency for /cases/{case_id}/...: the case, if this user may read it (404 unknown, 403 not allowed)."""
    case = deps.get_case(db, case_id)
    if not can_read_case(user, case):
        raise forbidden(f"Role {user.role.value} cannot read this case")
    return case


CaseReader = Annotated[Case, Depends(readable_case)]


# --- pieces ----------------------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _rules(board: str | None = None) -> Any:
    """The rules for a board type (Mainboard, SME): committed rules, the bank's overlay, the board's overrides."""
    return load_rules(board=board)


def rules_for(case: Case) -> Any:
    return _rules(case.ipo_type.value if case.ipo_type is not None else None)


def conclusion_of(db: Session, case: Case) -> Any:
    """design §8.2, computed by the policy package from the stored compliance tests."""
    from app.pipeline.s7_policy.confirmation import is_confirmed

    return conclude(latest_tests(db, case.id), policy_confirmed=is_confirmed(db, case.id, rules_for(case)))


def exception_counts(excs: list[ExceptionRecord]) -> dict:
    open_ = [e for e in excs if e.status == ExceptionStatus.OPEN]
    sev = Counter(e.severity.value for e in open_)
    return {"open": len(open_), "open_blocking": sum(1 for e in open_ if e.blocking),
            "by_severity": {s.value: sev.get(s.value, 0) for s in Severity},
            "by_type": dict(sorted(Counter(e.type.value for e in open_).items()))}


def _latest_created(db: Session, model: Any, case_id: Any) -> Any:
    return db.scalar(select(func.max(model.created_at)).where(model.case_id == case_id))


def stages(db: Session, case: Case, ctx: CaseContext) -> list[dict]:
    from app.models.compliance_test import ComplianceTest

    docs = list(ctx.documents.values())
    snaps = [d for d in docs if d.doc_type == DocumentType.APPROVED_SNAPSHOT]
    finished = {
        "Ingestion": max((d.ingested_at for d in docs), default=None),
        "Public inputs": max((d.ingested_at for d in snaps), default=None),
        "Extraction": _latest_created(db, ExtractedField, case.id),
        "Analytics": _latest_created(db, CalculatedMetric, case.id),
        "Compliance": db.scalar(select(func.max(ComplianceTest.created_at)).where(ComplianceTest.case_id == case.id)),
        "Output": _latest_created(db, CaseVersion, case.id),
        "Review": None,
    }
    running, failed = _RUNNING.get(case.state), _FAILED.get(case.state)
    out = []
    for name in STAGES:
        if name == "Review":
            status = {CaseState.IN_REVIEW: "running", CaseState.APPROVED: "done",
                      CaseState.ARCHIVED: "done"}.get(case.state, "pending")
        elif name == failed:
            status = "failed"
        elif name == running:
            status = "running"
        else:
            status = "done" if finished[name] else "pending"
        stage = {"name": name, "status": status, "finished_at": iso(finished[name]) if status == "done" else None}
        if (name == "Public inputs" and status == "pending" and not snaps
                and any(finished[later] for later in STAGES[STAGES.index(name) + 1:])):
            stage.update(status="done", note=NO_SNAPSHOT_NOTE)
        out.append(stage)
    return out


def _fields(db: Session, case: Case) -> dict[str, ExtractedField]:
    return {r.field_name: r for r in latest_versions(db, ExtractedField, case.id)}


def _shown_fields(db: Session, case: Case, ctx: CaseContext, user: User) -> dict[str, ExtractedField]:
    """The case's fields that have a value and whose document this user is cleared for."""
    out = {}
    for name, f in _fields(db, case).items():
        doc = ctx.document(f.source_document_id)
        if f.value is not None and (doc is None or deps.is_cleared(user, doc.confidentiality)):
            out[name] = f
    return out


def price_band(fields: dict[str, ExtractedField]) -> dict:
    """Always the three keys: an end that is not known (or not shown to this user) is null."""
    lo, hi = fields.get("issue.price_band_lower"), fields.get("issue.price_band_upper")
    return {"lower": dec(lo.value) if lo else None, "upper": dec(hi.value) if hi else None,
            "display": f"{display_value(lo.value, lo.unit)} – {display_value(hi.value, hi.unit)}" if lo and hi
            else None}


def key_dates(fields: dict[str, ExtractedField]) -> dict:
    return {k: fields[f"issue.{k}"].value.isoformat() if f"issue.{k}" in fields else None
            for k in ("anchor_date", "bid_open", "bid_close")}


def amount_tested(db: Session, case: Case, users: dict[str, User]) -> dict | None:
    """Case.amount_tested (added by the 13 Dec migration); who set it and when, from its audit event."""
    value = getattr(case, "amount_tested", None)
    if value is None:
        return None
    ev = db.scalars(select(AuditEvent).where(AuditEvent.case_id == case.id, AuditEvent.action == "case.amount_tested")
                    .order_by(AuditEvent.seq.desc()).limit(1)).first()
    return {"value": dec(value), "display_value": display_value(value, "INR"), "note": AMOUNT_NOTE,
            "set_by": actor_display(ev.actor, users)[0] if ev else None, "set_at": iso(ev.timestamp) if ev else None}


def current_version(db: Session, case: Case) -> dict | None:
    cv = db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id)
                    .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if cv is None:
        return None
    return {"version_number": cv.version_number, "manifest_hash": cv.manifest_hash,
            "approval_status": cv.approval_status.value, "created_at": iso(cv.created_at)}


# --- objects ---------------------------------------------------------------------------------------------------
def case_summary(db: Session, case: Case) -> dict:
    excs = latest_versions(db, ExceptionRecord, case.id)
    return {"case_id": str(case.id), "issuer_name": case.issuer_name, "ipo_type": case.ipo_type.value,
            "issue_type": case.issue_type.value if case.issue_type else None,
            "appraisal_as_of": iso(case.appraisal_as_of), "state": case.state.value, "updated_at": iso(case.updated_at),
            "conclusion": conclusion_of(db, case).text, "open_blocking": exception_counts(excs)["open_blocking"]}


def case_detail(db: Session, case: Case, user: User) -> dict:
    ctx = CaseContext(db, case.id)
    fields = _shown_fields(db, case, ctx, user)
    users = users_by_id(db)
    rules = rules_for(case)
    concl = conclusion_of(db, case)
    exposure = ctx.document(case.exposure_document_id)
    from app.pipeline.s8_generate.ic_note import TEMPLATE_VERSION

    return {
        "case_id": str(case.id), "issuer_name": case.issuer_name, "ipo_type": case.ipo_type.value,
        "issue_type": case.issue_type.value if case.issue_type else None,
        "appraisal_as_of": iso(case.appraisal_as_of), "state": case.state.value,
        "pinned": {"policy_version": case.policy_version or rules.policy_version,
                   "rules_version": case.rules_version or rules.rules_version,
                   "template_version": case.template_version or TEMPLATE_VERSION,
                   "exposure_document_id": str(exposure.id) if exposure else None,
                   "exposure_as_on": exposure.document_date.isoformat() if exposure and exposure.document_date
                   else None},
        "key_dates": key_dates(fields),
        "price_band": price_band(fields),
        "amount_tested": amount_tested(db, case, users),
        "stages": stages(db, case, ctx),
        "exception_counts": exception_counts(latest_versions(db, ExceptionRecord, case.id)),
        "conclusion": {"text": concl.text, "reasons": list(concl.reasons)},
        "current_version": current_version(db, case),
        "simulated_inputs": sorted(d.file_name for d in ctx.documents.values() if d.simulated),
        "created_by": actor_display(case.created_by, users)[0],
        "created_at": iso(case.created_at), "updated_at": iso(case.updated_at),
    }
