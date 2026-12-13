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
    assert case["current_version"] is None and case["price_band"] is None and case["amount_tested"] is None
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
