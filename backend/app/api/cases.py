"""
Case endpoints: list cases, create a case (with its appraisal as-of time), read one case with its derived stages,
exception counts, conclusion and current version, and archive a case. No case is ever deleted (the audit trail is
append-only): a Reviewer or Admin archives it with a reason instead, from any state but a running one (Approved
included, design §3), and it stays listed and readable, read-only (decided by the team lead, 17 Dec 2026).

POST /cases/{id}/run and PUT /cases/{id}/amount-tested are added with the pipeline jobs (Step 3) and writes
(Step 4).

Inputs:   HTTP requests, DB session
Outputs:  JSON responses (docs/api-contract.md, Cases)
Tests:    tests/test_api_read.py (create -> state Draft; as-of time required; roles; Demo viewer sees approved only),
          tests/test_case_archive.py (archive: reason, roles, running, approved, read-only after)
Design:   docs/design.md §3, §5.6, §10.1
Status:   in progress (see docs/file-ownership.md)
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.api import deps
from app.api.case_view import CaseReader, can_read_case, case_detail, case_summary
from app.api.errors import validation_error
from app.api.serializers import paginate
from app.core.audit_chain import append_event
from app.models.case import Case
from app.models.enums import IpoType, IssueType, Role
from app.models.user import User
from app.pipeline.states import CaseState

router = APIRouter()
Analyst = Annotated[User, Depends(deps.require_role(Role.ANALYST))]
Archiver = Annotated[User, Depends(deps.require_role(Role.REVIEWER, Role.ADMIN))]


class CaseCreate(BaseModel):
    issuer_name: str = Field(min_length=1, max_length=200)
    ipo_type: Literal["Mainboard", "SME"]
    issue_type: Literal["fresh", "ofs", "both"] | None = None
    appraisal_as_of: datetime            # required before extraction (design §1 principle 9)

    @field_validator("appraisal_as_of")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("appraisal_as_of needs a time zone (for example 2026-10-14T09:00:00+05:30)")
        return v


@router.get("/cases")
def list_cases(db: deps.DB, user: deps.CurrentUser, cursor: str | None = None,
               limit: Annotated[int, Query(ge=1, le=200)] = 50) -> dict:
    cases = [c for c in db.scalars(select(Case).order_by(Case.updated_at.desc())) if can_read_case(user, c)]
    page, nxt = paginate(cases, cursor, limit)
    return {"items": [case_summary(db, c) for c in page], "next_cursor": nxt}


@router.post("/cases", status_code=201)
def create_case(body: CaseCreate, db: deps.DB, user: Analyst) -> dict:
    if not body.issuer_name.strip():
        raise validation_error("issuer_name is empty", field="issuer_name")
    case = Case(issuer_name=body.issuer_name.strip(), ipo_type=IpoType(body.ipo_type),
                issue_type=IssueType(body.issue_type) if body.issue_type else None,
                appraisal_as_of=body.appraisal_as_of, created_by=deps.actor_of(user))
    db.add(case)
    db.flush()
    append_event(db, actor=deps.actor_of(user), action="case.created", record_type="case", record_id=case.id,
                 case_id=case.id, version=1,
                 after_value={"issuer_name": case.issuer_name, "ipo_type": body.ipo_type,
                              "issue_type": body.issue_type, "appraisal_as_of": body.appraisal_as_of.isoformat()})
    db.commit()
    return case_detail(db, case, user)


@router.get("/cases/{case_id}")
def get_case(case: CaseReader, db: deps.DB, user: deps.CurrentUser) -> dict:
    return case_detail(db, case, user)


class CaseArchive(BaseModel):
    reason: str | None = None


@router.post("/cases/{case_id}/archive")
def archive_case(case_id: str, body: CaseArchive, db: deps.DB, user: Archiver) -> dict:
    reason = deps.require_reason(body.reason)
    case = deps.get_case(db, case_id)
    db.refresh(case, with_for_update=True)
    if case.state == CaseState.ARCHIVED:
        deps.ensure_case_writable(case)                  # 409 case_locked: already archived
    deps.ensure_not_running(case)                        # 503 pipeline_busy: a stage is working on it
    before = case.state.value
    case.state = CaseState.ARCHIVED
    append_event(db, actor=deps.actor_of(user), action="case.archived", record_type="case", record_id=case.id,
                 version=1, case_id=case.id, reason=reason, before_value={"state": before},
                 after_value={"state": case.state.value})
    db.commit()
    return case_detail(db, case, user)
