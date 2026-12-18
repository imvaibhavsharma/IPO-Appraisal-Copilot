"""
Review endpoints: read the IC Note sections of the case's current version (facts, narrative, sources, approval
and what changed since it).

Section writes, each a new version of the section of the current case version, with the version the user saw:
- PUT (Analyst or Reviewer, with a reason): the AI narrative paragraph's text, now locked (reviewer-edited) and back
  In review; any approval lapses. Extracted and Calculated paragraphs are built from records (correct the field
  instead). The Recommendation has no paragraphs (contract: the system never recommends).
- approve (Reviewer, neither the case's maker nor the section's last editor): Approved, bound to the record versions
  the section shows; a later change to one of them marks it Changes since approval (writes.withdraw_sections).
- request-changes (Reviewer or IC member, with a note): Changes requested.

POST /cases/{id}/approve approves the case version the user saw (Reviewer, not the case's maker), and the case is then
read-only. It is refused with the full list of what still blocks it (pipeline/s8_generate/approval.py).

Inputs:   HTTP requests, DB session
Outputs:  { case_id, case_version, template_version, simulated, simulated_label, sections: IcNoteSection[] }
Tests:    tests/test_api_read.py; tests/test_api_writes.py (edit, approve, maker-checker, withdrawn by a correction);
          tests/test_case_approval.py
Design:   docs/design.md §4.9, §4.10, §5.4
Status:   done (see docs/file-ownership.md)
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select

from app.api import deps, writes
from app.api.case_view import CaseReader, case_detail
from app.api.errors import approval_blocked, bad_request, not_found, validation_error
from app.api.record_views import RECOMMENDATION, RecordContext, paragraph_id, ic_note_section, latest_sections
from app.api.serializers import CaseContext, actor_display, users_by_id
from app.core.audit_chain import append_event
from app.models.base import utcnow
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.enums import ApprovalStatus, Role, SectionReviewStatus
from app.models.ic_note_section import IcNoteSection
from app.models.user import User
from app.pipeline.s8_generate import approval
from app.pipeline.states import CaseState
from app.pipeline.s8_generate.stamping import SIMULATED

router = APIRouter()
Editor = Annotated[User, Depends(deps.require_role(Role.ANALYST, Role.REVIEWER))]
Reviewer = Annotated[User, Depends(deps.require_role(Role.REVIEWER))]
Commenter = Annotated[User, Depends(deps.require_role(Role.REVIEWER, Role.IC_MEMBER))]
SIMULATED_LABEL = SIMULATED


@router.get("/cases/{case_id}/ic-note")
def get_ic_note(case: CaseReader, db: deps.DB, user: deps.CurrentUser) -> dict:
    from app.pipeline.s8_generate.ic_note import TEMPLATE_VERSION

    ctx = CaseContext(db, case.id)
    simulated = any(d.simulated for d in ctx.documents.values())
    cv = db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id)
                    .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    users = users_by_id(db)
    rc = RecordContext(ctx, user)
    sections = [] if cv is None else [ic_note_section(s, rc, lambda a: actor_display(a, users)[0])
                                      for s in latest_sections(db, case.id, cv.id)]
    return {"case_id": str(case.id), "case_version": cv.version_number if cv else None,
            "template_version": case.template_version or TEMPLATE_VERSION, "simulated": simulated,
            "simulated_label": SIMULATED_LABEL if simulated else None, "sections": sections}


# --- section writes --------------------------------------------------------------------------------------------
class ParagraphIn(BaseModel):
    paragraph_id: str
    text: str


class SectionEdit(BaseModel):
    base_version: int
    paragraphs: list[ParagraphIn]
    reason: str | None = None


class SectionApprove(BaseModel):
    base_version: int
    note: str | None = None


class SectionChanges(BaseModel):
    base_version: int
    note: str | None = None


def _section(db: deps.DB, case_id: str, section_id: str, base_version: int) -> tuple[Case, IcNoteSection]:
    """The case (writable, not running) and the latest version of one of its current sections."""
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    try:
        s = writes.latest_section(db, case.id, uuid.UUID(section_id))
    except ValueError:
        s = None
    if s is None:
        raise not_found("IC Note section", section_id)
    cv = db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id)
                    .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if cv is None or s.case_version_id != cv.id:
        raise bad_request("This section belongs to an earlier case version; open the current IC Note")
    deps.check_base_version(s.version, base_version)
    return case, s


def _write(db: deps.DB, case: Case, prev: IcNoteSection, actor: str, action: str, reason: str | None,
           user: User | None = None, **changes) -> dict:
    row = writes.new_version(prev, actor, **changes)
    db.add(row)
    db.flush()
    append_event(db, actor=actor, action=action, record_type="ic_note_section", record_id=prev.record_id,
                 version=row.version, case_id=case.id, reason=reason,
                 before_value={"reviewer_status": prev.reviewer_status.value, "narrative": prev.narrative or None},
                 after_value={"section": prev.section_name, "reviewer_status": row.reviewer_status.value,
                              "narrative": row.narrative or None, "locked": row.locked,
                              "approved_record_versions": row.approved_record_versions})
    db.commit()
    users = users_by_id(db)
    return ic_note_section(row, RecordContext(CaseContext(db, case.id), user), lambda a: actor_display(a, users)[0])


@router.put("/cases/{case_id}/ic-note/sections/{section_id}")
def edit_section(case_id: str, section_id: str, body: SectionEdit, user: Editor, db: deps.DB) -> dict:
    case, s = _section(db, case_id, section_id, body.base_version)
    reason = deps.require_reason(body.reason)
    if s.section_name == RECOMMENDATION:
        raise validation_error("The Recommendation is written and signed by a human outside the generated note; "
                               "it is never stored as section text", field="section_id")
    narrative_id = paragraph_id(s, "AI narrative")
    for p in body.paragraphs:
        if p.paragraph_id in (paragraph_id(s, "Extracted"), paragraph_id(s, "Calculated")):
            raise validation_error("Extracted and Calculated paragraphs are built from records; correct the field "
                                   "instead", field="paragraphs", paragraph_id=p.paragraph_id)
        if p.paragraph_id != narrative_id or not s.narrative:
            raise validation_error("Unknown paragraph for this section", field="paragraphs",
                                   paragraph_id=p.paragraph_id)
    if len(body.paragraphs) != 1 or not body.paragraphs[0].text.strip():
        raise validation_error("Send the narrative paragraph once, with its new text", field="paragraphs")
    return _write(db, case, s, deps.actor_of(user), "ic_note.section_edited", reason, user,
                  narrative=body.paragraphs[0].text.strip(), narrative_template=None, locked=True,
                  reviewer_status=SectionReviewStatus.IN_REVIEW, approved_by=None, approved_at=None,
                  approved_record_versions=None)


@router.post("/cases/{case_id}/ic-note/sections/{section_id}/approve")
def approve_section(case_id: str, section_id: str, body: SectionApprove, user: Reviewer, db: deps.DB) -> dict:
    case, s = _section(db, case_id, section_id, body.base_version)
    deps.ensure_not_maker(user, case.created_by, "this case")
    deps.ensure_not_maker(user, s.created_by, "this section's text")
    if s.reviewer_status == SectionReviewStatus.APPROVED:
        raise bad_request("The section is already approved")
    bound = [{"record_id": str(r["record_id"]), "version": r["version"]}
             for r in [*(s.verified_facts or ()), *(s.calculated_facts or ())]]
    return _write(db, case, s, deps.actor_of(user), "ic_note.section_approved", (body.note or "").strip() or None,
                  user,
                  reviewer_status=SectionReviewStatus.APPROVED, approved_by=deps.actor_of(user), approved_at=utcnow(),
                  approved_record_versions=bound)


@router.post("/cases/{case_id}/ic-note/sections/{section_id}/request-changes")
def request_changes(case_id: str, section_id: str, body: SectionChanges, user: Commenter, db: deps.DB) -> dict:
    case, s = _section(db, case_id, section_id, body.base_version)
    note = deps.require_reason(body.note, "note")
    return _write(db, case, s, deps.actor_of(user), "ic_note.changes_requested", note, user,
                  reviewer_status=SectionReviewStatus.CHANGES_REQUESTED, approved_by=None, approved_at=None,
                  approved_record_versions=None)


# --- case approval ---------------------------------------------------------------------------------------------
class CaseApprove(BaseModel):
    base_version: int                                 # the case version number the user saw
    note: str | None = None


@router.post("/cases/{case_id}/approve")
def approve_case(case_id: str, body: CaseApprove, user: Reviewer, db: deps.DB) -> dict:
    case = deps.get_case(db, case_id)
    db.refresh(case, with_for_update=True)            # two approvals at once: the second finds it locked
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    deps.ensure_not_maker(user, case.created_by, "this case")
    cv = approval.current_version(db, case.id)
    if cv is not None:
        deps.check_base_version(cv.version_number, body.base_version)
    if blocking := approval.blockers(db, case):
        raise approval_blocked(blocking)
    before = {"state": case.state.value, "approval_status": cv.approval_status.value}
    case.state = CaseState.APPROVED
    cv.approval_status, cv.approved_by, cv.approved_at = ApprovalStatus.APPROVED, deps.actor_of(user), utcnow()
    append_event(db, actor=deps.actor_of(user), action="case.approved", record_type="case", record_id=case.id,
                 version=cv.version_number, case_id=case.id, reason=(body.note or "").strip() or None,
                 before_value=before,
                 after_value={"state": case.state.value, "approval_status": cv.approval_status.value,
                              "version_number": cv.version_number, "manifest_hash": cv.manifest_hash,
                              "sections": [{"section": s.section_name, "record_id": str(s.record_id),
                                            "version": s.version} for s in approval.sections_of(db, cv)
                                           if s.section_name != RECOMMENDATION]})
    db.commit()
    return case_detail(db, case, user)
