"""
API foundations: demo-user auth, roles, maker-checker, optimistic locking, the error envelope, Confidential
access logging, pagination, and serializer shapes checked key for key against frontend/src/mocks.

The routes below exist only in this test; they exercise app/api/deps.py and app/api/errors.py the way the real
routers will.
"""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Annotated

import pymupdf
import pytest
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api import deps, serializers
from app.api.deps import CurrentUser
from app.models.enums import Role
from app.models.user import User
from tests.api_support import API_PREFIX, as_user, make_client, users  # noqa: F401  (users is a fixture)

MOCKS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks"
ReviewerOrIc = Annotated[User, Depends(deps.require_role(Role.REVIEWER, "IC member"))]


# --- a router that uses every dependency and guard -------------------------------------------------------------
class Write(BaseModel):
    base_version: int | None = None
    reason: str | None = None


def _router() -> APIRouter:
    r = APIRouter()

    @r.get("/whoami")
    def whoami(user: CurrentUser) -> dict:
        return {"user": serializers.user(user)}

    @r.post("/reviewer-only")
    def reviewer_only(user: ReviewerOrIc) -> dict:
        return {"ok": True, "role": user.role.value}

    @r.post("/approve")
    def approve(maker: str, user: CurrentUser) -> dict:
        deps.ensure_not_maker(user, maker, "this case")
        return {"approved_by": deps.actor_of(user)}

    @r.post("/records/write")
    def write(body: Write, user: CurrentUser) -> dict:
        deps.check_base_version(3, body.base_version)
        return {"reason": deps.require_reason(body.reason)}

    @r.get("/race")
    def race() -> dict:
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed: record_id, version"))

    @r.post("/cases/{case_id}/touch")
    def touch(case_id: str, db: deps.DB, user: CurrentUser) -> dict:
        case = deps.get_case(db, case_id)
        deps.ensure_case_writable(case)
        deps.ensure_not_running(case)
        return {"state": case.state.value}

    @r.get("/documents/{document_id}/secret")
    def secret(document_id: str, db: deps.DB, user: CurrentUser) -> dict:
        from app.models.document import Document

        doc = db.get(Document, uuid.UUID(document_id))
        deps.ensure_cleared(user, doc.confidentiality)
        if doc.confidentiality.value == "Confidential":
            deps.log_confidential_access(db, user, record_type="document", record_id=doc.id)
        return {"file_name": doc.file_name}

    return r


@pytest.fixture
def client(engine, users):  # noqa: F811
    return make_client(engine, None, _router())


def _err(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    return body["error"]


# --- auth ------------------------------------------------------------------------------------------------------
def test_demo_user_header_names_the_user_and_matches_the_me_mock(client, users):  # noqa: F811
    resp = client.get(f"{API_PREFIX}/whoami", headers=as_user(users.reviewer))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"] == {"user_id": str(users.reviewer.id), "name": "Demo Reviewer", "role": "Reviewer",
                            "clearance": "Confidential"}
    mock = json.loads((MOCKS / "me.json").read_text(encoding="utf-8"))
    assert set(body["user"]) == set(mock["user"])


@pytest.mark.parametrize("header", [None, "", "not-a-uuid", str(uuid.uuid4())])
def test_missing_malformed_or_unknown_user_is_refused_never_defaulted(client, header):
    headers = {} if header is None else {"X-Demo-User": header}
    _err(client.get(f"{API_PREFIX}/whoami", headers=headers), 403, "forbidden")


def test_inactive_user_is_refused(client, users):  # noqa: F811
    _err(client.get(f"{API_PREFIX}/whoami", headers=as_user(users.inactive)), 403, "forbidden")


# --- roles and maker-checker -----------------------------------------------------------------------------------
def test_roles_are_enforced_by_the_api(client, users):  # noqa: F811
    assert client.post(f"{API_PREFIX}/reviewer-only", headers=as_user(users.reviewer)).json()["role"] == "Reviewer"
    assert client.post(f"{API_PREFIX}/reviewer-only", headers=as_user(users.ic)).status_code == 200
    err = _err(client.post(f"{API_PREFIX}/reviewer-only", headers=as_user(users.analyst)), 403, "forbidden")
    assert err["details"]["role"] == "Analyst" and "Reviewer" in err["details"]["allowed"]


def test_maker_cannot_approve_their_own_work(client, users):  # noqa: F811
    maker = deps.actor_of(users.reviewer)
    _err(client.post(f"{API_PREFIX}/approve", params={"maker": maker}, headers=as_user(users.reviewer)),
         403, "forbidden")
    ok = client.post(f"{API_PREFIX}/approve", params={"maker": maker}, headers=as_user(users.reviewer2))
    assert ok.status_code == 200 and ok.json()["approved_by"] == deps.actor_of(users.reviewer2)


# --- optimistic locking and reasons ----------------------------------------------------------------------------
def test_stale_or_missing_base_version_is_a_version_conflict_with_the_latest(client, users):  # noqa: F811
    for body in ({"base_version": 2, "reason": "x"}, {"reason": "x"}):
        err = _err(client.post(f"{API_PREFIX}/records/write", json=body, headers=as_user(users.analyst)),
                   409, "version_conflict")
        assert err["details"] == {"latest_version": 3}


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_writes_need_a_non_empty_reason(client, users, reason):  # noqa: F811
    err = _err(client.post(f"{API_PREFIX}/records/write", json={"base_version": 3, "reason": reason},
                           headers=as_user(users.analyst)), 422, "reason_required")
    assert err["details"]["field"] == "reason"
    ok = client.post(f"{API_PREFIX}/records/write", json={"base_version": 3, "reason": "  per the RHP "},
                     headers=as_user(users.analyst))
    assert ok.json() == {"reason": "per the RHP"}


def test_a_lost_race_on_the_unique_version_is_a_version_conflict(client):
    _err(client.get(f"{API_PREFIX}/race"), 409, "version_conflict")


# --- envelope for framework errors -----------------------------------------------------------------------------
def test_bad_body_unknown_route_and_wrong_method_use_the_envelope(client, users):  # noqa: F811
    err = _err(client.post(f"{API_PREFIX}/records/write", json={"base_version": "three"},
                           headers=as_user(users.analyst)), 422, "validation_error")
    assert err["details"]["errors"][0]["loc"][-1] == "base_version"
    _err(client.get(f"{API_PREFIX}/nowhere"), 404, "not_found")
    _err(client.get(f"{API_PREFIX}/records/write"), 405, "bad_request")


def test_real_app_keeps_health_unprefixed_and_uses_the_envelope_under_api_v1():
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"
    _err(c.get(f"{API_PREFIX}/no-such-endpoint"), 404, "not_found")


# --- case guards -----------------------------------------------------------------------------------------------
def _case(engine, state):
    from sqlalchemy.orm import Session

    from app.models.case import Case
    from app.models.enums import IpoType

    with Session(engine, expire_on_commit=False) as s:
        c = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, state=state,
                 appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC), created_by="user:x")
        s.add(c)
        s.commit()
        return c


def test_case_guards_not_found_locked_and_busy(client, engine, users):  # noqa: F811
    from app.pipeline.states import CaseState

    h = as_user(users.analyst)
    _err(client.post(f"{API_PREFIX}/cases/{uuid.uuid4()}/touch", headers=h), 404, "not_found")
    _err(client.post(f"{API_PREFIX}/cases/not-a-uuid/touch", headers=h), 404, "not_found")
    assert client.post(f"{API_PREFIX}/cases/{_case(engine, CaseState.IN_REVIEW).id}/touch",
                       headers=h).json() == {"state": "In review"}
    for state in (CaseState.APPROVED, CaseState.ARCHIVED):
        _err(client.post(f"{API_PREFIX}/cases/{_case(engine, state).id}/touch", headers=h), 409, "case_locked")
    busy = client.post(f"{API_PREFIX}/cases/{_case(engine, CaseState.EXTRACTING).id}/touch", headers=h)
    err = _err(busy, 503, "pipeline_busy")
    assert err["details"]["retry_after_seconds"] > 0 and busy.headers["Retry-After"]


# --- clearance and Confidential access logging -----------------------------------------------------------------
def test_confidential_needs_clearance_and_every_access_is_logged(client, engine, users, tmp_path):  # noqa: F811
    from sqlalchemy.orm import Session

    from app.core.audit_chain import verify_stored_chain
    from app.core.storage import LocalStorage
    from app.models.audit_event import AuditEvent
    from app.models.enums import Confidentiality, DocumentType
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    with Session(engine, expire_on_commit=False) as s:
        doc = ingest(s, LocalStorage(tmp_path), _pdf("exposure"),
                     DocumentMeta("exposure.pdf", DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL),
                     uploaded_by="user:admin").document
        s.commit()
    url = f"{API_PREFIX}/documents/{doc.id}/secret"
    err = _err(client.get(url, headers=as_user(users.analyst)), 403, "forbidden")
    assert err["details"] == {"clearance": "Internal", "required": "Confidential"}
    assert client.get(url, headers=as_user(users.reviewer)).json() == {"file_name": "exposure.pdf"}
    with Session(engine) as s:
        (ev,) = s.scalars(select(AuditEvent).where(AuditEvent.action == "confidential.read")).all()
        assert ev.actor == f"user:{users.reviewer.id}" and ev.record_id == doc.id
        assert verify_stored_chain(s) == (True, None)


# --- pagination ------------------------------------------------------------------------------------------------
def test_pagination_cursor_round_trips_and_ends_with_null():
    items = list(range(7))
    page, cur = serializers.paginate(items, None, 3)
    assert page == [0, 1, 2] and cur
    page, cur = serializers.paginate(items, cur, 3)
    assert page == [3, 4, 5]
    page, cur = serializers.paginate(items, cur, 3)
    assert page == [6] and cur is None


def test_malformed_cursor_is_a_bad_request():
    from app.api.errors import ApiError

    with pytest.raises(ApiError) as e:
        serializers.decode_cursor("%%%")
    assert e.value.status == 400 and e.value.code == "bad_request"


# --- serializer shapes against the frontend mocks --------------------------------------------------------------
def _pdf(text: str) -> bytes:
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), f"{text} document", fontname="helv")
    return pdf.tobytes()


def _mock_item(name: str, key: str = "items") -> dict:
    return json.loads((MOCKS / name).read_text(encoding="utf-8"))[key][0]


def _keys(d: dict) -> set[str]:
    return {k for k in d if not k.startswith("_")}


@pytest.fixture
def resolved(session, tmp_path):
    """A case with an RHP and a snapshot: one agreed field, one Conflict with its exception, page rows."""
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.document import CaseDocument
    from app.models.enums import Confidentiality, DocumentType, ExtractionMethod, IpoType, ReportingBasis
    from app.models.field_candidate import FieldCandidate
    from app.models.page import Page
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import resolve_case

    store = LocalStorage(tmp_path)
    case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="user:analyst",
                appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(case)
    session.flush()
    docs = {}
    for t in ("rhp", "approved_snapshot"):
        d = ingest(session, store, _pdf(t), DocumentMeta(f"{t}.pdf", DocumentType(t), Confidentiality.PUBLIC),
                   uploaded_by="user:analyst").document
        session.add(CaseDocument(case_id=case.id, document_id=d.id, linked_by="user:analyst"))
        session.add(Page(document_id=d.id, page_index=0, printed_label=None, section="Capital structure",
                         width=595, height=842))
        docs[t] = d
    session.flush()

    def fc(doc, field, value, raw):
        c = FieldCandidate(case_id=case.id, field_name=field, reporting_basis=ReportingBasis.NOT_APPLICABLE,
                           raw_text=raw, method=ExtractionMethod.TEXT, dedupe_key=uuid.uuid4().hex,
                           source_document_id=doc.id, page_index=0, section="Capital structure",
                           bbox=[1.5, 2.0, 3.0, 4.0], base_unit="shares" if raw else None)
        c.value = value
        session.add(c)
        session.flush()
        return c

    fc(docs["rhp"], "shareholding.pre_issue_shares", D("57282100"), "57,282,100")
    fc(docs["approved_snapshot"], "shareholding.pre_issue_shares", D("57282100"), "5,72,82,100")
    top = fc(docs["rhp"], "issue.listing_exchanges", ["BSE", "NSE"], None)
    fc(docs["approved_snapshot"], "issue.listing_exchanges", ["BSE"], None)
    resolve_case(session, case.id)
    session.commit()
    return case, docs, top


def _by_name(session, case):
    from app.pipeline.s5_validate.resolver import latest_fields

    return {r.field_name: r for r in latest_fields(session, case.id)}


def test_extracted_field_has_the_contract_shape_and_exact_values(session, resolved):
    case, docs, top = resolved
    ctx = serializers.CaseContext(session, case.id)
    by = _by_name(session, case)
    shares = serializers.extracted_field(by["shareholding.pre_issue_shares"], ctx)
    assert _keys(shares) == _keys(_mock_item("fields.consolidated.json"))
    assert shares["value"] == "57282100" and shares["value_kind"] == "decimal"
    assert shares["validation_basis"] == "two_documents" and shares["confidence"] == "Medium-High"
    assert shares["group"] == "Shareholding" and shares["label"] == "Pre-issue shares" and shares["critical"]
    assert shares["candidate_count"] == 2 and shares["created_at"].endswith("Z")
    src = shares["source"]
    assert _keys(src) == _keys(_mock_item("fields.consolidated.json")["source"])
    assert src["doc_type"] == "rhp" and src["page_index"] == 0 and src["page_width"] == 595
    assert src["bbox"] == [1.5, 2.0, 3.0, 4.0]

    listing = serializers.extracted_field(by["issue.listing_exchanges"], ctx)
    assert listing["value"] is None and listing["display_value"] is None and listing["value_kind"] == "list"
    assert listing["validation_status"] == "Conflict" and listing["suggested_candidate_id"] == str(top.id)
    assert len(listing["open_exception_ids"]) == 1


def test_candidates_have_the_contract_shape_rank_and_flags(session, resolved):
    case, docs, top = resolved
    ctx = serializers.CaseContext(session, case.id)
    rec = _by_name(session, case)["issue.listing_exchanges"]
    out = [serializers.field_candidate(c, rec, ctx) for c in ctx.candidates_of(rec)]
    mock = json.loads((MOCKS / "candidates.json").read_text(encoding="utf-8"))
    mock_item = next(iter(mock["by_field"].values()))["items"][0]
    assert all(_keys(c) == _keys(mock_item) for c in out)
    by_doc = {c["source"]["doc_type"]: c for c in out}
    assert by_doc["rhp"]["suggested"] and not by_doc["rhp"]["chosen"] and by_doc["rhp"]["source_rank"] == 1
    assert by_doc["approved_snapshot"]["source_rank"] > 1 and by_doc["rhp"]["value"] == ["BSE", "NSE"]


def test_document_page_and_audit_event_shapes(session, resolved):
    from app.models.audit_event import AuditEvent
    from app.models.page import Page

    case, docs, _ = resolved
    ctx = serializers.CaseContext(session, case.id)
    d = serializers.document(docs["rhp"])
    assert _keys(d) == _keys(_mock_item("documents.json"))
    assert d["scope"] == "Case" and d["confidentiality"] == "Public" and d["ingested_at"].endswith("Z")

    p = serializers.page(session.scalars(select(Page)).first())
    mock_pages = json.loads((MOCKS / "pages.json").read_text(encoding="utf-8"))["pages"]
    assert _keys(p) == _keys(next(iter(mock_pages.values())))

    by_id = serializers.users_by_id(session)
    events = [serializers.audit_event(e, ctx, by_id) for e in session.scalars(select(AuditEvent))]
    assert events and all(_keys(e) == _keys(_mock_item("audit-events.json")) for e in events)
    assert {e["actor_type"] for e in events} >= {"system"}


def test_labels_come_from_the_catalogue_and_match_the_mocks():
    assert serializers.label("issuer.industry") == "Industry (bank classification)"
    assert serializers.label("financial.segment_revenue.night_vision") == "Segment revenue (night vision)"
    assert serializers.label("issue.not_in_catalogue") == "Not in catalogue"
    for name in ("fields.consolidated.json", "fields.standalone.json"):
        for item in json.loads((MOCKS / name).read_text(encoding="utf-8"))["items"]:
            assert serializers.label(item["field_name"]) == item["label"], item["field_name"]


def test_jsonable_never_emits_floats_or_exponents():
    out = serializers.jsonable({"a": D("1E+7"), "b": [D("0.250")], "c": uuid.UUID(int=1)})
    assert out == {"a": "10000000", "b": ["0.250"], "c": "00000000-0000-0000-0000-000000000001"}
