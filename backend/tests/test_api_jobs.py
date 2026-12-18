"""
API Step 3: document upload, pipeline jobs (POST /run, GET /jobs/{id}) and outputs (generate, list, download).

The background task runs inside the TestClient call (Starlette runs it after the response), so a job is finished
when the POST returns. Stages 6-8 run for real (run_generate on the seeded case); LibreOffice is stubbed out here
(the PDF and the Excel recalculation are tested in test_generate.py / test_excel_recalc.py). Stages 2-5 are
replaced by a stub: they need real offer documents, which tests/test_orchestrator.py and eval_gold.py cover.
"""

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import cases, documents, jobs, outputs
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.pipeline import orchestrator
from app.pipeline.states import CaseState
from tests.api_support import API_PREFIX, as_user, make_client, pdf_bytes, seed_case, users  # noqa: F401

V = API_PREFIX
MOCKS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks"


def _mock(name: str) -> dict:
    return json.loads((MOCKS / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _fresh_jobs_and_no_libreoffice(monkeypatch):
    from app.pipeline.s8_generate import excel_recalc, exception_report, ic_note

    jobs.JOBS.clear()
    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(exception_report, "to_pdf", lambda xlsx, timeout=180: b"%PDF-stub")
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    yield
    jobs.JOBS.clear()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def client(engine, storage, users):  # noqa: F811
    return make_client(engine, storage, cases.router, documents.router, jobs.router, outputs.router)


@pytest.fixture
def seeded(engine, storage, users):  # noqa: F811
    return seed_case(engine, storage, users.analyst)


def _case(engine, case_id) -> Case:
    with Session(engine, expire_on_commit=False) as s:
        return s.get(Case, case_id)


def _set_state(engine, case_id, state: CaseState) -> None:
    with Session(engine) as s:
        s.get(Case, case_id).state = state
        s.commit()


def _actions(engine, case_id) -> list[str]:
    with Session(engine) as s:
        return list(s.scalars(select(AuditEvent.action).where(AuditEvent.case_id == case_id).order_by(AuditEvent.seq)))


# --- upload ----------------------------------------------------------------------------------------------------
def _upload(client, case_id, user, data=None, name="rhp_v2.pdf", **form):
    form = {"doc_type": "rhp", "source_owner": "SEBI filing", "confidentiality": "Public", **form}
    return client.post(f"{V}/cases/{case_id}/documents", headers=as_user(user), data=form,
                       files={"file": (name, data if data is not None else pdf_bytes("new upload", 2),
                                       "application/pdf")})


def test_upload_creates_a_document_then_a_duplicate_is_linked_not_stored(client, seeded, users):  # noqa: F811
    data = pdf_bytes("new upload", 2)                  # built once: pymupdf writes a fresh file ID each time
    r = _upload(client, seeded.case.id, users.analyst, data=data, version_or_date="2026-09-30")
    assert r.status_code == 201, r.text
    doc = r.json()
    mock_doc = _mock("documents.json")["items"][0]
    assert set(doc) - {"duplicate"} == set(mock_doc)
    assert doc["duplicate"] is False and doc["doc_type"] == "rhp" and doc["scope"] == "Case"
    assert doc["version_or_date"] == "2026-09-30" and doc["page_count"] == 2 and doc["source_owner"] == "SEBI filing"

    again = _upload(client, seeded.case.id, users.analyst, data=data, name="renamed.pdf")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["document_id"] == doc["document_id"]           # identity is the checksum, not the name
    listed = client.get(f"{V}/cases/{seeded.case.id}/documents", headers=as_user(users.analyst)).json()["items"]
    assert sum(d["document_id"] == doc["document_id"] for d in listed) == 1


def test_upload_rules(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    assert _upload(client, cid, users.reviewer).status_code == 403              # Analysts upload
    bad = _upload(client, cid, users.analyst, data=b"MZ\x90\x00 not really a pdf", name="report.pdf")
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "file"
    assert "document.rejected" in _actions(engine, cid)                        # the rejection is audited
    missing = client.post(f"{V}/cases/{cid}/documents", headers=as_user(users.analyst),
                          data={"doc_type": "rhp", "confidentiality": "Public"},
                          files={"file": ("a.pdf", pdf_bytes("x"), "application/pdf")})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "validation_error"
    assert _upload(client, cid, users.analyst, doc_type="not_a_type").status_code == 422
    assert _upload(client, cid, users.analyst, replaces=str(uuid.uuid4())).status_code == 400
    assert _upload(client, cid, users.analyst, url="https://example.com").status_code == 422   # snapshots only

    bank = _upload(client, cid, users.analyst, data=b"issuer,limit\nA,1\n", name="exposure_summary.csv",
                   doc_type="exposure_summary", confidentiality="Confidential", simulated="true")
    assert bank.status_code == 201, bank.text
    assert bank.json()["scope"] == "Bank" and bank.json()["simulated"] is True

    _set_state(engine, cid, CaseState.EXTRACTING)
    busy = _upload(client, cid, users.analyst, data=pdf_bytes("other"))
    assert busy.status_code == 503 and busy.headers["Retry-After"] == "30"
    _set_state(engine, cid, CaseState.APPROVED)
    assert _upload(client, cid, users.analyst, data=pdf_bytes("other")).json()["error"]["code"] == "case_locked"


def test_upload_snapshot_keeps_both_timestamps(client, seeded, users):  # noqa: F811
    cid = seeded.case.id
    no_time = _upload(client, cid, users.analyst, doc_type="approved_snapshot", data=pdf_bytes("nse"))
    assert no_time.status_code == 422 and no_time.json()["error"]["details"]["field"] == "retrieved_at"
    naive = _upload(client, cid, users.analyst, doc_type="approved_snapshot", data=pdf_bytes("nse"),
                    retrieved_at="2026-10-13T18:00:00")
    assert naive.status_code == 422
    r = _upload(client, cid, users.analyst, doc_type="approved_snapshot", data=pdf_bytes("nse"),
                source_owner="NSE", url="https://example.com/ipo", data_as_of="2026-10-13T15:30:00+05:30",
                retrieved_at="2026-10-13T18:00:00+05:30")
    assert r.status_code == 201, r.text
    snap = r.json()["snapshot"]
    assert snap["source_name"] == "NSE" and snap["url"] == "https://example.com/ipo"
    assert snap["data_as_of"] == "2026-10-13T10:00:00Z" and snap["retrieved_at"] == "2026-10-13T12:30:00Z"
    assert snap["captured_by"] == f"user:{users.analyst.id}"


# --- run ---------------------------------------------------------------------------------------------------------
def test_run_from_analytics_generates_and_returns_to_in_review(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    r = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst), json={"from_stage": "Analytics"})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "Analysing"                    # the state when the job was accepted
    job = client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.reviewer)).json()
    assert job["status"] == "done", job
    assert job["kind"] == "run" and job["from_stage"] == "Analytics" and job["error"] is None
    assert job["result"]["generate"]["version_number"] == 1
    assert job["result"]["generate"]["outputs"] == ["docx", "xlsx"] and not job["result"]["generate"]["export_blocked"]
    assert _case(engine, cid).state == CaseState.IN_REVIEW
    acts = _actions(engine, cid)
    assert acts.count("case.state_changed") == 2 and "case.run_requested" in acts


def test_run_from_extraction_and_failure_states(client, engine, seeded, users, monkeypatch):  # noqa: F811
    cid = seeded.case.id
    monkeypatch.setattr(orchestrator, "run_extraction", lambda s, st, c: (_ for _ in ()).throw(RuntimeError("boom")))
    r = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst))           # body optional: Extraction
    assert r.status_code == 202 and r.json()["state"] == "Extracting"
    job = client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.analyst)).json()
    assert job["status"] == "failed" and job["error"] == "RuntimeError: boom"
    assert _case(engine, cid).state == CaseState.FAILED_EXTRACTION
    assert "case.run_failed" in _actions(engine, cid)

    # retried from the failed stage: completed work is kept, the run goes on to generation
    monkeypatch.setattr(orchestrator, "run_extraction",
                        lambda s, st, c: orchestrator.ExtractionSummary(documents=3, issues=["p1: x: unreadable"]))
    r = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst), json={"from_stage": "Extraction"})
    job = client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.analyst)).json()
    assert job["status"] == "done" and job["result"]["extraction"]["documents"] == 3
    assert job["result"]["extraction"]["issues"] == 1 and "p1: x: unreadable" in job["notes"]
    assert set(job["result"]["generate"]["timings"]) == set(orchestrator.GENERATE_STAGES)   # per stage, seconds
    assert _case(engine, cid).state == CaseState.IN_REVIEW

    def broken(*a, **k):
        raise ValueError("template missing")
    monkeypatch.setattr(orchestrator, "run_generate", broken)
    r = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst), json={"from_stage": "Compliance"})
    assert client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.analyst)).json()["status"] == "failed"
    assert _case(engine, cid).state == CaseState.FAILED_GENERATION


def test_run_rules(client, engine, seeded, users):  # noqa: F811
    cid = seeded.case.id
    assert client.post(f"{V}/cases/{cid}/run", headers=as_user(users.reviewer)).status_code == 403
    bad = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst), json={"from_stage": "Everything"})
    assert bad.status_code == 422

    live = jobs.JOBS.start(str(cid), "run", "Extraction", "user:x")             # a job is running for this case
    _set_state(engine, cid, CaseState.EXTRACTING)
    busy = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst))
    assert busy.status_code == 503 and busy.json()["error"]["code"] == "pipeline_busy"
    jobs.JOBS.end(live, "failed")

    # still Extracting but no live job: the server restarted mid-run, so the case can be run again
    r = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst), json={"from_stage": "Output"})
    assert r.status_code == 202
    with Session(engine) as s:
        req = s.scalars(select(AuditEvent).where(AuditEvent.action == "case.run_requested")
                        .order_by(AuditEvent.seq.desc())).first()
        assert req.reason == "previous run was interrupted"

    _set_state(engine, cid, CaseState.APPROVED)
    locked = client.post(f"{V}/cases/{cid}/run", headers=as_user(users.analyst))
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "case_locked"


def test_job_access(client, seeded, users):  # noqa: F811
    r = client.post(f"{V}/cases/{seeded.case.id}/run", headers=as_user(users.analyst), json={"from_stage": "Output"})
    url = f"{V}/jobs/{r.json()['job_id']}"
    assert client.get(url, headers=as_user(users.admin)).status_code == 403       # Admin: no case data
    assert client.get(url, headers=as_user(users.viewer)).status_code == 403      # case not approved
    assert client.get(f"{V}/jobs/{uuid.uuid4()}", headers=as_user(users.analyst)).status_code == 404


# --- outputs -----------------------------------------------------------------------------------------------------
def test_generate_list_and_download_outputs(client, engine, storage, seeded, users):  # noqa: F811
    cid = seeded.case.id
    empty = client.get(f"{V}/cases/{cid}/outputs", headers=as_user(users.analyst)).json()
    assert empty == {"case_id": str(cid), "items": [], "notes": [], "export_blocked": False}

    r = client.post(f"{V}/cases/{cid}/outputs", headers=as_user(users.analyst), json={"kinds": ["IC Note"]})
    assert r.status_code == 202 and set(r.json()) == {"job_id", "state"}
    assert client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.analyst)).json()["kind"] == "outputs"

    body = client.get(f"{V}/cases/{cid}/outputs", headers=as_user(users.analyst)).json()
    items = body["items"]
    assert [(i["kind"], i["format"]) for i in items] == [
        ("IPO Working", "xlsx"), ("IC Note", "docx"), ("Exception Report", "xlsx"), ("Exception Report", "pdf"),
        ("Audit Trail", "xlsx")]
    assert all(set(i) == set(_mock("outputs.json")["items"][0]) for i in items)
    with Session(engine) as s:
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == cid)).one()
    assert all(i["case_version"] == 1 and i["manifest_hash"] == cv.manifest_hash for i in items)
    assert all(i["status"] == "Draft" for i in items)                # the listing conflict is still open
    assert all(i["label"] == "First draft · Simulated bank data" for i in items)   # the exposure file is simulated
    assert "LibreOffice not installed: Excel not recalculated or reconciled" in body["notes"]

    # regenerating the same version: one entry per format, the latest; the earlier file still downloads
    client.post(f"{V}/cases/{cid}/outputs", headers=as_user(users.analyst))
    again = client.get(f"{V}/cases/{cid}/outputs", headers=as_user(users.analyst)).json()["items"]
    assert [(i["kind"], i["case_version"]) for i in again] == [
        ("IPO Working", 1), ("IC Note", 1), ("Exception Report", 1), ("Exception Report", 1), ("Audit Trail", 1)]
    assert all(client.get(i["download_url"], headers=as_user(users.reviewer)).status_code == 200 for i in items)

    # the case uses a Confidential document: downloads need clearance and are logged
    xlsx = items[0]
    assert client.get(xlsx["download_url"], headers=as_user(users.analyst)).status_code == 403
    d = client.get(xlsx["download_url"], headers=as_user(users.reviewer))
    assert d.status_code == 200 and d.content[:2] == b"PK"
    assert d.headers["content-disposition"] == 'attachment; filename="v1-ipo_working.xlsx"'
    assert "confidential.download" in _actions(engine, cid)
    report = client.get(items[3]["download_url"], headers=as_user(users.reviewer))
    assert report.content == b"%PDF-stub" and report.headers["content-type"] == "application/pdf"
    assert report.headers["content-disposition"] == 'attachment; filename="v1-exception_report.pdf"'
    trail = client.get(items[4]["download_url"], headers=as_user(users.reviewer))
    assert trail.headers["content-disposition"] == 'attachment; filename="v1-audit_trail.xlsx"'
    assert client.get(f"{V}/cases/{cid}/outputs/{uuid.uuid4()}/file",
                      headers=as_user(users.reviewer)).status_code == 404
    assert client.post(f"{V}/cases/{cid}/outputs", headers=as_user(users.reviewer)).status_code == 403


def test_export_blocked_is_shown_not_an_empty_list(client, engine, seeded, users, monkeypatch):  # noqa: F811
    from app.pipeline.s8_generate import excel_recalc

    bad = excel_recalc.Reconciliation(checked=12, mismatches=[
        excel_recalc.Mismatch("Valuation", "C7", "12.5", "12.4", "value differs")])
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: bad)
    r = client.post(f"{V}/cases/{seeded.case.id}/outputs", headers=as_user(users.analyst))
    job = client.get(f"{V}/jobs/{r.json()['job_id']}", headers=as_user(users.analyst)).json()
    assert job["status"] == "done" and job["result"]["generate"]["export_blocked"] is True
    assert any(n.startswith("Export blocked: Excel mismatch") for n in job["notes"])
    assert _case(engine, seeded.case.id).state == CaseState.IN_REVIEW

    body = client.get(f"{V}/cases/{seeded.case.id}/outputs", headers=as_user(users.analyst)).json()
    assert {i["kind"] for i in body["items"]} == {"Exception Report", "Audit Trail"} and body["export_blocked"] is True
    assert body["notes"][0].startswith("Export blocked: Excel mismatch in case version 1")
    assert "earlier versions" not in body["notes"][0]             # no IPO Working or IC Note to fall back on


def test_real_app_mounts_the_step_3_routes():
    from app.main import app

    paths = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    for m, p in [("POST", "/cases/{case_id}/documents"), ("POST", "/cases/{case_id}/run"), ("GET", "/jobs/{job_id}"),
                 ("POST", "/cases/{case_id}/outputs"), ("GET", "/cases/{case_id}/outputs"),
                 ("GET", "/cases/{case_id}/outputs/{output_id}/file")]:
        assert (m, V + p) in paths

