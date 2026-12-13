"""
Review endpoints: read the IC Note sections of the case's current version (facts, narrative, sources, approval
and what changed since it).

Section edit, approve (Reviewer, not the maker) and request-changes are added with the writes (Step 4).

Inputs:   HTTP requests, DB session
Outputs:  { case_id, case_version, template_version, simulated, simulated_label, sections: IcNoteSection[] }
Tests:    tests/test_api_read.py; approval bound to record versions, changed input withdraws approval (Step 4)
Design:   docs/design.md §4.9, §4.10, §5.4
Status:   in progress (see docs/file-ownership.md)
"""

from fastapi import APIRouter
from sqlalchemy import select

from app.api import deps
from app.api.case_view import CaseReader
from app.api.record_views import RecordContext, ic_note_section, latest_sections
from app.api.serializers import CaseContext, actor_display, users_by_id
from app.models.case_version import CaseVersion

router = APIRouter()
SIMULATED_LABEL = "Simulated data"


@router.get("/cases/{case_id}/ic-note")
def get_ic_note(case: CaseReader, db: deps.DB) -> dict:
    from app.pipeline.s8_generate.ic_note import TEMPLATE_VERSION

    ctx = CaseContext(db, case.id)
    simulated = any(d.simulated for d in ctx.documents.values())
    cv = db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id)
                    .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    users = users_by_id(db)
    rc = RecordContext(ctx)
    sections = [] if cv is None else [ic_note_section(s, rc, lambda a: actor_display(a, users)[0])
                                      for s in latest_sections(db, case.id, cv.id)]
    return {"case_id": str(case.id), "case_version": cv.version_number if cv else None,
            "template_version": case.template_version or TEMPLATE_VERSION, "simulated": simulated,
            "simulated_label": SIMULATED_LABEL if simulated else None, "sections": sections}
