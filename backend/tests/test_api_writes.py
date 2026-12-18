"""
API Step 4: the writes. Field corrections (with the re-run of stages 6-7 and what it affected), exception resolve
and accept-as-risk, IC Note section edit / approve / request-changes (maker-checker, withdrawn by a correction),
amount tested (re-evaluated policy checks) and a recorded deviation.

Every write is a new version with a mandatory reason and the version the user saw (409 when stale); the case's
seeded and generated records come from the real pipeline (tests/api_support.seed_case, run_generate).
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import cases, exceptions, fields, policy, review, writes
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.enums import ExceptionType, RuleStatus, Severity
from app.models.exception import ExceptionRecord
from tests.api_support import API_PREFIX, as_user, make_client, seed_case, users  # noqa: F401

V = API_PREFIX
MOCKS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks"


def _mock(name: str) -> dict:
    return json.loads((MOCKS / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _no_libreoffice(monkeypatch):
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def client(engine, storage, users):  # noqa: F811
    return make_client(engine, storage, cases.router, fields.router, exceptions.router, review.router, policy.router)


@pytest.fixture
def seeded(engine, storage, users):  # noqa: F811
    return seed_case(engine, storage, users.analyst)


@pytest.fixture
def generated(engine, storage, seeded):
    from app.pipeline import orchestrator

    with Session(engine, expire_on_commit=False) as s:
        orchestrator.run_generate(s, storage, seeded.case.id, generated_at=datetime(2026, 12, 13, tzinfo=UTC))
        s.commit()
    return seeded


def _field(client, case_id, name, user, basis="Consolidated") -> dict:
    items = client.get(f"{V}/cases/{case_id}/fields?basis={basis}", headers=as_user(user)).json()["items"]
    return next(f for f in items if f["field_name"] == name)


def _correct(client, case_id, rec, user, **body):
    return client.post(f"{V}/cases/{case_id}/fields/{rec['record_id']}/corrections", headers=as_user(user),
                       json={"base_version": rec["version"], **body})


def _actions(engine, case_id) -> list[str]:
    with Session(engine) as s:
        return list(s.scalars(select(AuditEvent.action).where(AuditEvent.case_id == case_id).order_by(AuditEvent.seq)))


# --- field corrections -------------------------------------------------------------------------------------------
def test_select_candidate_resolves_a_conflict(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    rec = _field(client, cid, "issue.listing_exchanges", users.reviewer)
    assert rec["validation_status"] == "Conflict" and rec["value"] is None
    pick = {"action": "select_candidate", "candidate_id": str(seeded.suggested.id), "reason": "RHP is authoritative"}

    assert _correct(client, cid, rec, users.analyst, **pick).status_code == 403          # a Conflict needs a Reviewer
    stale = _correct(client, cid, {**rec, "version": rec["version"] - 1}, users.reviewer, **pick)
    assert stale.status_code == 409 and stale.json()["error"]["details"]["latest_version"] == rec["version"]
    no_reason = _correct(client, cid, rec, users.reviewer, **{**pick, "reason": "  "})
    assert no_reason.status_code == 422 and no_reason.json()["error"]["code"] == "reason_required"
    foreign = _correct(client, cid, rec, users.reviewer, **{**pick, "candidate_id": str(uuid.uuid4())})
    assert foreign.status_code == 400

    r = _correct(client, cid, rec, users.reviewer, **pick)
    assert r.status_code == 201, r.text
    f, affected = r.json()["field"], r.json()["affected"]
    assert f["version"] == rec["version"] + 1 and f["record_id"] == rec["record_id"]
    assert f["validation_status"] == "Reviewer-confirmed" and f["value"] == ["BSE", "NSE"]    # the suggested one
    assert f["chosen_candidate_id"] == str(seeded.suggested.id) and f["source"]["page_index"] == 1
    assert set(affected) == {"metrics", "rules", "sections_withdrawn", "exceptions_resolved"}
    assert len(affected["exceptions_resolved"]) == 1
    exc = client.get(f"{V}/cases/{cid}/exceptions?type=Conflicting value", headers=as_user(users.reviewer)).json()
    assert exc["items"][0]["status"] == "Resolved" and exc["items"][0]["rationale"] == "RHP is authoritative"
    assert "field.select_candidate" in _actions(engine, cid)

    again = _correct(client, cid, rec, users.reviewer, **pick)                    # saw the old version: refused
    assert again.status_code == 409


def test_choosing_another_reading_is_an_override(client, seeded, users):  # noqa: F811
    cid = seeded.case.id
    rec = _field(client, cid, "issue.listing_exchanges", users.reviewer)
    other = next(c for c in client.get(f"{V}/cases/{cid}/fields/{rec['record_id']}/candidates",
                                       headers=as_user(users.reviewer)).json()["items"] if not c["suggested"])
    r = _correct(client, cid, rec, users.reviewer, action="select_candidate", candidate_id=other["candidate_id"],
                 reason="The exchange's own notice lists BSE only")
    assert r.json()["field"]["validation_status"] == "Overridden" and r.json()["field"]["value"] == ["BSE"]


def test_correct_and_confirm(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    rec = _field(client, cid, "shareholding.pre_issue_shares", users.analyst)
    assert _correct(client, cid, rec, users.analyst, action="correct", value=57282200.0,
                    reason="x").status_code == 422                                     # numbers are strings
    assert _correct(client, cid, rec, users.analyst, action="correct", value="lots",
                    reason="x").status_code == 422
    assert _correct(client, cid, rec, users.analyst, action="correct", value="57282200", reason="x",
                    source={"document_id": str(uuid.uuid4())}).status_code == 400   # not a document of this case
    assert _correct(client, cid, rec, users.ic, action="confirm", reason="x").status_code == 403

    r = _correct(client, cid, rec, users.analyst, action="correct", value="5,72,82,200", reason="Per the addendum",
                 source={"document_id": str(seeded.docs["rhp"].id), "page_index": 2, "page_label": "3",
                         "section": "Capital structure", "bbox": [1, 2, 3, 4]})
    assert r.status_code == 201, r.text
    f = r.json()["field"]
    assert f["validation_status"] == "Reviewer-entered" and f["value"] == "57282200" and f["confidence"] is None
    assert f["source"]["page_label"] == "3" and f["source"]["bbox"] == [1.0, 2.0, 3.0, 4.0]
    assert f["chosen_candidate_id"] is None and f["note"] == "Per the addendum"

    # the resolver keeps a human status: re-resolving does not undo the correction
    from app.pipeline.s5_validate.resolver import resolve_case
    with Session(engine) as s:
        resolve_case(s, cid)
        s.commit()
    assert _field(client, cid, "shareholding.pre_issue_shares", users.analyst)["value"] == "57282200"

    pat = _field(client, cid, "financial.pat", users.analyst)
    c = _correct(client, cid, pat, users.analyst, action="confirm", reason="Checked against the RHP")
    assert c.status_code == 201 and c.json()["field"]["validation_status"] == "Reviewer-confirmed"
    assert c.json()["field"]["value"] == pat["value"]

    conflict = _field(client, cid, "issue.listing_exchanges", users.reviewer)
    nothing = _correct(client, cid, conflict, users.reviewer, action="confirm", reason="x")
    assert nothing.status_code == 422                                            # no value to confirm


def test_a_value_typed_into_a_missing_field_gets_its_unit(client, engine, seeded, users):  # noqa: F811
    """A missing field has no unit; without one ₹21 crore would print as bare digits on screen and in the IC Note."""
    from app.models.enums import Availability, ReportingBasis, ValidationStatus
    from app.models.extracted_field import ExtractedField

    with Session(engine) as s:
        for name in ("valuation.gmp_per_share", "issue.lot_size", "issue.fresh_issue_amount"):
            s.add(ExtractedField(case_id=seeded.case.id, field_name=name, version=1, created_by="system:test",
                                 reporting_basis=ReportingBasis.NOT_APPLICABLE,
                                 availability=Availability.NOT_AVAILABLE_CRITICAL,
                                 validation_status=ValidationStatus.EXTRACTED))
        s.commit()
    for name, typed, unit, shown in (("valuation.gmp_per_share", "21", "INR_per_share", "₹21.00"),
                                     ("issue.lot_size", "2100", "shares", "2,100"),
                                     ("issue.fresh_issue_amount", "210000000", "INR", "₹21.00 crore")):
        rec = _field(client, seeded.case.id, name, users.reviewer)
        assert rec["value"] is None and rec["unit"] == unit                # tells the reviewer what to type
        r = _correct(client, seeded.case.id, rec, users.reviewer, action="correct", value=typed, reason="Addendum")
        assert r.status_code == 201, r.text
        assert (r.json()["field"]["unit"], r.json()["field"]["display_value"]) == (unit, shown)


def test_typed_text_never_replaces_a_table_of_rows(client, engine, seeded, users):  # noqa: F811
    """Directors, ratings, peers and anchor allocations hold rows: text in their place would lose every column."""
    from app.models.extracted_field import ExtractedField

    rec = _field(client, seeded.case.id, "issue.listing_exchanges", users.reviewer)
    with Session(engine) as s:
        old = s.scalars(select(ExtractedField).where(ExtractedField.record_id == uuid.UUID(rec["record_id"]))).one()
        row = writes.new_version(old, "system:test")
        row.value = [{"name": "A Director", "din": "01234567"}]
        s.add(row)
        s.commit()
    rec = _field(client, seeded.case.id, "issue.listing_exchanges", users.reviewer)
    r = _correct(client, seeded.case.id, rec, users.reviewer, action="correct", value=["[object Object]"],
                 reason="typo")
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error", r.text
    assert "table" in r.json()["error"]["message"]
    assert _field(client, seeded.case.id, "issue.listing_exchanges", users.reviewer)["version"] == rec["version"]


def test_a_correction_reruns_downstream_and_withdraws_approved_sections(client, engine, generated, users):  # noqa: F811
    cid = generated.case.id
    note = client.get(f"{V}/cases/{cid}/ic-note", headers=as_user(users.reviewer)).json()
    pat = _field(client, cid, "financial.pat", users.reviewer)
    bound = next(s for s in note["sections"] if any(v["record_id"] == pat["record_id"] for v in s["verified_facts"]))
    ok = client.post(f"{V}/cases/{cid}/ic-note/sections/{bound['section_id']}/approve", headers=as_user(users.reviewer),
                     json={"base_version": bound["version"]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["reviewer_status"] == "Approved" and ok.json()["approval"]["approved_by"]

    r = _correct(client, cid, pat, users.analyst, action="correct", value="408800000", reason="Restated figure")
    assert r.status_code == 201, r.text
    affected = r.json()["affected"]
    assert affected["metrics"] > 0                                   # PAT feeds the earnings metrics
    assert bound["section_name"] in affected["sections_withdrawn"]
    after = next(s for s in client.get(f"{V}/cases/{cid}/ic-note", headers=as_user(users.reviewer)).json()["sections"]
                 if s["section_id"] == bound["section_id"])
    assert after["reviewer_status"] == "Changes since approval"
    assert any(c["record_id"] == pat["record_id"] for c in after["changes_since_approval"])
    assert "ic_note.section_withdrawn" in _actions(engine, cid)


def test_corrections_respect_case_state(client, engine, seeded, users):  # noqa: F811
    from app.models.case import Case
    from app.pipeline.states import CaseState

    rec = _field(client, seeded.case.id, "financial.pat", users.analyst)
    for state, code in [(CaseState.ANALYSING, 503), (CaseState.APPROVED, 409)]:
        with Session(engine) as s:
            s.get(Case, seeded.case.id).state = state
            s.commit()
        assert _correct(client, seeded.case.id, rec, users.analyst, action="confirm",
                        reason="x").status_code == code


# --- exceptions ----------------------------------------------------------------------------------------------------
def _exception(engine, case_id, type_, *, blocking: bool, severity=Severity.HIGH) -> str:
    with Session(engine) as s:
        e = ExceptionRecord(case_id=case_id, type=type_, severity=severity, blocking=blocking,
                            description=f"test {type_.value}", created_by="system:test")
        s.add(e)
        s.commit()
        return str(e.record_id)


def _resolve(client, case_id, exc_id, user, **body):
    return client.post(f"{V}/cases/{case_id}/exceptions/{exc_id}/resolve", headers=as_user(user),
                       json={"base_version": 1, **body})


def test_resolve_and_accept_as_risk(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    acct = _exception(engine, cid, ExceptionType.ACCOUNTING_CHECK_FAILED, blocking=True)
    missing = _exception(engine, cid, ExceptionType.MISSING_FIELD, blocking=True, severity=Severity.CRITICAL)
    guard = _exception(engine, cid, ExceptionType.CALCULATION_GUARD, blocking=False, severity=Severity.MEDIUM)
    excel = _exception(engine, cid, ExceptionType.EXCEL_MISMATCH, blocking=True, severity=Severity.CRITICAL)
    conflict = client.get(f"{V}/cases/{cid}/exceptions?type=Conflicting value",
                          headers=as_user(users.reviewer)).json()["items"][0]["exception_id"]

    assert _resolve(client, cid, acct, users.analyst, action="resolve", rationale="x").status_code == 403
    assert _resolve(client, cid, acct, users.reviewer, action="resolve",
                    rationale=" ").json()["error"]["code"] == "reason_required"
    assert _resolve(client, cid, acct, users.reviewer, action="resolve", rationale="x",
                    base_version=2).status_code == 409
    assert _resolve(client, cid, str(uuid.uuid4()), users.reviewer, action="resolve", rationale="x").status_code == 404
    c = _resolve(client, cid, conflict, users.reviewer, action="resolve", rationale="x")
    assert c.status_code == 422 and c.json()["error"]["details"]["field_record_id"]      # via select_candidate
    assert _resolve(client, cid, missing, users.reviewer, action="accept_as_risk", rationale="x").status_code == 422
    assert _resolve(client, cid, excel, users.reviewer, action="accept_as_risk", rationale="x").status_code == 422

    r = _resolve(client, cid, acct, users.reviewer, action="accept_as_risk", rationale="Known restatement difference")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == set(_mock("exceptions.json")["items"][0])
    assert body["status"] == "Accepted as risk" and body["version"] == 2 and body["resolved_by"] == "Demo Reviewer"
    assert body["rationale"] == "Known restatement difference" and body["resolved_at"]
    assert _resolve(client, cid, acct, users.reviewer, action="resolve", rationale="x",
                    base_version=2).status_code == 400                                     # no longer open
    assert _resolve(client, cid, guard, users.reviewer, action="accept_as_risk", rationale="Immaterial").status_code == 200
    assert _resolve(client, cid, missing, users.reviewer, action="resolve",
                    rationale="Not printed; confirmed with the issuer").json()["status"] == "Resolved"
    assert {"exception.accepted_as_risk", "exception.resolved"} <= set(_actions(engine, cid))


def test_a_printed_against_computed_conflict_is_resolved_by_choosing_the_computed_value(client, engine, seeded,
                                                                                        users):  # noqa: F811
    """Its links are metrics, so there is no reading to select: the reviewer chooses the computed value (the bank's
    method, which the outputs use) with a reason. The printed one cannot be chosen here: the outputs would not use it."""
    cid = seeded.case.id
    with Session(engine) as s:
        e = ExceptionRecord(case_id=cid, type=ExceptionType.CONFLICTING_VALUE, severity=Severity.HIGH, blocking=True,
                            clear_before_final=True, description="printed and derived differ: P/E at the upper band",
                            linked_records=[{"record_type": "metric", "record_id": str(uuid.uuid4()), "version": 1}],
                            created_by="system:test")
        s.add(e)
        s.commit()
        exc = str(e.record_id)
    r = _resolve(client, cid, exc, users.reviewer, action="resolve", rationale="x")
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "chosen"
    r = _resolve(client, cid, exc, users.reviewer, action="resolve", rationale="x", chosen="printed")
    assert r.status_code == 422 and "computed" in r.json()["error"]["message"]
    assert _resolve(client, cid, exc, users.reviewer, action="accept_as_risk", rationale="x",
                    chosen="computed").status_code == 422
    r = _resolve(client, cid, exc, users.reviewer, action="resolve", chosen="computed",
                 rationale="bank method: computed P/E used; printed P/E kept as the cited reference")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Resolved" and r.json()["resolution"] == {"action": "resolve", "chosen": "computed"}


# --- IC Note sections ----------------------------------------------------------------------------------------------
def _sections(client, cid, user) -> list[dict]:
    return client.get(f"{V}/cases/{cid}/ic-note", headers=as_user(user)).json()["sections"]


def test_section_edit_approve_and_request_changes(client, engine, generated, users):  # noqa: F811
    cid = generated.case.id
    secs = _sections(client, cid, users.analyst)
    with_text = next(s for s in secs if any(p["tag"] == "AI narrative" for p in s["paragraphs"]))
    narr = next(p for p in with_text["paragraphs"] if p["tag"] == "AI narrative")
    url = f"{V}/cases/{cid}/ic-note/sections/{with_text['section_id']}"

    facts = next((p for p in with_text["paragraphs"] if p["tag"] != "AI narrative"), None)
    if facts is not None:
        built = client.put(url, headers=as_user(users.analyst), json={
            "base_version": with_text["version"], "reason": "x",
            "paragraphs": [{"paragraph_id": facts["paragraph_id"], "text": "edited"}]})
        assert built.status_code == 422                                        # built from records
    assert client.put(url, headers=as_user(users.analyst), json={
        "base_version": with_text["version"], "paragraphs": [{"paragraph_id": narr["paragraph_id"], "text": "x"}]
    }).json()["error"]["code"] == "reason_required"

    r = client.put(url, headers=as_user(users.reviewer), json={
        "base_version": with_text["version"], "reason": "Tighter wording",
        "paragraphs": [{"paragraph_id": narr["paragraph_id"], "text": "Reviewer's wording of the strengths."}]})
    assert r.status_code == 200, r.text
    edited = r.json()
    assert set(edited) == set(_mock("ic-note.json")["sections"][0])
    assert edited["locked"] is True and edited["reviewer_status"] == "In review"
    assert edited["version"] == with_text["version"] + 1
    assert next(p for p in edited["paragraphs"] if p["tag"] == "AI narrative")["segments"][0]["text"] == \
        "Reviewer's wording of the strengths."

    approve = f"{url}/approve"
    assert client.post(approve, headers=as_user(users.analyst),
                       json={"base_version": edited["version"]}).status_code == 403          # Reviewer only
    own = client.post(approve, headers=as_user(users.reviewer), json={"base_version": edited["version"]})
    assert own.status_code == 403 and "maker" in own.json()["error"]["message"]              # edited it: cannot approve
    ok = client.post(approve, headers=as_user(users.reviewer2), json={"base_version": edited["version"], "note": "OK"})
    assert ok.status_code == 200 and ok.json()["reviewer_status"] == "Approved"
    assert ok.json()["approval"]["bound_versions"] == [{"record_id": v["record_id"], "version": v["version"]}
                                                       for v in [*edited["verified_facts"], *edited["calculated_facts"]]]
    assert client.post(approve, headers=as_user(users.reviewer2),
                       json={"base_version": edited["version"]}).status_code == 409          # stale

    changes = f"{url}/request-changes"
    assert client.post(changes, headers=as_user(users.ic), json={"base_version": edited["version"] + 1}).json()[
        "error"]["code"] == "reason_required"
    rc = client.post(changes, headers=as_user(users.ic), json={"base_version": edited["version"] + 1,
                                                                "note": "Add the order book"})
    assert rc.status_code == 200 and rc.json()["reviewer_status"] == "Changes requested"
    assert rc.json()["approval"] is None

    rec = next(s for s in secs if s["section_name"] == "Recommendation")
    human = client.put(f"{V}/cases/{cid}/ic-note/sections/{rec['section_id']}", headers=as_user(users.analyst),
                       json={"base_version": rec["version"], "reason": "x",
                             "paragraphs": [{"paragraph_id": "x", "text": "Subscribe"}]})
    assert human.status_code == 422                                            # the system never recommends
    assert {"ic_note.section_edited", "ic_note.section_approved", "ic_note.changes_requested"} <= set(
        _actions(engine, cid))


def test_case_maker_cannot_approve_sections(client, engine, storage, users):  # noqa: F811
    from app.pipeline import orchestrator

    own = seed_case(engine, storage, users.reviewer)                  # a reviewer made this case
    with Session(engine, expire_on_commit=False) as s:
        orchestrator.run_generate(s, storage, own.case.id)
        s.commit()
    sec = _sections(client, own.case.id, users.reviewer)[0]
    r = client.post(f"{V}/cases/{own.case.id}/ic-note/sections/{sec['section_id']}/approve",
                    headers=as_user(users.reviewer), json={"base_version": sec["version"]})
    assert r.status_code == 403


# --- amount tested, policy checks, deviation -----------------------------------------------------------------------
def test_amount_tested_reevaluates_policy_checks(client, engine, generated, users):  # noqa: F811
    cid = generated.case.id
    url = f"{V}/cases/{cid}/amount-tested"
    assert client.put(url, headers=as_user(users.reviewer), json={"amount": "1", "reason": "x"}).status_code == 403
    assert client.put(url, headers=as_user(users.analyst), json={"amount": "-5", "reason": "x"}).status_code == 422
    assert client.put(url, headers=as_user(users.analyst), json={"amount": "lots", "reason": "x"}).status_code == 422
    assert client.put(url, headers=as_user(users.analyst),
                      json={"amount": "150000000"}).json()["error"]["code"] == "reason_required"

    r = client.put(url, headers=as_user(users.analyst), json={"amount": "15,00,00,000", "reason": "Desk's ticket"})
    assert r.status_code == 200, r.text
    body = r.json()
    mock = _mock("policy-checks.json")
    assert set(body) == set(mock) - {"_mock"}
    assert body["amount_tested"]["value"] == "150000000" and body["amount_tested"]["set_by"] == "Demo Analyst"
    assert body["amount_tested"]["note"].startswith("Application amount entered by the reviewer")
    assert body["rules"] and all(set(t) == set(mock["rules"][0]) for t in body["rules"])
    assert body["limits"] and all(set(r) == set(mock["limits"][0]) for r in body["limits"])     # the IC Note's tables
    assert {r["amount_tested"] for r in body["limits"]} == {"6000000"}      # the expected allotment: 15 cr / 25
    assert set(body["conclusion"]) == set(mock["conclusion"])
    assert "case.amount_tested" in _actions(engine, cid)
    detail = client.get(f"{V}/cases/{cid}", headers=as_user(users.analyst)).json()
    assert detail["amount_tested"]["value"] == "150000000"
    assert client.get(f"{V}/cases/{cid}/policy-checks", headers=as_user(users.viewer)).status_code == 403


def test_deviation_keeps_fail_and_changes_the_conclusion(client, engine, generated, users):  # noqa: F811
    from app.api.writes import new_version
    from app.pipeline.s7_policy.records import latest_tests

    cid = generated.case.id
    with Session(engine) as s:                                      # a Fail, as the evaluator would store it
        t = next(x for x in latest_tests(s, cid) if x.rule_id == "R2")
        s.add(new_version(t, "system:s7_policy", status=RuleStatus.FAIL, status_reason="below the threshold"))
        s.commit()
        version = t.version + 1
    url = f"{V}/cases/{cid}/policy-checks/R2/deviation"
    body = {"base_version": version, "deviation_reference": "IC-2026-14", "reviewer_note": "Approved by the IC"}
    assert client.post(url, headers=as_user(users.reviewer), json=body).status_code == 403    # IC member only
    assert client.post(url, headers=as_user(users.ic), json={**body, "reviewer_note": ""}).status_code == 422
    assert client.post(f"{V}/cases/{cid}/policy-checks/R1/deviation", headers=as_user(users.ic),
                       json={**body, "base_version": 1}).status_code in (409, 422)           # not a Fail
    r = client.post(url, headers=as_user(users.ic), json=body)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["status"] == "Fail" and t["deviation_reference"] == "IC-2026-14"
    assert t["deviation_approved_by"] == "IC Member" and t["reviewer_note"] == "Approved by the IC"
    checks = client.get(f"{V}/cases/{cid}/policy-checks", headers=as_user(users.ic)).json()
    assert "IC-2026-14" in checks["conclusion"]["deviations"] and "R2" not in checks["conclusion"]["failing"]
    assert "policy.deviation_recorded" in _actions(engine, cid)


def test_confirm_policy_version_lifts_only_the_unconfirmed_cap_and_is_audited(client, engine, generated,
                                                                             users):  # noqa: F811
    cid = generated.case.id
    before = client.get(f"{V}/cases/{cid}/policy-checks", headers=as_user(users.reviewer)).json()
    assert before["policy_confirmed"] is False and before["policy_confirmation"] is None
    assert "policy version unconfirmed" in before["conclusion"]["reasons"]
    url = f"{V}/cases/{cid}/policy-version/confirm"
    body = {"version_label": "Investment Policy (test)", "effective_date": "2026-04-01",
            "reason": "Version confirmed with the bank's policy team"}
    assert client.post(url, headers=as_user(users.analyst), json=body).status_code == 403       # a reviewer's act
    assert client.post(url, headers=as_user(users.reviewer), json={**body, "reason": ""}).status_code == 422
    assert client.post(url, headers=as_user(users.reviewer),
                       json={**body, "effective_date": "1 April"}).status_code == 422
    r = client.post(url, headers=as_user(users.reviewer), json=body)
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["policy_confirmed"] is True and after["policy_confirmation"]["applies"] is True
    assert after["policy_confirmation"]["version_label"] == "Investment Policy (test)"
    assert "policy version unconfirmed" not in after["conclusion"]["reasons"]
    assert after["policy_version"] == before["policy_version"]                    # the rules file is not edited
    assert [t["status"] for t in after["rules"]] == [t["status"] for t in before["rules"]]
    assert "policy.version_confirmed" in _actions(engine, cid)


def test_a_confirmation_applies_only_to_the_rule_set_it_was_given_on():
    from dataclasses import replace

    from app.pipeline.s7_policy.confirmation import fingerprint
    from app.pipeline.s7_policy.loader import load_rules

    rules = load_rules()
    moved = replace(rules, rules=tuple(replace(r, threshold={"value": "0.02"}) if r.id == "R5" else r
                                       for r in rules.rules))
    assert fingerprint(rules) == fingerprint(load_rules()) != fingerprint(moved)


def test_policy_checks_shape_matches_the_mock(client, generated, users):  # noqa: F811
    body = client.get(f"{V}/cases/{generated.case.id}/policy-checks", headers=as_user(users.reviewer)).json()
    mock = _mock("policy-checks.json")
    by_id = {t["rule_id"]: t for t in body["rules"]}
    assert {t["rule_id"] for t in mock["rules"]} <= set(by_id)               # the mock's R1-R7, plus checklist items
    shape = set(mock["rules"][0])
    assert all(shape <= set(t) for t in body["rules"])
    track = by_id["TRACK_RECORD"]                                              # a qualitative condition: the reviewer's
    assert track["status"] == "Manual review" and "checklist item" in track["status_reason"]
    r2 = by_id["R2"]
    assert set(r2["actual_value"]) == {"Lower band", "Upper band"} and r2["price_band_handling"] == "both"
    assert r2["threshold"]["display_value"] == "₹2,000.00 crore"
    assert r2["actual_value"]["Lower band"]["record_id"]                       # links to the metric record
    assert by_id["R7"]["threshold"]["display_value"].endswith("of the acquisition price")
    assert body["simulated"] is True and body["simulated_label"].startswith("Simulated data: the bank")   # R6 uses the bank file

