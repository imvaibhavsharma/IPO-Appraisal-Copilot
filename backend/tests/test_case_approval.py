"""
Case approval (maker-checker) and what happens to section approvals when the outputs are generated again
(decided by the team lead, 15 Dec 2026), on a synthetic case that runs through the real API and stages 6-8.
"""

from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import audit, cases, exceptions, fields, jobs, outputs, policy, review
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.enums import ExceptionType, Severity
from app.models.exception import ExceptionRecord
from app.pipeline.states import CaseState
from tests.api_support import API_PREFIX as V
from tests.api_support import as_user, make_client, seed_case, users  # noqa: F401  (users: fixture)

RECOMMENDATION = "Recommendation"


@pytest.fixture(autouse=True)
def _fresh_jobs_and_no_libreoffice(monkeypatch):
    from app.pipeline.s8_generate import excel_recalc, exception_report, ic_note

    jobs.JOBS.clear()
    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(exception_report, "to_pdf", lambda xlsx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    yield
    jobs.JOBS.clear()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def client(engine, storage, users):  # noqa: F811
    return make_client(engine, storage, cases.router, fields.router, exceptions.router, policy.router, review.router,
                       jobs.router, outputs.router, audit.router)


@pytest.fixture
def desk(client, engine, storage, users):  # noqa: F811
    """The case with its listing conflict resolved, and the steps a reviewer takes."""
    seeded = seed_case(engine, storage, users.analyst)
    d = Desk(client, engine, users, seeded)
    d.correct("issue.listing_exchanges", action="select_candidate", candidate_id=str(seeded.suggested.id))
    return d


class Desk:
    def __init__(self, client, engine, users, seeded):  # noqa: F811
        self.client, self.engine, self.users, self.seeded = client, engine, users, seeded
        self.url = f"{V}/cases/{seeded.case.id}"

    def get(self, path, user=None):
        r = self.client.get(self.url + path, headers=as_user(user or self.users.reviewer))
        assert r.status_code == 200, r.text
        return r.json()

    def post(self, path, user, status=200, **body):
        r = self.client.post(self.url + path, headers=as_user(user), json=body)
        assert r.status_code == status, r.text
        return r.json()

    def correct(self, name, **body):
        rec = next(f for f in self.get("/fields")["items"] if f["field_name"] == name)
        return self.post(f"/fields/{rec['record_id']}/corrections", self.users.reviewer, 201,
                         base_version=rec["version"], reason="checked against the page", **body)

    def generate(self):
        job = self.post("/outputs", self.users.analyst, 202)["job_id"]
        out = self.client.get(f"{V}/jobs/{job}", headers=as_user(self.users.analyst)).json()
        assert out["status"] == "done", out
        return out

    def confirm_policy(self):
        self.post("/policy-version/confirm", self.users.reviewer, version_label="Policy v3", reason="checked")

    def sections(self) -> dict[str, dict]:
        return {s["section_name"]: s for s in self.get("/ic-note")["sections"]}

    def status(self) -> dict[str, str]:
        return {n: s["reviewer_status"] for n, s in self.sections().items() if n != RECOMMENDATION}

    def approve_sections(self, *names):
        for n, s in self.sections().items():
            if n != RECOMMENDATION and (not names or n in names) and s["reviewer_status"] != "Approved":
                self.post(f"/ic-note/sections/{s['section_id']}/approve", self.users.reviewer2,
                          base_version=s["version"])

    @property
    def version(self) -> int:
        return self.get("/ic-note")["case_version"]

    def approve(self, user=None, status=200, version=None, **body):
        return self.post("/approve", user or self.users.reviewer2, status,
                         base_version=version or self.version, **body)

    def blockers(self) -> dict[str, dict]:
        err = self.approve(status=409)["error"]
        assert err["code"] == "approval_blocked"
        return {b["code"]: b for b in err["details"]["blockers"]}

    def events(self, action) -> list[AuditEvent]:
        with Session(self.engine) as s:
            return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.seq)))

    def raise_exception(self, **kw) -> None:
        with Session(self.engine) as s:
            s.add(ExceptionRecord(case_id=self.seeded.case.id, created_by="test", linked_records=[], **kw))
            s.commit()


# --- approving the case ------------------------------------------------------------------------------------------
def test_approve_the_case(desk, users):  # noqa: F811
    desk.confirm_policy()
    desk.generate()
    desk.approve_sections()                                  # every section but the Recommendation, signed by a human
    case = desk.approve(note="Reviewed with the desk")
    assert case["state"] == "Approved" and case["current_version"]["approval_status"] == "Approved"
    assert next(s for s in case["stages"] if s["name"] == "Review")["status"] == "done"

    with Session(desk.engine) as s:
        cv = s.scalars(select(CaseVersion).order_by(CaseVersion.version_number.desc())).first()
        assert cv.approved_by == f"user:{users.reviewer2.id}" and cv.approved_at is not None
    (ev,) = desk.events("case.approved")
    assert ev.actor == f"user:{users.reviewer2.id}" and ev.reason == "Reviewed with the desk"
    assert ev.before_value == {"state": "In review", "approval_status": "Draft"}
    assert ev.after_value["manifest_hash"] == cv.manifest_hash and len(ev.after_value["sections"]) == len(desk.status())
    assert {i["status"] for i in desk.get("/outputs")["items"]} == {"Approved"}

    # read-only from here, and approved once
    assert desk.approve(status=409)["error"]["code"] == "case_locked"
    assert desk.post("/outputs", users.analyst, 409)["error"]["code"] == "case_locked"


def test_only_a_reviewer_who_did_not_make_the_case(desk, users, client, engine, storage):  # noqa: F811
    desk.confirm_policy()
    desk.generate()
    desk.approve_sections()
    for user in (users.analyst, users.ic, users.admin, users.viewer):
        assert desk.approve(user, status=403, version=1)["error"]["code"] == "forbidden"
    with Session(engine) as s:                               # a reviewer who opened the case is its maker
        s.get(Case, desk.seeded.case.id).created_by = f"user:{users.reviewer2.id}"
        s.commit()
    assert "maker" in desk.approve(status=403)["error"]["message"]
    assert desk.approve(users.reviewer)["state"] == "Approved"


def test_refusal_lists_everything_that_blocks(desk):
    assert set(desk.post("/approve", desk.users.reviewer2, 409, base_version=0)["error"]["details"]) == {"blockers"}
    desk.generate()
    desk.raise_exception(type=ExceptionType.MISSING_FIELD, severity=Severity.CRITICAL, blocking=True,
                         description="industry missing")
    desk.raise_exception(type=ExceptionType.CONFLICTING_VALUE, severity=Severity.MEDIUM, blocking=False,
                         clear_before_final=True, description="two dates")
    desk.raise_exception(type=ExceptionType.LOW_CONFIDENCE, severity=Severity.LOW, blocking=False, description="minor")
    desk.generate()
    b = desk.blockers()
    assert set(b) == {"exceptions_open", "policy_unconfirmed", "sections_not_approved"}
    assert [i["label"] for i in b["exceptions_open"]["items"]] == [        # never the one that keeps nothing in Draft
        "Critical Missing field: industry missing", "Medium Conflicting value: two dates"]
    assert all(i["id"] for i in b["exceptions_open"]["items"])
    waiting = [i["label"] for i in b["sections_not_approved"]["items"]]
    assert "Executive summary: Draft" in waiting and not any(w.startswith(RECOMMENDATION) for w in waiting)
    assert all(x["message"] for x in b.values())
    assert desk.get("", desk.users.reviewer)["state"] == "In review" and not desk.events("case.approved")


def test_a_stale_version_number_is_refused(desk):
    desk.generate()
    err = desk.approve(status=409, version=99)["error"]
    assert err["code"] == "version_conflict" and err["details"]["latest_version"] == 1


def test_outputs_must_match_the_records_being_approved(desk):
    """Approving locks the case, so nothing can be regenerated afterwards."""
    desk.confirm_policy()
    desk.generate()
    desk.approve_sections()
    desk.raise_exception(type=ExceptionType.LOW_CONFIDENCE, severity=Severity.LOW, description="minor")
    assert set(desk.blockers()) == {"outputs_out_of_date"}                    # a record changed since the freeze
    desk.generate()
    assert desk.approve()["state"] == "Approved"                              # its approvals were carried over


def test_a_policy_confirmed_after_the_outputs_needs_them_again(desk):
    desk.generate()
    desk.approve_sections()
    desk.confirm_policy()                                    # the note still prints the unconfirmed-policy conclusion
    assert set(desk.blockers()) == {"outputs_out_of_date"}


def test_a_case_that_is_not_in_review_is_not_approved(desk, engine):
    desk.confirm_policy()
    desk.generate()
    desk.approve_sections()
    for state, code, status in ((CaseState.FAILED_GENERATION, "approval_blocked", 409),
                                (CaseState.ANALYSING, "pipeline_busy", 503)):
        with Session(engine) as s:
            s.get(Case, desk.seeded.case.id).state = state
            s.commit()
        assert desk.approve(status=status)["error"]["code"] == code


# --- section approvals across versions ---------------------------------------------------------------------------
def test_unchanged_sections_keep_their_approval_in_the_next_version(desk, users):  # noqa: F811
    desk.generate()
    desk.approve_sections()
    before = desk.sections()
    desk.correct("issue.price_band_lower", action="confirm")                  # a new version of one record
    desk.generate()
    assert desk.version == 2
    after, status = desk.sections(), desk.status()
    assert set(status.values()) == {"Approved", "Changes since approval"}
    assert status["Executive summary"] == "Changes since approval"            # it prints the price band
    assert status["Board composition"] == "Approved"

    kept = [n for n, s in status.items() if s == "Approved"]
    for n in kept:                                           # the first approver and time, not the system's
        assert after[n]["approval"]["approved_by"] == "Second Reviewer"
        assert after[n]["approval"]["approved_at"] == before[n]["approval"]["approved_at"]
    assert after["Executive summary"]["changes_since_approval"][0]["label"] == "Price band (lower)"

    carried = desk.events("ic_note.approval_carried")        # one event each, naming who approved and when
    assert sorted(e.after_value["section"] for e in carried) == sorted(kept)
    e = carried[0]
    assert e.actor == "system:s8_generate" and e.case_id == desk.seeded.case.id
    assert e.after_value["approved_by"] == "Second Reviewer" and e.after_value["approved_at"]
    assert (e.after_value["from_case_version"], e.after_value["to_case_version"]) == (1, 2)


def test_a_section_never_approved_starts_as_a_draft(desk):
    desk.generate()
    desk.approve_sections("Board composition")
    desk.correct("issue.price_band_lower", action="confirm")
    desk.generate()
    status = desk.status()
    assert status.pop("Board composition") == "Approved" and set(status.values()) == {"Draft"}


def test_a_lost_approval_stays_lost_until_someone_approves(desk):
    desk.generate()
    desk.approve_sections()
    for _ in range(2):                                       # version 3 cites what version 2 did: still not approved
        desk.correct("issue.price_band_lower", action="confirm")
        desk.generate()
    assert desk.version == 3 and desk.status()["Executive summary"] == "Changes since approval"
    desk.approve_sections("Executive summary")
    assert desk.status()["Executive summary"] == "Approved"


def test_the_same_records_with_other_printed_text_need_a_new_approval(desk, monkeypatch):
    """A policy confirmation can change the eligibility statement and no record: same version, other text."""
    from app.pipeline.s7_policy import conclusion

    real = conclusion.conclude
    desk.generate()
    desk.approve_sections()
    desk.generate()
    assert set(desk.status().values()) == {"Approved"}                        # nothing changed: nothing withdrawn
    monkeypatch.setattr(conclusion, "conclude", lambda *a, **k: replace(
        real(*a, **k), text="Eligible subject to conditions"))
    desk.generate()
    changed = [n for n, s in desk.status().items() if s != "Approved"]
    assert desk.version == 1 and len(changed) == 1
    assert desk.status()[changed[0]] == "Changes since approval"
    why = desk.events("ic_note.section_withdrawn")[-1].after_value
    assert why["section"] == changed[0] and why["why"] == ["the printed text differs"]
    shown = desk.sections()[changed[0]]                                     # the screen says why, not only the trail
    assert shown["withdrawn_because"] == ["the printed text differs"] and shown["changes_since_approval"] == []
    assert all(s["withdrawn_because"] == [] for n, s in desk.sections().items() if n != changed[0])


def test_another_template_version_needs_new_approvals(desk, monkeypatch):
    from app.pipeline.s8_generate import ic_note

    desk.generate()
    desk.approve_sections()
    monkeypatch.setattr(ic_note, "TEMPLATE_VERSION", "bank-order.2")
    desk.generate()
    assert set(desk.status().values()) == {"Changes since approval"}
    assert all("the template version differs" in s["withdrawn_because"]
               for n, s in desk.sections().items() if n != RECOMMENDATION)


def test_an_edit_approved_before_the_next_run_is_not_asked_for_twice(desk, engine, users):  # noqa: F811
    desk.generate()
    s = desk.sections()["Key risks"]
    para = next(p for p in s["paragraphs"] if p["tag"] == "AI narrative")
    r = desk.client.put(f"{desk.url}/ic-note/sections/{s['section_id']}", headers=as_user(users.reviewer),
                        json={"base_version": s["version"], "reason": "clearer",
                              "paragraphs": [{"paragraph_id": para["paragraph_id"], "text": "Customers are few."}]})
    assert r.status_code == 200, r.text
    desk.approve_sections()
    desk.confirm_policy()
    assert set(desk.blockers()) == {"outputs_out_of_date"}                    # the file does not show the edit yet
    desk.generate()
    assert desk.status()["Key risks"] == "Approved"
    desk.raise_exception(type=ExceptionType.LOW_CONFIDENCE, severity=Severity.LOW, description="minor")
    desk.generate()                                                           # and into the next version
    assert desk.version == 2 and desk.status()["Key risks"] == "Approved"


def test_a_blocked_export_carries_nothing_into_a_new_version(desk, monkeypatch):
    from app.pipeline.s8_generate import excel_recalc

    desk.generate()
    desk.approve_sections()
    bad = excel_recalc.Reconciliation(checked=1, mismatches=[
        excel_recalc.Mismatch("Policy", "E5", "1", "2", "value differs")])
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: bad)
    desk.raise_exception(type=ExceptionType.LOW_CONFIDENCE, severity=Severity.LOW, description="minor")
    desk.generate()
    assert desk.version == 2 and set(desk.status().values()) == {"Changes since approval"}


def test_the_analyst_can_read_who_approved(desk, users):  # noqa: F811
    desk.generate()
    desk.approve_sections()
    desk.correct("issue.price_band_lower", action="confirm")
    desk.generate()
    items = desk.client.get(f"{desk.url}/audit-events", headers=as_user(users.analyst), params={"limit": 500}).json()
    carried = [e for e in items["items"] if e["action"] == "ic_note.approval_carried"]
    assert carried and all(e["after"]["approved_by"] == "Second Reviewer" for e in carried)
