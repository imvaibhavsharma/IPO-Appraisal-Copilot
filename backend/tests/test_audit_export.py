"""
Audit Trail export (design §5.5): the problem statement's columns, the same events as the event list, and the hash
chain's verification result, on a synthetic case that ran through the real stages.
"""

import csv
import io
from datetime import UTC, datetime

import pytest
from openpyxl import load_workbook
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api import audit, cases, fields
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case_version import CaseVersion
from app.models.extracted_field import ExtractedField
from app.pipeline.s8_generate import audit_export as ax
from tests.api_support import API_PREFIX as V
from tests.api_support import as_user, make_client, seed_case, users  # noqa: F401  (users: fixture)
from tests.api_support import assert_excel_views_valid

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
PROBLEM_STATEMENT = ["source file", "page/section", "original value", "revised value", "reviewer", "rationale",
                     "timestamp", "version"]


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def case_id(engine, storage, users, monkeypatch):  # noqa: F811
    """The seeded case after stages 6-8, with the listing conflict resolved by the reviewer."""
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    seeded = seed_case(engine, storage, users.analyst)
    with Session(engine, expire_on_commit=False) as s:
        orchestrator.run_generate(s, storage, seeded.case.id, generated_at=NOW)
        rec = s.scalars(select(ExtractedField).where(ExtractedField.field_name == "issue.listing_exchanges")
                        .order_by(ExtractedField.version.desc())).first()
        s.commit()
    r = make_client(engine, storage, fields.router).post(
        f"{V}/cases/{seeded.case.id}/fields/{rec.record_id}/corrections", headers=as_user(users.reviewer),
        json={"action": "select_candidate", "base_version": rec.version, "reason": "the RHP names both exchanges",
              "candidate_id": str(seeded.suggested.id)})
    assert r.status_code == 201, r.text
    return seeded.case.id


@pytest.fixture
def client(engine, storage, users):  # noqa: F811
    return make_client(engine, storage, cases.router, audit.router)


def _workbook(engine, storage, case_id):
    with Session(engine) as s:
        out = ax.generate(s, storage, case_id, generated_at=NOW)
        s.commit()
        assert_excel_views_valid(storage.get(out.files["xlsx"]))
        return out, load_workbook(io.BytesIO(storage.get(out.files["xlsx"])))


def _table(ws) -> list[dict]:
    head = [c.value for c in ws[2]]
    return [dict(zip(head, r, strict=True)) for r in ws.iter_rows(min_row=3, values_only=True)]


def _summary(wb) -> dict:
    return {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}


def _listed(client, case_id, user) -> list[dict]:
    return client.get(f"{V}/cases/{case_id}/audit-events", headers=as_user(user), params={"limit": 500}).json()["items"]


def test_the_list_holds_every_event_of_the_case(client, engine, case_id, users):  # noqa: F811
    """The pipeline logs some events on the case version or a document, without the case's ID: they are its too."""
    actions = [e["action"] for e in _listed(client, case_id, users.reviewer)]
    assert {"case.frozen", "outputs.generated", "metrics.calculated", "policy.tested", "field.select_candidate"} \
        <= set(actions)
    with Session(engine) as s:
        assert len(actions) == len(s.scalars(select(AuditEvent)).all())          # one case here: nothing is missing


def test_another_cases_events_stay_out(client, engine, storage, case_id, users):  # noqa: F811
    from app.core.audit_chain import append_event
    from app.models.case import Case
    from app.models.enums import IpoType

    with Session(engine) as s:
        other = Case(issuer_name="Other Ltd", ipo_type=IpoType.SME, appraisal_as_of=NOW, created_by="test")
        s.add(other)
        s.flush()
        cv = CaseVersion(case_id=other.id, version_number=1, manifest={}, manifest_hash="x", created_by="test")
        s.add(cv)
        s.flush()
        append_event(s, actor="test", action="other.case", record_type="case", record_id=other.id, case_id=other.id)
        append_event(s, actor="test", action="other.frozen", record_type="case_version", record_id=cv.id)
        s.commit()
    assert not [e for e in _listed(client, case_id, users.reviewer) if e["action"].startswith("other.")]


def test_csv_and_workbook_equal_the_event_list(client, engine, storage, case_id, users):  # noqa: F811
    listed = _listed(client, case_id, users.reviewer)
    _, wb = _workbook(engine, storage, case_id)
    resp = client.get(f"{V}/cases/{case_id}/audit-events/export?format=csv", headers=as_user(users.reviewer))
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert rows[0] == PROBLEM_STATEMENT
    events = _table(wb["Audit Trail"])
    assert list(events[0])[1:9] == PROBLEM_STATEMENT                    # after the plain-words column
    assert all(e["what happened"] for e in events)
    assert [e["hash"] for e in events] == [e["hash"] for e in listed]
    assert [e["event"] for e in events] == [e["seq"] for e in listed]
    assert len(rows) - 2 == len(listed)                                  # header; the workbook's own event came after
    for row, e, item in zip(rows[1:], events, listed, strict=False):
        assert row == ["" if e[c] is None else str(e[c]) for c in PROBLEM_STATEMENT]        # one set of rows
        assert (row[4], row[5], row[6]) == (item["actor"], item["reason"] or "", item["timestamp"])


def test_reviewer_adjustments_read_without_json(engine, storage, case_id, users):  # noqa: F811
    _, wb = _workbook(engine, storage, case_id)
    fix = next(r for r in _table(wb["Reviewer adjustments"]) if r["action"] == "field.select_candidate")
    assert fix["record"] == "Listing exchanges" and fix["source file"] == "rhp.pdf"
    assert fix["original value"] == "Conflict" and fix["revised value"] == "BSE; NSE"
    assert fix["page/section"] == "2 / Capital structure"
    assert (fix["reviewer"], fix["rationale"], fix["version"]) == ("Demo Reviewer", "the RHP names both exchanges", 2)
    assert all(not r["reviewer"].startswith("system:") for r in _table(wb["Reviewer adjustments"]))
    trail = next(r for r in _table(wb["Audit Trail"]) if r["action"] == "field.select_candidate")
    assert trail["what happened"] == "Listing exchanges: source chosen by the reviewer: Conflict → BSE; NSE"
    assert trail["original value"].startswith("{")                       # the stored value itself, unchanged
    assert not any(c.alignment.wrap_text for c in wb["Audit Trail"][3])     # one line per event


def test_stamped_with_the_case_version_and_an_intact_chain(engine, storage, case_id):
    out, wb = _workbook(engine, storage, case_id)
    with Session(engine) as s:
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                       .order_by(CaseVersion.version_number.desc())).first()
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == ax.ACTION)).one()
        total = len(s.scalars(select(AuditEvent)).all())
    summary = _summary(wb)
    assert summary["Manifest hash"] == cv.manifest_hash and "Simulated data" in summary["Status"]
    assert summary["Hash chain"] == f"Intact: all {total - 1} stored events verified"      # its own event came after
    assert {r["chain"] for r in _table(wb["Audit Trail"])} == {"Verified"}
    assert ev.case_id == case_id and ev.record_id == cv.id and ev.after_value["chain_ok"] is True
    assert out.files["xlsx"].startswith(f"outputs/{case_id}/v{cv.version_number}/")


def test_an_audit_trail_made_after_approval_says_who_approved_the_case(engine, storage, case_id, users):  # noqa: F811
    from app.models.enums import ApprovalStatus

    with Session(engine) as s:
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                       .order_by(CaseVersion.version_number.desc())).first()
        cv.approval_status, cv.approved_by = ApprovalStatus.APPROVED, f"user:{users.reviewer2.id}"
        cv.approved_at = datetime(2026, 12, 16, 10, 30, tzinfo=UTC)
        s.commit()
    _, wb = _workbook(engine, storage, case_id)
    assert _summary(wb)["Status"].startswith("Approved by Second Reviewer on 2026-12-16 10:30 UTC")


def test_a_tampered_event_shows_as_a_broken_chain(engine, storage, case_id):
    with engine.begin() as conn:                                         # a direct database edit
        conn.execute(text("UPDATE audit_events SET reason = 'edited' WHERE seq = 4"))
    out, wb = _workbook(engine, storage, case_id)
    assert _summary(wb)["Hash chain"].startswith("BROKEN at event 4")
    chain = {r["event"]: r["chain"] for r in _table(wb["Audit Trail"])}
    assert chain[3] == "Verified" and chain[4] == "Broken here" and chain[5] == "Not verified: after the break"
    assert out.notes == ["Audit trail: the hash chain is broken at event 4"]


def test_a_deleted_event_shows_as_a_broken_chain(engine, storage, case_id):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events WHERE seq = 4"))
    _, wb = _workbook(engine, storage, case_id)
    assert _summary(wb)["Hash chain"].startswith("BROKEN at event 5")


def test_blocked_export_figures_are_masked_without_clearance(client, engine, case_id, users):  # noqa: F811
    from app.core.audit_chain import append_event

    with Session(engine) as s:
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)).first()
        append_event(s, actor="system:s8_generate", action="outputs.blocked", record_type="case_version",
                     record_id=cv.id, after_value={"version_number": 1, "mismatches": ["Policy!E5: 180000000"]})
        s.commit()
    blocked = _listed(client, case_id, users.analyst)[-1]
    assert blocked["after"] == {"version_number": 1, "mismatches": "Restricted (Confidential)"}
    frozen = next(e for e in _listed(client, case_id, users.analyst) if e["action"] == "case.frozen")
    assert "Restricted (Confidential)" not in frozen["after"].values()                      # counts and the hash
