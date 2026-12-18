"""
Output endpoints: generate from the latest case version (a job), list what was generated, download a file.

POST /cases/{id}/outputs starts a job that calls run_generate (which calculates, evaluates, freezes a case version
and builds the files from that version only). See app/api/jobs.py for states and the busy check.

GET /cases/{id}/outputs is derived from the audit trail: each outputs.generated event names the case version
(record_id), its version number, manifest hash, draft flag and each file's SHA-256; the file's storage key is
outputs/<case>/v<n>/<first 16 hex of sha256>-<name> (the orchestrator's naming). The list shows the latest file
per version and format (the IC Note's stamp carries the generation time, so a regeneration is a new file); an
earlier file's output_id still downloads. The Exception Report and the Audit Trail have their own
events (exception_report.py, audit_export.py): they are produced even when the export is blocked. An outputs.blocked event (Excel
mismatch: no IPO Working or IC Note stored) is reported in `notes` and `export_blocked`, never as an empty list
without a reason.
`label` says "Simulated bank data" when any of the case's documents is simulated (CLAUDE.md).

Files carry the bank's exposure figures when the case uses a Confidential document, so downloading one then needs
Confidential clearance and is logged (design §10.1).

Inputs:   HTTP requests, DB session, storage
Outputs:  202 { job_id, state }; { case_id, items: Output[], notes, export_blocked }; file bytes
Tests:    tests/test_api_jobs.py (stamped with the manifest hash, Draft while blocking exceptions are open,
          simulated label, export blocked shown)
Design:   docs/design.md §4.9
Status:   in progress (see docs/file-ownership.md)
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api import deps, jobs
from app.api.case_view import CaseReader
from app.api.errors import not_found
from app.api.serializers import iso
from app.core.storage import Storage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.document import CaseDocument, Document
from app.models.enums import Confidentiality, Role
from app.models.user import User
from app.pipeline.s8_generate import audit_export, exception_report
from app.pipeline.s8_generate.stamping import SIMULATED_SHORT

router = APIRouter()
StorageDep = Annotated[Storage, Depends(deps.get_storage)]
Analyst = Annotated[User, Depends(deps.require_role(Role.ANALYST))]

# file kind in the event -> (Output.kind, format, the pipeline's file name, media type)
FILES = {
    "xlsx": ("IPO Working", "xlsx", "ipo_working.xlsx",
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "docx": ("IC Note", "docx", "ic_note.docx",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pdf": ("IC Note", "pdf", "ic_note.pdf", "application/pdf"),
    "exceptions.xlsx": ("Exception Report", "xlsx", "exception_report.xlsx",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "exceptions.pdf": ("Exception Report", "pdf", "exception_report.pdf", "application/pdf"),
    "audit.xlsx": ("Audit Trail", "xlsx", "audit_trail.xlsx",
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}
REPORTS = {exception_report.ACTION: "exceptions.", audit_export.ACTION: "audit."}      # made even when blocked
GENERATED = {"outputs.generated": "", **REPORTS}                                    # event -> its kinds' prefix
_ORDER = {kind: i for i, kind in enumerate(FILES)}
_NS = uuid.UUID("6f0c2a52-6b0e-4f0b-9d55-3d2f8a1c0e11")       # output_id = uuid5(_NS, storage key): stable
OutputKind = Literal["IPO Working", "IC Note", "Exception Report", "Audit Trail"]


def storage_key(case_id: uuid.UUID, version_number: int, sha256: str, kind: str) -> str:
    return f"outputs/{case_id}/v{version_number}/{sha256[:16]}-{FILES[kind][2]}"


def _events(db: deps.DB, case: Case) -> list[tuple[AuditEvent, CaseVersion]]:
    versions = {cv.id: cv for cv in db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id))}
    if not versions:
        return []
    evs = db.scalars(select(AuditEvent).where(AuditEvent.action.in_((*GENERATED, "outputs.blocked")),
                                              AuditEvent.record_type == "case_version",
                                              AuditEvent.record_id.in_(list(versions)))
                     .order_by(AuditEvent.seq))
    return [(e, versions[e.record_id]) for e in evs]


def _uses(db: deps.DB, case: Case) -> list[Document]:
    return list(db.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                           .where(CaseDocument.case_id == case.id)))


def _items(db: deps.DB, case: Case) -> tuple[list[dict], dict[str, tuple[str, str, str]], list[str], bool]:
    """Output items newest first, output_id -> (storage key, download name, media type), latest notes, blocked."""
    simulated = any(d.simulated for d in _uses(db, case))
    by_key: dict[tuple[int, str], dict] = {}
    files: dict[str, tuple[str, str, str]] = {}       # every file ever generated stays downloadable
    events = _events(db, case)
    for e, cv in events:
        if e.action not in GENERATED:
            continue
        after = e.after_value or {}
        n = after.get("version_number", cv.version_number)
        for file_kind, sha in (after.get("files") or {}).items():
            kind = GENERATED[e.action] + file_kind
            if kind not in FILES:
                continue
            key = storage_key(case.id, n, sha, kind)
            out_kind, fmt, name, media = FILES[kind]
            oid = str(uuid.uuid5(_NS, key))
            status = "Draft" if after.get("draft", True) else cv.approval_status.value
            by_key[(n, kind)] = {                      # the latest file per version and format is listed
                "output_id": oid, "kind": out_kind, "format": fmt, "case_version": n,
                "manifest_hash": after.get("manifest_hash", cv.manifest_hash), "status": status,
                "generated_at": iso(e.timestamp),
                "label": "First draft" + (f" · {SIMULATED_SHORT}" if simulated else ""),
                "download_url": f"/api/v1/cases/{case.id}/outputs/{oid}/file",
                "_order": (-n, _ORDER[kind])}
            files[oid] = (key, f"v{n}-{name}", media)
    items = sorted(by_key.values(), key=lambda i: i["_order"])
    for i in items:
        del i["_order"]
    notes: list[str] = []
    blocked = False
    run = next((i for i in reversed(range(len(events))) if events[i][0].action not in REPORTS), None)
    if run is not None:
        last, cv = events[run]
        after = last.after_value or {}
        notes = list(after.get("notes") or [])
        if last.action == "outputs.blocked":
            blocked = True
            if not any(n.startswith("Export blocked") for n in notes):
                count = len(after.get("mismatches") or [])
                notes.insert(0, f"Export blocked: Excel mismatch in case version {cv.version_number} "
                                f"({count}{'+' if count >= 50 else ''} formula cells); see the Excel mismatch "
                                f"exception." + (" Files from earlier versions are listed."
                                                   if any(i["kind"] in ("IPO Working", "IC Note") for i in items)
                                                   else ""))
        for report, _ in events[run + 1:]:             # the run's own reports follow it: their notes belong here too
            notes += (report.after_value or {}).get("notes") or []
    return items, files, notes, blocked


class OutputsRequest(BaseModel):
    kinds: list[OutputKind] | None = None             # accepted; one run builds every kind together


@router.post("/cases/{case_id}/outputs", status_code=202)
def generate_outputs(case_id: str, user: Analyst, db: deps.DB, tasks: BackgroundTasks,
                     factory: deps.SessionFactory, storage: StorageDep,
                     body: OutputsRequest | None = None) -> JSONResponse:
    case = deps.get_case(db, case_id)
    return jobs.start_job(db, case, user, kind="outputs", from_stage="Output", tasks=tasks, factory=factory,
                          storage=storage)


@router.get("/cases/{case_id}/outputs")
def list_outputs(case: CaseReader, db: deps.DB) -> dict:
    items, _, notes, blocked = _items(db, case)
    return {"case_id": str(case.id), "items": items, "notes": notes, "export_blocked": blocked}


@router.get("/cases/{case_id}/outputs/{output_id}/file")
def download_output(case: CaseReader, output_id: str, user: deps.CurrentUser, db: deps.DB,
                    storage: StorageDep) -> Response:
    _, files, _, _ = _items(db, case)
    if output_id not in files:
        raise not_found("Output", output_id)
    key, name, media = files[output_id]
    if not storage.exists(key):
        raise not_found("Output file", output_id)
    if any(d.confidentiality == Confidentiality.CONFIDENTIAL for d in _uses(db, case)):
        deps.ensure_cleared(user, Confidentiality.CONFIDENTIAL)
        deps.log_confidential_access(db, user, record_type="output", record_id=uuid.UUID(output_id),
                                     case_id=case.id, what="download")
    return Response(storage.get(key), media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
