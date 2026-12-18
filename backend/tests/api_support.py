"""
Shared fixtures and helpers for the API tests (tests/test_api_*.py). Import the fixtures into a test module:

    from tests.api_support import as_user, make_client, users  # noqa: F401  (fixtures)

- `users`: one demo user per role, plus a second reviewer and an inactive user (in-memory SQLite, `engine` from
  conftest.py).
- `make_client(engine, storage, *routers)`: a TestClient on an app with the contract's error envelope; the routers
  are mounted under /api/v1 like the real app, and get_db / get_session_factory / get_storage point at the test
  database and folder.
- `as_user(user)`: the X-Demo-User header.
"""

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api import deps
from app.api.errors import install_error_handlers
from app.models.enums import Confidentiality, Role

API_PREFIX = "/api/v1"


def make_app(engine, storage=None, *routers: APIRouter) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    for r in routers:
        app.include_router(r, prefix=API_PREFIX)

    def _db() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as s:
            yield s

    app.dependency_overrides[deps.get_db] = _db
    app.dependency_overrides[deps.get_session_factory] = lambda: sessionmaker(bind=engine, expire_on_commit=False)
    if storage is not None:
        app.dependency_overrides[deps.get_storage] = lambda: storage
    return app


def make_client(engine, storage=None, *routers: APIRouter) -> TestClient:
    # raise_server_exceptions=False: a handler bug shows up as a 500 response the test can assert on.
    return TestClient(make_app(engine, storage, *routers), raise_server_exceptions=False)


def as_user(user) -> dict[str, str]:
    return {"X-Demo-User": str(user.id)}


def pdf_bytes(text: str, pages: int = 1) -> bytes:
    import pymupdf

    pdf = pymupdf.open()
    for i in range(pages):
        pdf.new_page().insert_text((72, 72), f"{text} page {i + 1}", fontname="helv")
    return pdf.tobytes()


def seed_case(engine, storage, maker, *, state=None) -> SimpleNamespace:
    """A Tonbo-shaped case, resolved by the real pipeline (ingest + resolve_case):
    - rhp.pdf (Public, 3 pages) and approved_snapshot.pdf (Public), page rows with sizes;
    - exposure.pdf (Confidential, bank scope, simulated) carrying bank.industry_utilisation;
    - pre-issue shares agreed by two documents; listing exchanges in Conflict (a blocking exception);
    - PAT FY26 on both bases from the RHP; price band 665-700 from the RHP.
    Returns the case and documents and the IDs the tests need."""
    import uuid as _uuid
    from datetime import UTC, date, datetime
    from decimal import Decimal as D

    from app.models.case import Case
    from app.models.enums import (Confidentiality, DocumentScope, DocumentType, ExtractionMethod, IpoType,
                                  PeriodType, ReportingBasis)
    from app.models.field_candidate import FieldCandidate
    from app.models.page import Page
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import resolve_case
    from app.pipeline.states import CaseState

    NA = ReportingBasis.NOT_APPLICABLE
    with Session(engine, expire_on_commit=False) as s:
        case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD,
                    appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC), created_by=f"user:{maker.id}",
                    state=state or CaseState.IN_REVIEW)
        s.add(case)
        s.flush()
        specs = {"rhp": (DocumentType.RHP, Confidentiality.PUBLIC, DocumentScope.CASE, False, 3),
                 "snapshot": (DocumentType.APPROVED_SNAPSHOT, Confidentiality.PUBLIC, DocumentScope.CASE, False, 1),
                 "exposure": (DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL, DocumentScope.BANK, True, 1)}
        docs = {}
        for key, (t, conf, scope, sim, n) in specs.items():
            d = ingest(s, storage, pdf_bytes(key, n), DocumentMeta(f"{key}.pdf", t, conf, scope=scope, simulated=sim,
                                                                   document_date=date(2026, 9, 30)),
                       uploaded_by=f"user:{maker.id}", case_id=case.id).document
            for i in range(n):
                s.add(Page(document_id=d.id, page_index=i, printed_label=str(i + 1) if key == "rhp" else None,
                           section="Capital structure", width=595, height=842))
            docs[key] = d
        s.flush()

        def fc(doc, field, value, raw, *, basis=NA, page=0, unit=None, fy=None):
            c = FieldCandidate(case_id=case.id, field_name=field, reporting_basis=basis, raw_text=raw,
                               method=ExtractionMethod.TEXT, dedupe_key=_uuid.uuid4().hex, source_document_id=doc.id,
                               page_index=page, page_label=str(page + 1) if doc is docs["rhp"] else None,
                               section="Capital structure", bbox=[10.0, 20.0, 30.0, 40.0], base_unit=unit)
            if fy:
                c.period_type, c.period_start, c.period_end = PeriodType.FULL_YEAR, date(fy - 1, 4, 1), date(fy, 3, 31)
                c.period_months, c.period_label = 12, f"FY{fy % 100}"
            c.value = value
            s.add(c)
            s.flush()
            return c

        fc(docs["rhp"], "shareholding.pre_issue_shares", D("57282100"), "57,282,100", unit="shares")
        fc(docs["snapshot"], "shareholding.pre_issue_shares", D("57282100"), "5,72,82,100", unit="shares")
        top = fc(docs["rhp"], "issue.listing_exchanges", ["BSE", "NSE"], None, page=1)
        fc(docs["snapshot"], "issue.listing_exchanges", ["BSE"], None)
        fc(docs["rhp"], "issue.price_band_lower", D("665"), "665", unit="INR_per_share", page=2)
        fc(docs["rhp"], "issue.price_band_upper", D("700"), "700", unit="INR_per_share", page=2)
        fc(docs["rhp"], "financial.pat", D("508800000"), "508.80", basis=ReportingBasis.CONSOLIDATED, unit="INR",
           page=2, fy=2026)
        fc(docs["rhp"], "financial.pat", D("498100000"), "498.10", basis=ReportingBasis.STANDALONE, unit="INR",
           page=2, fy=2026)
        fc(docs["exposure"], "bank.industry_utilisation", D("180000000"), "18.00", unit="INR")
        resolve_case(s, case.id)
        s.commit()
        return SimpleNamespace(case=case, docs=docs, suggested=top)


@pytest.fixture
def users(engine) -> SimpleNamespace:
    """analyst (Internal clearance), public_analyst, reviewer and reviewer2 (Confidential), ic (IC member),
    admin, viewer (Demo viewer), inactive (a Reviewer who left)."""
    from app.models.user import User

    spec = {
        "analyst": ("Demo Analyst", Role.ANALYST, Confidentiality.INTERNAL, True),
        "public_analyst": ("Public Analyst", Role.ANALYST, Confidentiality.PUBLIC, True),
        "reviewer": ("Demo Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, True),
        "reviewer2": ("Second Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, True),
        "ic": ("IC Member", Role.IC_MEMBER, Confidentiality.CONFIDENTIAL, True),
        "admin": ("Admin", Role.ADMIN, Confidentiality.PUBLIC, True),
        "viewer": ("Demo Viewer", Role.DEMO_VIEWER, Confidentiality.PUBLIC, True),
        "inactive": ("Former Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, False),
    }
    out = {}
    with Session(engine, expire_on_commit=False) as s:
        for key, (name, role, clearance, active) in spec.items():
            u = User(name=name, role=role, clearance=clearance, active=active)
            s.add(u)
            out[key] = u
        s.commit()
    return SimpleNamespace(**out)


def assert_excel_views_valid(xlsx: bytes) -> None:
    """Excel repairs a workbook whose sheet view selects a pane the sheet does not have ("Repaired Records: View");
    LibreOffice does not mind, so the recalculation check cannot catch it."""
    import re
    import zipfile
    from io import BytesIO

    z = zipfile.ZipFile(BytesIO(xlsx))
    for name in z.namelist():
        if not name.startswith("xl/worksheets/sheet"):
            continue
        view = re.search(r"<sheetView\b.*?</sheetView>", z.read(name).decode("utf-8"), re.S)
        if view is None:
            continue
        panes = set(re.findall(r'<pane\b[^>]*activePane="(\w+)"', view.group(0)))
        has_pane = "<pane" in view.group(0)
        for pane in re.findall(r'<selection\b[^>]*pane="(\w+)"', view.group(0)):
            assert has_pane, (name, f"selection in pane {pane} but the sheet has no frozen pane")
        assert panes or not has_pane or "activePane" not in view.group(0), name
