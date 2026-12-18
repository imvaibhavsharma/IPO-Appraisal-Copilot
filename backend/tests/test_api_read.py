"""
Read endpoints for the review workspace: /me, cases, documents and pages, fields, candidates and history. Each
response is checked key for key against frontend/src/mocks, on a case resolved by the real pipeline.
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import cases, documents, fields, session
from app.core.storage import LocalStorage
from app.pipeline.states import CaseState
from tests.api_support import API_PREFIX, as_user, make_client, seed_case, users  # noqa: F401  (users: fixture)

MOCKS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks"
V = API_PREFIX


def _mock(name: str) -> dict:
    return json.loads((MOCKS / name).read_text(encoding="utf-8"))


def _keys(d: dict) -> set[str]:
    return {k for k in d if not k.startswith("_")}


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def client(engine, storage, users):  # noqa: F811
    return make_client(engine, storage, session.router, cases.router, documents.router, fields.router)


@pytest.fixture
def seeded(engine, storage, users):  # noqa: F811
    return seed_case(engine, storage, users.analyst)


# --- session and cases -----------------------------------------------------------------------------------------
def test_me_matches_the_mock(client, users):  # noqa: F811
    body = client.get(f"{V}/me", headers=as_user(users.analyst)).json()
    assert _keys(body) == _keys(_mock("me.json")) and body["user"]["role"] == "Analyst"


def test_analyst_creates_a_case_in_draft_with_an_audit_event(client, engine, users):  # noqa: F811
    from app.models.audit_event import AuditEvent

    resp = client.post(f"{V}/cases", headers=as_user(users.analyst),
                       json={"issuer_name": " Tonbo Imaging India Limited ", "ipo_type": "Mainboard",
                             "issue_type": "ofs", "appraisal_as_of": "2026-10-14T09:00:00+05:30"})
    assert resp.status_code == 201, resp.text
    case = resp.json()
    assert _keys(case) == _keys(_mock("case.json"))
    assert case["state"] == "Draft" and case["issuer_name"] == "Tonbo Imaging India Limited"
    assert case["appraisal_as_of"] == "2026-10-14T03:30:00Z" and case["created_by"] == "Demo Analyst"
    assert case["conclusion"]["text"] == "Manual review required"        # nothing evaluated yet: never eligible
    assert [s["status"] for s in case["stages"]] == ["pending"] * 7
    assert case["current_version"] is None and case["amount_tested"] is None
    assert case["price_band"] == {"lower": None, "upper": None, "display": None}   # never null: the screen reads it
    assert case["key_dates"] == {"anchor_date": None, "bid_open": None, "bid_close": None}
    with Session(engine) as s:
        (ev,) = s.scalars(select(AuditEvent).where(AuditEvent.action == "case.created")).all()
        assert ev.actor == f"user:{users.analyst.id}"


@pytest.mark.parametrize("body", [
    {"issuer_name": "X", "ipo_type": "Mainboard"},                                               # no as-of time
    {"issuer_name": "X", "ipo_type": "Mainboard", "appraisal_as_of": "2026-10-14T09:00:00"},      # naive time
    {"issuer_name": "X", "ipo_type": "REIT", "appraisal_as_of": "2026-10-14T09:00:00Z"},          # out of scope
    {"issuer_name": "  ", "ipo_type": "SME", "appraisal_as_of": "2026-10-14T09:00:00Z"},
])
def test_create_case_needs_a_valid_body(client, users, body):  # noqa: F811
    resp = client.post(f"{V}/cases", headers=as_user(users.analyst), json=body)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "validation_error"


def test_only_analysts_create_cases(client, users):  # noqa: F811
    body = {"issuer_name": "X", "ipo_type": "SME", "appraisal_as_of": "2026-10-14T09:00:00Z"}
    assert client.post(f"{V}/cases", headers=as_user(users.reviewer), json=body).status_code == 403


def test_case_detail_derives_stages_counts_band_and_simulated_inputs(client, seeded, users):  # noqa: F811
    case = client.get(f"{V}/cases/{seeded.case.id}", headers=as_user(users.reviewer)).json()
    assert _keys(case) == _keys(_mock("case.json"))
    assert _keys(case["exception_counts"]) == _keys(_mock("case.json")["exception_counts"])
    status = {s["name"]: s["status"] for s in case["stages"]}
    assert status == {"Ingestion": "done", "Public inputs": "done", "Extraction": "done", "Analytics": "pending",
                      "Compliance": "pending", "Output": "pending", "Review": "running"}
    assert case["exception_counts"]["open"] == 1 and case["exception_counts"]["open_blocking"] == 1
    assert case["exception_counts"]["by_type"] == {"Conflicting value": 1}
    assert case["price_band"] == {"lower": "665", "upper": "700", "display": "₹665.00 – ₹700.00"}
    assert case["simulated_inputs"] == ["exposure.pdf"]
    assert case["pinned"]["rules_version"] and case["pinned"]["policy_version"]


def test_case_detail_shows_key_dates_and_masks_restricted_terms(client, engine, seeded, users):  # noqa: F811
    from datetime import date

    from app.models.document import Document
    from app.models.enums import Availability, Confidentiality, ReportingBasis, ValidationStatus
    from app.models.extracted_field import ExtractedField

    with Session(engine) as s:
        row = ExtractedField(case_id=seeded.case.id, field_name="issue.bid_open", version=1, created_by="system:test",
                             reporting_basis=ReportingBasis.NOT_APPLICABLE, availability=Availability.AVAILABLE,
                             validation_status=ValidationStatus.EXTRACTED,
                             source_document_id=seeded.docs["rhp"].id, page_index=0)
        row.value = date(2026, 10, 15)
        s.add(row)
        s.commit()
    get = lambda u: client.get(f"{V}/cases/{seeded.case.id}", headers=as_user(u)).json()  # noqa: E731
    assert get(users.analyst)["key_dates"] == {"anchor_date": None, "bid_open": "2026-10-15", "bid_close": None}
    with Session(engine) as s:
        s.get(Document, seeded.docs["rhp"].id).confidentiality = Confidentiality.CONFIDENTIAL
        s.commit()
    assert get(users.reviewer)["price_band"]["lower"] == "665"
    masked = get(users.analyst)                                        # Internal clearance
    assert masked["price_band"] == {"lower": None, "upper": None, "display": None}
    assert masked["key_dates"]["bid_open"] is None


def test_public_inputs_is_done_without_snapshots_once_the_case_has_run(client, engine, seeded, users):  # noqa: F811
    """Approved snapshots are optional (design §3 step 2): a case that filed none and has run past the stage shows
    it done with a note, never pending for ever; a case that has not run yet still shows it pending."""
    from types import SimpleNamespace

    from app.api.case_view import stages
    from app.models.case import Case

    stage = lambda body: next(s for s in body["stages"] if s["name"] == "Public inputs")  # noqa: E731
    with_snapshot = stage(client.get(f"{V}/cases/{seeded.case.id}", headers=as_user(users.reviewer)).json())
    assert with_snapshot["status"] == "done" and with_snapshot["finished_at"] and "note" not in with_snapshot
    with Session(engine) as s:                    # documents are append-only: leave the snapshot out of the context
        no_snapshot = SimpleNamespace(documents={k: d for k, d in seeded.docs.items() if k != "snapshot"})
        without = stage({"stages": stages(s, s.get(Case, seeded.case.id), no_snapshot)})
    assert without == {"name": "Public inputs", "status": "done", "finished_at": None,
                       "note": "No approved snapshots filed; nothing to add at this stage"}
    fresh = client.post(f"{V}/cases", headers=as_user(users.analyst),
                        json={"issuer_name": "X", "ipo_type": "SME", "appraisal_as_of": "2026-10-14T09:00:00Z"}).json()
    assert stage(fresh)["status"] == "pending"


def test_case_list_and_summary_shape(client, seeded, users):  # noqa: F811
    body = client.get(f"{V}/cases", headers=as_user(users.analyst)).json()
    assert _keys(body) == _keys(_mock("cases.json"))
    (item,) = body["items"]
    assert _keys(item) == _keys(_mock("cases.json")["items"][0]) and item["open_blocking"] == 1


def test_admin_sees_no_case_data_and_demo_viewer_only_approved_cases(client, seeded, users):  # noqa: F811
    assert client.get(f"{V}/cases/{seeded.case.id}", headers=as_user(users.admin)).status_code == 403
    assert client.get(f"{V}/cases/{seeded.case.id}", headers=as_user(users.viewer)).status_code == 403
    assert client.get(f"{V}/cases", headers=as_user(users.viewer)).json()["items"] == []


def test_demo_viewer_reads_an_approved_case(client, engine, tmp_path, users):  # noqa: F811
    approved = seed_case(engine, LocalStorage(tmp_path / "other"), users.analyst, state=CaseState.APPROVED)
    resp = client.get(f"{V}/cases/{approved.case.id}", headers=as_user(users.viewer))
    assert resp.status_code == 200 and resp.json()["stages"][-1]["status"] == "done"


def test_unknown_case_is_404(client, users):  # noqa: F811
    assert client.get(f"{V}/cases/{'0' * 32}", headers=as_user(users.analyst)).json()["error"]["code"] == "not_found"


# --- documents and pages ---------------------------------------------------------------------------------------
def test_documents_list_matches_the_mock_and_lists_confidential_ones(client, seeded, users):  # noqa: F811
    body = client.get(f"{V}/cases/{seeded.case.id}/documents", headers=as_user(users.analyst)).json()
    assert _keys(body) == _keys(_mock("documents.json"))
    by = {d["file_name"]: d for d in body["items"]}
    assert set(by) == {"rhp.pdf", "snapshot.pdf", "exposure.pdf"}
    assert all(_keys(d) == _keys(_mock("documents.json")["items"][0]) for d in by.values())
    assert by["exposure.pdf"]["confidentiality"] == "Confidential" and by["exposure.pdf"]["simulated"]
    assert by["exposure.pdf"]["scope"] == "Bank" and by["rhp.pdf"]["page_count"] == 3


def test_file_download_supports_ranges(client, seeded, users):  # noqa: F811
    url = f"{V}/documents/{seeded.docs['rhp'].id}/file"
    full = client.get(url, headers=as_user(users.analyst))
    assert full.status_code == 200 and full.content.startswith(b"%PDF") and full.headers["accept-ranges"] == "bytes"
    part = client.get(url, headers={**as_user(users.analyst), "Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"%PDF"
    assert part.headers["content-range"] == f"bytes 0-3/{len(full.content)}"
    tail = client.get(url, headers={**as_user(users.analyst), "Range": "bytes=-5"})
    assert tail.content == full.content[-5:]
    bad = client.get(url, headers={**as_user(users.analyst), "Range": f"bytes={len(full.content)}-"})
    assert bad.status_code == 416


def test_confidential_content_needs_clearance_and_is_logged(client, engine, seeded, users):  # noqa: F811
    from app.models.audit_event import AuditEvent

    exp = seeded.docs["exposure"].id
    for path in ("file", "pages/0", "pages/0/image"):
        assert client.get(f"{V}/documents/{exp}/{path}", headers=as_user(users.analyst)).status_code == 403
        assert client.get(f"{V}/documents/{exp}/{path}", headers=as_user(users.reviewer)).status_code == 200
    with Session(engine) as s:
        actions = [e.action for e in s.scalars(select(AuditEvent).where(AuditEvent.actor == f"user:{users.reviewer.id}"))]
        assert actions == ["confidential.file", "confidential.page", "confidential.page_image"]


def test_page_metadata_matches_the_mock_and_image_is_rendered_once(client, storage, seeded, users):  # noqa: F811
    rhp = seeded.docs["rhp"]
    page = client.get(f"{V}/documents/{rhp.id}/pages/1", headers=as_user(users.analyst)).json()
    mock_page = next(iter(_mock("pages.json")["pages"].values()))
    assert _keys(page) == _keys(mock_page) and page["page_label"] == "2" and page["width"] == 595
    img = client.get(f"{V}/documents/{rhp.id}/pages/1/image?dpi=50", headers=as_user(users.analyst))
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG")
    assert storage.exists(f"page-images/{rhp.checksum}/1-50dpi.png")
    assert client.get(f"{V}/documents/{rhp.id}/pages/9", headers=as_user(users.analyst)).status_code == 404
    assert client.get(f"{V}/documents/{rhp.id}/pages/9/image", headers=as_user(users.analyst)).status_code == 404


def test_document_of_a_case_the_user_cannot_read_is_refused(client, seeded, users):  # noqa: F811
    assert client.get(f"{V}/documents/{seeded.docs['rhp'].id}", headers=as_user(users.admin)).status_code == 403
    assert client.get(f"{V}/documents/not-a-uuid", headers=as_user(users.analyst)).status_code == 404


# --- fields, candidates, history -------------------------------------------------------------------------------
def _fields(client, case_id, user, **params):
    resp = client.get(f"{V}/cases/{case_id}/fields", headers=as_user(user), params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_fields_match_the_mock_and_the_basis_toggle_switches_financials(client, seeded, users):  # noqa: F811
    cons = _fields(client, seeded.case.id, users.reviewer)
    assert _keys(cons) == _keys(_mock("fields.consolidated.json")) and cons["basis"] == "Consolidated"
    mock_item = _mock("fields.consolidated.json")["items"][0]
    assert all(_keys(i) == _keys(mock_item) for i in cons["items"])
    stand = _fields(client, seeded.case.id, users.reviewer, basis="Standalone")
    pat = {b["basis"]: next(i for i in b["items"] if i["field_name"] == "financial.pat") for b in (cons, stand)}
    assert pat["Consolidated"]["value"] == "508800000" and pat["Standalone"]["value"] == "498100000"
    assert pat["Consolidated"]["period"]["label"] == "FY26"
    shared = {i["field_name"] for i in cons["items"]} & {i["field_name"] for i in stand["items"]}
    assert "shareholding.pre_issue_shares" in shared                       # Not applicable: on both bases
    names = [i["field_name"] for i in cons["items"]]
    assert names.index("issue.price_band_lower") < names.index("shareholding.pre_issue_shares")   # catalogue order


def test_field_filters_and_bad_basis(client, seeded, users):  # noqa: F811
    conflicts = _fields(client, seeded.case.id, users.reviewer, validation_status="Conflict")["items"]
    assert [i["field_name"] for i in conflicts] == ["issue.listing_exchanges"]
    assert conflicts[0]["suggested_candidate_id"] == str(seeded.suggested.id) and conflicts[0]["value"] is None
    issue = _fields(client, seeded.case.id, users.reviewer, group="issue")["items"]
    assert issue and all(i["group"] == "Issue" for i in issue)
    resp = client.get(f"{V}/cases/{seeded.case.id}/fields", headers=as_user(users.reviewer),
                      params={"basis": "Both"})
    assert resp.status_code == 422


def test_confidential_values_are_masked_without_clearance(client, seeded, users):  # noqa: F811
    def bank(user):
        return next(i for i in _fields(client, seeded.case.id, user)["items"]
                    if i["field_name"] == "bank.industry_utilisation")

    assert bank(users.reviewer)["value"] == "180000000" and bank(users.reviewer)["simulated"]
    masked = bank(users.analyst)
    assert masked["value"] is None and masked["display_value"] == "Restricted (Confidential)"


def test_candidates_and_history(client, engine, seeded, users):  # noqa: F811
    from app.models.extracted_field import ExtractedField

    listing = _fields(client, seeded.case.id, users.reviewer, validation_status="Conflict")["items"][0]
    url = f"{V}/cases/{seeded.case.id}/fields/{listing['record_id']}"
    cands = client.get(f"{url}/candidates", headers=as_user(users.reviewer)).json()["items"]
    mock_item = next(iter(_mock("candidates.json")["by_field"].values()))["items"][0]
    assert len(cands) == 2 and all(_keys(c) == _keys(mock_item) for c in cands)
    assert [c["suggested"] for c in cands].count(True) == 1

    with Session(engine) as s:                                   # a reviewer version on top of the system one
        old = s.scalars(select(ExtractedField).where(
            ExtractedField.record_id == uuid.UUID(listing["record_id"]))).one()
        new = ExtractedField(case_id=old.case_id, field_name=old.field_name, reporting_basis=old.reporting_basis,
                             availability=old.availability, validation_status="Reviewer-confirmed",
                             record_id=old.record_id, version=2, created_by=f"user:{users.reviewer.id}",
                             created_at=datetime.now(UTC))
        new.value = ["BSE", "NSE"]
        s.add(new)
        s.commit()
    hist = client.get(f"{url}/history", headers=as_user(users.reviewer)).json()["items"]
    assert [h["version"] for h in hist] == [2, 1] and hist[0]["value"] == ["BSE", "NSE"]
    assert client.get(f"{V}/cases/{seeded.case.id}/fields/{'0' * 32}/history",
                      headers=as_user(users.reviewer)).status_code == 404


# --- metrics, exceptions, IC Note, audit (on a generated case) -------------------------------------------------
@pytest.fixture
def generated(engine, storage, seeded, monkeypatch):
    """The seeded case after the real stages 6-8 (run_generate): metrics, compliance tests, a frozen case version
    and IC Note sections."""
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)      # LibreOffice is slow; tested apart
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    with Session(engine, expire_on_commit=False) as s:
        out = orchestrator.run_generate(s, storage, seeded.case.id, generated_at=datetime(2026, 12, 13, tzinfo=UTC))
        s.commit()
    return seeded, out


@pytest.fixture
def full_client(engine, storage, users):  # noqa: F811
    from app.api import audit, exceptions, metrics, review

    return make_client(engine, storage, cases.router, fields.router, metrics.router, exceptions.router,
                       review.router, audit.router)


def test_metrics_match_the_mock_with_both_bands(full_client, generated, users):  # noqa: F811
    seeded, _ = generated
    body = full_client.get(f"{V}/cases/{seeded.case.id}/metrics", headers=as_user(users.reviewer)).json()
    assert _keys(body) == _keys(_mock("metrics.json")) and body["items"]
    mock_item = _mock("metrics.json")["items"][0]
    assert all(_keys(m) == _keys(mock_item) for m in body["items"])
    cap = [m for m in body["items"] if m["metric"] == "market_cap_post_issue"]
    assert {m["price_basis"] for m in cap} == {"Lower band", "Upper band"}
    assert all(m["result"] is None or isinstance(m["result"], str) for m in body["items"])      # never a float
    upper = full_client.get(f"{V}/cases/{seeded.case.id}/metrics", headers=as_user(users.reviewer),
                            params={"price_basis": "Upper band"}).json()["items"]
    assert upper and all(m["price_basis"] == "Upper band" for m in upper)


def test_exceptions_match_the_mock_with_labels_source_and_filters(full_client, generated, users):  # noqa: F811
    seeded, _ = generated
    url = f"{V}/cases/{seeded.case.id}/exceptions"
    body = full_client.get(url, headers=as_user(users.reviewer)).json()
    assert _keys(body) == _keys(_mock("exceptions.json"))
    assert _keys(body["counts"]) == _keys(_mock("exceptions.json")["counts"])
    mock_item = _mock("exceptions.json")["items"][0]
    assert all(_keys(e) == _keys(mock_item) for e in body["items"])
    conflict = next(e for e in body["items"] if e["type"] == "Conflicting value")
    assert conflict["blocking"] and conflict["status"] == "Open"
    assert conflict["linked_records"][0]["label"] == "Listing exchanges"
    assert conflict["source"]["document_id"] == str(seeded.docs["rhp"].id)          # the suggested reading
    only = full_client.get(url, headers=as_user(users.reviewer), params={"type": "Conflicting value"}).json()
    assert [e["type"] for e in only["items"]] == ["Conflicting value"]
    assert only["counts"] == body["counts"]                                           # counts cover the case


def test_ic_note_matches_the_mock_and_never_recommends(full_client, generated, users):  # noqa: F811
    seeded, out = generated
    body = full_client.get(f"{V}/cases/{seeded.case.id}/ic-note", headers=as_user(users.reviewer)).json()
    assert _keys(body) == _keys(_mock("ic-note.json"))
    assert body["case_version"] == out.version_number and body["simulated"]
    label = body["simulated_label"]
    assert label.startswith("Simulated data: the bank's figures") and "IPO figures are from the RHP" in label
    mock_section = _mock("ic-note.json")["sections"][1]
    assert body["sections"] and all(_keys(s) == _keys(mock_section) for s in body["sections"])
    rec = next(s for s in body["sections"] if s["section_name"] == "Recommendation")
    assert rec["requires_human"] and rec["paragraphs"] == [] and "never recommends" in rec["empty_reason"]
    facts = [seg for s in body["sections"] for p in s["paragraphs"] for seg in p["segments"] if seg["fact_id"]]
    known = {f["record_id"] for s in body["sections"] for f in s["verified_facts"] + s["calculated_facts"]}
    assert facts and {seg["fact_id"] for seg in facts} <= known            # every linked number is a stored record


def test_ic_note_before_generation_is_empty(full_client, seeded, users):  # noqa: F811
    body = full_client.get(f"{V}/cases/{seeded.case.id}/ic-note", headers=as_user(users.reviewer)).json()
    assert body["case_version"] is None and body["sections"] == []


def test_audit_events_page_verify_and_detect_tampering(full_client, engine, generated, users):  # noqa: F811
    from sqlalchemy import text

    seeded, _ = generated
    url = f"{V}/cases/{seeded.case.id}/audit-events"
    first = full_client.get(url, headers=as_user(users.reviewer), params={"limit": 2}).json()
    assert _keys(first) == _keys(_mock("audit-events.json")) and len(first["items"]) == 2
    assert all(_keys(e) == _keys(_mock("audit-events.json")["items"][0]) for e in first["items"])
    second = full_client.get(url, headers=as_user(users.reviewer),
                             params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert second["items"][0]["seq"] > first["items"][-1]["seq"]
    sys_only = full_client.get(url, headers=as_user(users.reviewer), params={"actor": "system:s5_validate",
                                                                            "limit": 500}).json()["items"]
    assert sys_only and all(e["actor"] == "system:s5_validate" for e in sys_only)

    ok = full_client.get(f"{url}/verify", headers=as_user(users.reviewer)).json()
    assert _keys(ok) == _keys(_mock("audit-verify.json")) and ok["ok"] and ok["first_bad_seq"] is None
    with engine.begin() as conn:                                  # a direct database edit, as an attacker would
        conn.execute(text("UPDATE audit_events SET reason = 'edited' WHERE seq = 2"))
    bad = full_client.get(f"{url}/verify", headers=as_user(users.reviewer)).json()
    assert not bad["ok"] and bad["first_bad_seq"] == 2


def test_audit_export_has_the_problem_statement_columns(full_client, generated, users):  # noqa: F811
    import csv
    import io

    seeded, _ = generated
    resp = full_client.get(f"{V}/cases/{seeded.case.id}/audit-events/export?format=csv",
                           headers=as_user(users.reviewer))
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert rows[0] == ["source file", "page/section", "original value", "revised value", "reviewer", "rationale",
                       "timestamp", "version"]
    assert len(rows) > 2 and all(len(r) == 8 for r in rows)


def _audit(client, case_id, user) -> tuple[list[dict], str]:
    """(the events, everything both audit endpoints send this user) ."""
    url = f"{V}/cases/{case_id}/audit-events"
    listed = client.get(url, headers=as_user(user), params={"limit": 500})
    csv_file = client.get(f"{url}/export?format=csv", headers=as_user(user))
    assert listed.status_code == 200 and csv_file.status_code == 200
    return listed.json()["items"], listed.text + csv_file.content.decode("utf-8-sig")


def _bank_field(s, case_id, name="bank.industry_utilisation"):
    from app.models.extracted_field import ExtractedField

    return s.scalars(select(ExtractedField).where(ExtractedField.case_id == case_id,
                                                  ExtractedField.field_name == name)).first()


def test_audit_masks_confidential_values_without_clearance(full_client, seeded, users):  # noqa: F811
    events, sent = _audit(full_client, seeded.case.id, users.analyst)
    assert "180000000" not in sent
    bank = next(e for e in events if (e["after"] or {}).get("field") == "bank.industry_utilisation")
    assert bank["after"]["value"] == "Restricted (Confidential)"
    assert bank["after"]["candidates"][0]["value"] == "Restricted (Confidential)"
    assert bank["after"]["validation_status"] and bank["after"]["version"] == 1    # what happened stays readable
    assert "57282100" in sent                                                    # Public values are not masked

    _, full = _audit(full_client, seeded.case.id, users.reviewer)
    assert "180000000" in full and "Restricted" not in full


def test_audit_masks_exceptions_about_confidential_values(full_client, engine, generated, users):  # noqa: F811
    """The figure can sit in a description, a rationale or a reason, on a record linked to the bank's figure
    directly, through a metric computed from it, or (no usable link) not at all."""
    from app.core.audit_chain import append_event
    from app.models.calculated_metric import CalculatedMetric
    from app.models.enums import ExceptionType, Severity
    from app.models.exception import ExceptionRecord

    seeded, _ = generated
    case_id = seeded.case.id
    with Session(engine) as s:
        bank = _bank_field(s, case_id)
        metric = next(m for m in s.scalars(select(CalculatedMetric).where(CalculatedMetric.case_id == case_id))
                      if any(i.get("record_id") == str(bank.record_id) for i in m.inputs or ()))
        public = _bank_field(s, case_id, "issue.price_band_upper")
        for text, links in (("secret 111", [("field", bank.record_id)]), ("secret 222", [("metric", metric.record_id)]),
                            ("secret 333", []), ("public 444", [("field", public.record_id)])):
            exc = ExceptionRecord(case_id=case_id, type=ExceptionType.POLICY_UNCERTAINTY, severity=Severity.LOW,
                                  blocking=False, description=text, created_by="system:test",
                                  linked_records=[{"record_type": t, "record_id": str(r), "version": 1}
                                                  for t, r in links])
            s.add(exc)
            s.flush()
            append_event(s, actor="system:test", case_id=case_id, record_type="exception", record_id=exc.record_id,
                         action="exception.raised", after_value={"severity": "Low", "description": text}, reason=text)
        s.commit()
    events, sent = _audit(full_client, case_id, users.analyst)
    assert "secret" not in sent and "public 444" in sent
    assert all(e["after"]["severity"] == "Low" for e in events if e["actor"] == "system:test")
    _, full = _audit(full_client, case_id, users.reviewer)
    assert all(t in full for t in ("secret 111", "secret 222", "secret 333"))


def test_audit_masks_a_reviewers_unsourced_bank_figure(full_client, engine, seeded, users):  # noqa: F811
    """A bank figure typed in by a reviewer has no source document, and is still the bank's."""
    from app.core.audit_chain import append_event
    from app.models.extracted_field import ExtractedField

    with Session(engine) as s:
        rec = ExtractedField(case_id=seeded.case.id, field_name="bank.net_worth", created_by="user:x",
                             reporting_basis="Not applicable", availability="Available",
                             validation_status="Reviewer-entered")
        s.add(rec)
        s.flush()
        append_event(s, actor=f"user:{users.reviewer.id}", case_id=seeded.case.id, record_type="field",
                     record_id=rec.record_id, action="field.correct", reason="the CFO gave 987654321",
                     before_value={"version": 1, "value": None}, after_value={"version": 2, "value": "987654321"})
        s.commit()
    assert "987654321" not in _audit(full_client, seeded.case.id, users.analyst)[1]
    assert "987654321" in _audit(full_client, seeded.case.id, users.reviewer)[1]


def test_audit_masking_never_touches_the_stored_events(full_client, engine, seeded, users):  # noqa: F811
    from app.core.audit_chain import verify_stored_chain
    from app.models.audit_event import AuditEvent

    _audit(full_client, seeded.case.id, users.public_analyst)
    with Session(engine) as s:
        assert verify_stored_chain(s) == (True, None)
        assert "180000000" in json.dumps([e.after_value for e in s.scalars(select(AuditEvent))])
