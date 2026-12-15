"""
Pipeline jobs: POST /cases/{id}/run and POST /cases/{id}/outputs start one, GET /jobs/{job_id} reads it.

The queue is inline for the prototype, so a job is a FastAPI background task with its own DB session, and the job
table is in memory (one process). The endpoints only call the orchestrator: run_extraction (stages 2–5) and
run_generate (stages 6–8, which itself calculates and evaluates). This module moves the case through its states
around those calls (design §3):

    from Extraction:              Extracting → Analysing → In review   (run_extraction, then run_generate)
    from Analytics/Compliance/
    Output, and POST /outputs:    Analysing → In review                (run_generate)

A failure moves the case to Failed: Extraction or Failed: Generation; work already committed stays, and the run
can be retried from that stage. "Ingestion" happens at upload (POST /cases/{id}/documents), so a run from
Ingestion starts at Extraction. One job per case at a time: a second request gets 503 pipeline_busy. A case left in
a running state with no live job (the server restarted mid-run) can be run again.

An export blocked by an Excel mismatch is not a failure: the case goes to In review, the job is done with no files,
and its notes say "Export blocked: Excel mismatch …" (shown to the user instead of an empty list).

Inputs:   HTTP requests, DB session factory, storage
Outputs:  202 { job_id, state }; Job JSON; case state changes and audit events (case.run_requested,
          case.state_changed, case.run_failed)
Tests:    tests/test_api_jobs.py
Design:   docs/design.md §3 (case states), §4 (idempotent jobs)
Status:   in progress (see docs/file-ownership.md)
"""

import logging
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.api import deps
from app.api.case_view import can_read_case
from app.api.errors import forbidden, not_found, pipeline_busy
from app.api.serializers import iso
from app.core.audit_chain import append_event
from app.core.storage import Storage
from app.models.case import Case
from app.models.enums import Role
from app.models.user import User
from app.pipeline import orchestrator
from app.pipeline.s8_generate import approval, audit_export, exception_report
from app.pipeline.states import CaseState

router = APIRouter()
log = logging.getLogger(__name__)
ACTOR = "system:api.jobs"

Stage = Literal["Ingestion", "Extraction", "Analytics", "Compliance", "Output"]
EXTRACTION_STAGES = {"Ingestion", "Extraction"}
Analyst = Annotated[User, Depends(deps.require_role(Role.ANALYST))]
StorageDep = Annotated[Storage, Depends(deps.get_storage)]


# --- the job table ---------------------------------------------------------------------------------------------
@dataclass
class Job:
    job_id: str
    case_id: str
    kind: Literal["run", "outputs"]
    from_stage: str
    requested_by: str
    status: Literal["queued", "running", "done", "failed"] = "queued"
    stage: str | None = None                         # the stage running now
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    result: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    def json(self) -> dict:
        return {"job_id": self.job_id, "case_id": self.case_id, "kind": self.kind, "from_stage": self.from_stage,
                "status": self.status, "stage": self.stage, "created_at": iso(self.created_at),
                "started_at": iso(self.started_at), "finished_at": iso(self.finished_at), "result": self.result,
                "notes": self.notes, "error": self.error}


class JobTable:
    """In-memory, one process (the inline queue). At most one live job per case."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._live: dict[str, str] = {}               # case_id -> job_id

    def start(self, case_id: str, kind: str, from_stage: str, requested_by: str) -> Job | None:
        """A new job, or None when the case already has a live one."""
        with self._lock:
            if case_id in self._live:
                return None
            job = Job(str(uuid.uuid4()), case_id, kind, from_stage, requested_by)  # type: ignore[arg-type]
            self._jobs[job.job_id] = job
            self._live[case_id] = job.job_id
            return job

    def live_for(self, case_id: str) -> Job | None:
        with self._lock:
            job_id = self._live.get(case_id)
            return self._jobs.get(job_id) if job_id else None

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def end(self, job: Job, status: Literal["done", "failed"]) -> None:
        with self._lock:
            job.status, job.stage, job.finished_at = status, None, datetime.now(UTC)
            if self._live.get(job.case_id) == job.job_id:
                del self._live[job.case_id]

    def clear(self) -> None:                          # tests
        with self._lock:
            self._jobs.clear()
            self._live.clear()


JOBS = JobTable()


# --- state changes ---------------------------------------------------------------------------------------------
def _move(session: Session, case: Case, to: CaseState, *, job: Job, reason: str | None = None) -> None:
    before = case.state
    if before == to:
        return
    case.state = to
    append_event(session, actor=ACTOR, action="case.state_changed", record_type="case", record_id=case.id,
                 case_id=case.id, before_value={"state": before.value}, after_value={"state": to.value,
                                                                                    "job_id": job.job_id},
                 reason=reason)


def _fail(factory: sessionmaker, job: Job, to: CaseState, err: BaseException) -> None:
    job.error = f"{type(err).__name__}: {err}"[:500]
    log.exception("job %s (%s) failed at %s", job.job_id, job.kind, job.stage)
    with factory() as s:
        case = s.get(Case, uuid.UUID(job.case_id))
        if case is not None:
            _move(s, case, to, job=job, reason=f"{job.stage} failed")
            append_event(s, actor=ACTOR, action="case.run_failed", record_type="case", record_id=case.id,
                         case_id=case.id, after_value={"job_id": job.job_id, "stage": job.stage,
                                                       "error": job.error})
            s.commit()


def execute(job: Job, factory: sessionmaker, storage: Storage) -> None:
    """The background task. Each phase commits on its own, so a later failure keeps the earlier work."""
    job.status, job.started_at = "running", datetime.now(UTC)
    case_id = uuid.UUID(job.case_id)
    try:
        if job.from_stage in EXTRACTION_STAGES:
            job.stage = "Extraction"
            try:
                with factory() as s:
                    summary = orchestrator.run_extraction(s, storage, case_id)
                    _move(s, s.get(Case, case_id), CaseState.ANALYSING, job=job)
                    s.commit()
            except Exception as e:
                _fail(factory, job, CaseState.FAILED_EXTRACTION, e)
                JOBS.end(job, "failed")
                return
            job.result["extraction"] = {**asdict(summary), "issues": len(summary.issues)}
            job.notes += summary.issues[:50]
        job.stage = "Analytics"
        try:
            with factory() as s:
                gen = orchestrator.run_generate(s, storage, case_id)
                approvals = approval.settle(s, storage, case_id)               # section approvals that still hold
                report = exception_report.generate(s, storage, case_id)        # also when the export is blocked
                trail = audit_export.generate(s, storage, case_id)             # last: it lists the events above
                _move(s, s.get(Case, case_id), CaseState.IN_REVIEW, job=job)
                s.commit()
        except Exception as e:
            _fail(factory, job, CaseState.FAILED_GENERATION, e)
            JOBS.end(job, "failed")
            return
        job.result["generate"] = {"version_number": gen.version_number, "manifest_hash": gen.manifest_hash,
                                  "draft": gen.draft, "draft_reasons": list(gen.draft_reasons),
                                  "metrics_written": gen.metrics_written, "conclusion": gen.conclusion,
                                  "outputs": sorted(gen.outputs), "export_blocked": not gen.outputs,
                                  "exception_report": sorted(report.files), "audit_trail": sorted(trail.files),
                                  "approvals": approvals,
                                  "timings": gen.timings}                  # stage -> seconds
        job.notes += gen.notes + report.notes + trail.notes
        JOBS.end(job, "done")
    except BaseException:                             # never leave a job marked live
        if job.status == "running":
            JOBS.end(job, "failed")
        raise


def start_job(db: Session, case: Case, user: User, *, kind: Literal["run", "outputs"], from_stage: str,
              tasks: BackgroundTasks, factory: sessionmaker, storage: Storage) -> JSONResponse:
    """Checks, the first state change and the audit event in the request; the work in the background."""
    deps.ensure_case_writable(case)
    if case.state in deps.RUNNING_STATES and JOBS.live_for(str(case.id)) is not None:
        raise pipeline_busy(case.state.value)
    job = JOBS.start(str(case.id), kind, from_stage, deps.actor_of(user))
    if job is None:
        raise pipeline_busy(case.state.value)
    interrupted = case.state in deps.RUNNING_STATES       # running with no live job: the server restarted
    try:
        first = CaseState.EXTRACTING if from_stage in EXTRACTION_STAGES else CaseState.ANALYSING
        append_event(db, actor=deps.actor_of(user), action="case.run_requested", record_type="case",
                     record_id=case.id, case_id=case.id,
                     after_value={"job_id": job.job_id, "kind": kind, "from_stage": from_stage},
                     reason="previous run was interrupted" if interrupted else None)
        _move(db, case, first, job=job)
        db.commit()
    except BaseException:
        JOBS.end(job, "failed")
        raise
    tasks.add_task(execute, job, factory, storage)
    return JSONResponse({"job_id": job.job_id, "state": case.state.value}, status_code=202)


# --- endpoints -------------------------------------------------------------------------------------------------
class RunRequest(BaseModel):
    from_stage: Stage = "Extraction"


@router.post("/cases/{case_id}/run", status_code=202)
def run_case(case_id: str, user: Analyst, db: deps.DB, tasks: BackgroundTasks, factory: deps.SessionFactory,
             storage: StorageDep, body: RunRequest | None = None) -> JSONResponse:
    case = deps.get_case(db, case_id)
    return start_job(db, case, user, kind="run", from_stage=(body or RunRequest()).from_stage, tasks=tasks,
                     factory=factory, storage=storage)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: deps.CurrentUser, db: deps.DB) -> dict:
    job = JOBS.get(job_id)
    if job is None:
        raise not_found("Job", job_id)
    case = db.get(Case, uuid.UUID(job.case_id))
    if case is None or not can_read_case(user, case):
        raise forbidden("You cannot read this job's case")
    return job.json()
