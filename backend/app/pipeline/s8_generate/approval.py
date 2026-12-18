"""
Approvals: what still blocks approving a case, and what happens to section approvals when outputs are generated
again (decided by the team lead, 15 Dec 2026).

blockers() lists everything that stops a case from being approved, so a reviewer sees it all at once:
- the outputs do not match the case: nothing generated, the last export was blocked, or something they print changed
  since. An approved case is read-only, so its files cannot be refreshed afterwards.
- an open exception that keeps the outputs in Draft (freeze.draft_reasons: Critical, blocking, or to be cleared
  before final, which covers every conflict, Excel mismatch, narrative guard and stale narrative).
- the policy version is not confirmed for the rules in use.
- a section is not approved. The Recommendation is exempt: a human writes and signs it outside the system.
Who may approve is checked in the API (maker-checker).

settle() runs after every generation. A section approval holds only while all three stay as they were approved: the
record versions the section cites, the text it prints and the template version.
- New case version, all three hold: the approval is carried over with the first approver and time, and one audit event
  per section says so. Anything differs: Changes since approval, with the reason in the audit event.
- Same case version, other text or template (for example the eligibility statement after the policy is confirmed): the
  approval is withdrawn.
- The text compared is the IC Note's own, section by section: the file the reviewer had at approval against the new
  one. A section record does not hold all a section prints (rule statuses, the eligibility statement, page lists).
  A reviewer-edited narrative is compared by its stored text: an edit may be approved before it is in a file.
- No file to compare with (the export was blocked) means the approval cannot be shown to hold: it is not carried.

Inputs:   DB session, case ID, storage
Outputs:  list of blockers; new IC Note Section versions and their audit events
Tests:    tests/test_case_approval.py
Design:   docs/design.md §4.10, §9.2, §10.1, §14
Status:   done (see docs/file-ownership.md)
"""

import io
import re
import uuid
from dataclasses import dataclass
from typing import Any

from docx import Document as Docx
from docx.table import Table
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.hashing import manifest_hash
from app.core.storage import Storage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.enums import SectionReviewStatus
from app.models.exception import ExceptionRecord
from app.models.ic_note_section import IcNoteSection
from app.models.user import User
from app.pipeline.s7_policy import confirmation
from app.pipeline.s7_policy.loader import load_rules
from app.pipeline.s7_policy.records import board_of
from app.pipeline.s8_generate.freeze import Frozen, _latest, build_manifest, draft_reasons
from app.pipeline.states import CaseState

ACTOR = "system:s8_generate"
HUMAN_ONLY = "Recommendation"                          # written and signed outside the system (record_views.py)
CARRIED, WITHDRAWN = "ic_note.approval_carried", "ic_note.section_withdrawn"
APPROVED, CHANGED = SectionReviewStatus.APPROVED, SectionReviewStatus.CHANGES_SINCE_APPROVAL
RECORDS, TEXT, TEMPLATE = ("the record versions differ", "the printed text differs", "the template version differs")
EARLIER, NO_NOTE = "the approval was already withdrawn", "no IC Note to compare with: the export was blocked"
_RUNS = ("outputs.generated", "outputs.blocked")
_PRINTED_ONLY = (confirmation.ACTION, "ic_note.section_edited")     # change what is printed and not the manifest


def current_version(session: Session, case_id: Any) -> CaseVersion | None:
    return session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                           .order_by(CaseVersion.version_number.desc()).limit(1)).first()


def sections_of(session: Session, cv: CaseVersion) -> list[IcNoteSection]:
    """The latest version of each section of one case version, in the note's order."""
    latest: dict[Any, IcNoteSection] = {}
    for s in session.scalars(select(IcNoteSection).where(IcNoteSection.case_version_id == cv.id)
                             .order_by(IcNoteSection.version)):
        latest[s.record_id] = s
    return sorted(latest.values(), key=lambda s: s.order)


# --- blockers ------------------------------------------------------------------------------------------------
def _blocker(code: str, message: str, items: list[tuple[Any, str]] = ()) -> dict[str, Any]:
    return {"code": code, "message": message, "items": [{"id": str(i), "label": label} for i, label in items]}


def _out_of_date(session: Session, case: Case, cv: CaseVersion) -> str | None:
    """Why the last generated files are not what the case says now, or None."""
    run = session.scalars(select(AuditEvent).where(AuditEvent.record_id == cv.id, AuditEvent.action.in_(_RUNS))
                          .order_by(AuditEvent.seq.desc()).limit(1)).first()
    if run is None or run.action == "outputs.blocked":
        return f"Version {cv.version_number} has no IPO Working and IC Note: generate the outputs"
    if manifest_hash(build_manifest(session, case.id)) != cv.manifest_hash:
        return f"Records changed since version {cv.version_number} was generated: generate the outputs again"
    later = session.scalars(select(AuditEvent.seq).where(AuditEvent.case_id == case.id, AuditEvent.seq > run.seq,
                                                         AuditEvent.action.in_(_PRINTED_ONLY)).limit(1)).first()
    if later is not None:
        return ("The policy was confirmed or a section edited after the outputs were generated: generate them again")
    return None


def blockers(session: Session, case: Case) -> list[dict[str, Any]]:
    """Everything that stops the case from being approved; empty when nothing does."""
    cv = current_version(session, case.id)
    if cv is None:
        return [_blocker("outputs_out_of_date", "No outputs yet: generate them first")]
    out = []
    if case.state != CaseState.IN_REVIEW:
        out.append(_blocker("not_in_review", f"The case is {case.state.value}; only a case In review is approved"))
    if why := _out_of_date(session, case, cv):
        out.append(_blocker("outputs_out_of_date", why))
    open_ = draft_reasons(Frozen(cv, [], [], [], _latest(session, ExceptionRecord, case.id)))
    if open_:
        out.append(_blocker("exceptions_open", f"{len(open_)} open exception(s) must be cleared first", [
            (e.record_id, f"{e.severity.value} {e.type.value}: {e.description}") for e in open_]))
    if not confirmation.is_confirmed(session, case.id, load_rules(board=board_of(case))):
        out.append(_blocker("policy_unconfirmed", "The policy version is not confirmed for the rules in use"))
    waiting = [s for s in sections_of(session, cv) if s.section_name != HUMAN_ONLY and s.reviewer_status != APPROVED]
    if waiting:
        out.append(_blocker("sections_not_approved", f"{len(waiting)} IC Note section(s) are not approved", [
            (s.record_id, f"{s.section_name}: {s.reviewer_status.value}") for s in waiting]))
    return out


# --- section approvals across generations ----------------------------------------------------------------------
@dataclass(frozen=True)
class Note:
    """What one IC Note file prints: its template version and the lines under each section heading."""

    template_version: str | None
    sections: dict[str, list[str]]

    def text(self, name: str, *, edited: bool) -> list[str] | None:
        """edited: the narrative is a reviewer's, compared by its stored text instead."""
        lines = self.sections.get(name)
        if lines is None or not edited:
            return lines
        return [x for x in lines if not x.endswith("[AI narrative]") and not x.startswith("Edited by a reviewer")]


def read_note(docx: bytes) -> Note:
    template, sections, name = None, {}, None
    from app.pipeline.s8_generate.ic_note import SECTION_MARK

    for block in Docx(io.BytesIO(docx)).iter_inner_content():
        if isinstance(block, Table):
            rows = [" | ".join(c.text for c in r.cells) for r in block.rows]
            template = next((r.split(" | ", 1)[1] for r in rows if r.startswith("Template version | ")), template)
            if name is not None:
                sections[name] += rows
        elif block.text.startswith(SECTION_MARK) and block.text.endswith("]"):     # the desk's layout: a hidden mark
            name = block.text[len(SECTION_MARK):-1]
            sections[name] = []
        elif block.style is not None and block.style.name == "Heading 1" and re.fullmatch(r"\d+\. .+", block.text):
            heading = re.fullmatch(r"\d+\. (.+)", block.text)
            name = heading.group(1) if heading else block.text      # the appendix has no number and no section record
            sections[name] = []
        elif name is not None and block.text:
            sections[name].append(block.text)
    return Note(template, sections)


class _Notes:
    """The case's generated IC Note files, read once each."""

    def __init__(self, session: Session, storage: Storage, case_id: Any):
        self.session, self.storage, self.case_id, self._read = session, storage, case_id, {}

    def of(self, cv_id: Any, *, before: int | None = None) -> Note | None:
        """The note of the version's last run (before an event's seq, if given); None when that run stored none."""
        q = select(AuditEvent).where(AuditEvent.record_id == cv_id, AuditEvent.action.in_(_RUNS))
        if before is not None:
            q = q.where(AuditEvent.seq < before)
        run = self.session.scalars(q.order_by(AuditEvent.seq.desc()).limit(1)).first()
        sha = ((run.after_value or {}).get("files") or {}).get("docx") if run is not None else None
        if sha is None:
            return None
        key = f"outputs/{self.case_id}/v{run.after_value['version_number']}/{sha[:16]}-ic_note.docx"
        if key not in self._read:
            self._read[key] = read_note(self.storage.get(key)) if self.storage.exists(key) else None
        return self._read[key]


def _versions(refs: Any) -> set[tuple[str, int]]:
    return {(str(r.get("record_id")), r.get("version")) for r in refs or ()}


def _differences(prior: IcNoteSection, now: IcNoteSection, then: Note | None, new: Note | None) -> list[str]:
    """What is no longer as approved. prior: the approved section; then: the note its approver had."""
    if then is None or new is None:
        return [NO_NOTE]
    edited = prior.locked and now.locked
    out = []
    if _versions(prior.approved_record_versions) != _versions([*(now.verified_facts or ()),
                                                               *(now.calculated_facts or ())]):
        out.append(RECORDS)
    name = now.section_name
    if then.text(name, edited=edited) != new.text(name, edited=edited) or (edited and prior.narrative != now.narrative):
        out.append(TEXT)
    if then.template_version != new.template_version:
        out.append(TEMPLATE)
    return out


def _next(s: IcNoteSection, **changes: Any) -> IcNoteSection:
    cols = {a.key: getattr(s, a.key) for a in sa_inspect(IcNoteSection).column_attrs
            if a.key not in ("id", "version", "created_at", "created_by")}
    return IcNoteSection(**{**cols, **changes}, version=s.version + 1, created_by=ACTOR)


def settle(session: Session, storage: Storage, case_id: Any) -> dict[str, list[str]]:
    """After a generation: carry over the approvals that still hold, withdraw the others. The caller commits.
    Returns the section names by what happened: {"carried", "withdrawn"}."""
    out: dict[str, list[str]] = {"carried": [], "withdrawn": []}
    cv = current_version(session, case_id)
    if cv is None:
        return out
    earlier = session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id,
                                                        CaseVersion.version_number < cv.version_number)
                              .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    before = {s.section_name: s for s in sections_of(session, earlier)} if earlier is not None else {}
    number = {c.id: c.version_number for c in (cv, earlier) if c is not None}
    notes = _Notes(session, storage, case_id)
    new = notes.of(cv.id)

    for s in sections_of(session, cv):
        fresh = s.version == 1 and s.reviewer_status == SectionReviewStatus.DRAFT       # just stored by this version
        prior = before.get(s.section_name) if fresh else s
        if prior is None or prior.approved_by is None or prior.reviewer_status not in (APPROVED, CHANGED):
            continue
        if not fresh and (s.reviewer_status != APPROVED or new is None):     # withdrawn already, or nothing new to compare
            continue
        why = [EARLIER] if prior.reviewer_status == CHANGED else _differences(
            prior, s, notes.of(prior.case_version_id, before=_approved_at_seq(session, prior)), new)
        if not why and not fresh:
            continue
        status = CHANGED if why else APPROVED
        row = _next(s, reviewer_status=status, approved_by=prior.approved_by, approved_at=prior.approved_at,
                    approved_record_versions=prior.approved_record_versions)
        session.add(row)
        session.flush()
        append_event(session, actor=ACTOR, action=WITHDRAWN if why else CARRIED, record_type="ic_note_section",
                     record_id=row.record_id, version=row.version, case_id=case_id,
                     before_value={"reviewer_status": s.reviewer_status.value},
                     after_value={"section": s.section_name, "reviewer_status": status.value,
                                  "approved_by": _name(session, prior.approved_by),
                                  "approved_at": prior.approved_at.isoformat() if prior.approved_at else None,
                                  "from_case_version": number[prior.case_version_id],
                                  "to_case_version": cv.version_number, **({"why": why} if why else {})})
        out["withdrawn" if why else "carried"].append(s.section_name)
    return out


def _approved_at_seq(session: Session, s: IcNoteSection) -> int | None:
    return session.scalars(select(AuditEvent.seq).where(
        AuditEvent.record_id == s.record_id, AuditEvent.action.in_(("ic_note.section_approved", CARRIED)))
        .order_by(AuditEvent.seq.desc()).limit(1)).first()


def _name(session: Session, actor: str) -> str:
    try:
        user = session.get(User, uuid.UUID(actor.removeprefix("user:")))
    except ValueError:
        user = None
    return user.name if user is not None else actor
