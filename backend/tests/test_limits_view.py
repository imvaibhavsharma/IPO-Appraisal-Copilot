"""Limits and headroom on the Policy checks screen (api/limits_view.py): the IC Note's limits tables, read from the
case's latest records, evaluated by s7_policy/limits.py, amounts hidden above the user's clearance. Synthetic figures."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from tests.api_support import users  # noqa: F401

SIM_SUMMARY = "exposure_summary.csv"
CR = Decimal(10_000_000)


@pytest.fixture
def case(engine, tmp_path):
    from pathlib import Path

    from app.core.storage import LocalStorage
    from app.models.calculated_metric import CalculatedMetric
    from app.models.case import Case
    from app.models.enums import (Availability, Confidentiality, DocumentType, IpoType, ReportingBasis,
                                  ValidationStatus)
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    sim = Path(__file__).resolve().parents[2] / "data" / "simulated"
    with Session(engine, expire_on_commit=False) as s:
        c = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
                 appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
        s.add(c)
        s.flush()
        doc = ingest(s, LocalStorage(tmp_path), (sim / SIM_SUMMARY).read_bytes(),
                     DocumentMeta(SIM_SUMMARY, DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL,
                                  document_date=date(2026, 9, 30), simulated=True),
                     uploaded_by="test", case_id=c.id).document
        c.exposure_document_id = doc.id

        def field(name, value):
            f = ExtractedField(case_id=c.id, field_name=name, value=value, unit="INR",
                               reporting_basis=ReportingBasis.NOT_APPLICABLE, availability=Availability.AVAILABLE,
                               validation_status=ValidationStatus.EXTRACTED, created_by="test",
                               source_document_id=doc.id, page_index=0, page_label="E8")
            s.add(f)
            s.flush()
            return f

        tentative = field("bank.cme_portfolio_tentative", 70 * CR)
        mainboard = field("bank.cme_mainboard_ipo", 45 * CR)

        def metric(name, result, inputs):
            s.add(CalculatedMetric(case_id=c.id, metric=name, result=result, formula="x", unit="INR",
                                   reporting_basis=ReportingBasis.NOT_APPLICABLE, calc_code_version="t",
                                   created_by="test", inputs=[{"kind": "field", "record_id": str(f.record_id),
                                                               "version": f.version} for f in inputs]))

        metric("bank_limit_direct_cme", 100 * CR, [tentative])
        metric("bank_available_direct_cme", 30 * CR, [tentative])
        metric("bank_limit_single_ipo", 20 * CR, [tentative])
        metric("bank_limit_mainboard_ipo", 50 * CR, [mainboard])
        metric("bank_available_mainboard_ipo", 5 * CR, [mainboard])
        s.commit()
        return c


def _rows(engine, case, user, amount=None):
    """amount: the expected allotment (metric allotment_amount_25x, the amount R6 tests: the policy's limits are in
    terms of allotment); the application is 25 times it."""
    from app.api.case_view import rules_for
    from app.api.limits_view import limit_rows
    from app.api.serializers import CaseContext
    from app.models.calculated_metric import CalculatedMetric
    from app.models.case import Case
    from app.models.enums import ReportingBasis

    with Session(engine) as s:
        c = s.get(Case, case.id)
        if amount is not None:
            c.amount_tested = amount * 25
            s.add(CalculatedMetric(case_id=c.id, metric="allotment_amount_25x", result=amount, formula="x",
                                   unit="INR", reporting_basis=ReportingBasis.NOT_APPLICABLE, calc_code_version="t",
                                   created_by="test", inputs=[]))
            s.flush()
        return {(r["table"], r["name"]): r for r in limit_rows(s, c, CaseContext(s, c.id), user, rules_for(c))}


def test_each_limit_of_the_ic_note_tables_shows_its_headroom_and_the_smallest_is_binding(engine, case, users):  # noqa: F811
    rows = _rows(engine, case, users.reviewer, amount=10 * CR)
    direct = rows[("Limits", "Direct capital market exposure (regulatory)")]
    assert (direct["limit"], direct["utilisation"], direct["pending"], direct["amount_tested"], direct["headroom"]) == (
        str(100 * CR), str(70 * CR), "0", str(10 * CR), str(20 * CR))
    assert direct["status"] == "Conditional" and direct["snapshot_as_on"] == "2026-09-30" and direct["simulated"]
    assert "includes pending IPO amounts" in direct["status_reason"]
    assert "expected allotment" in direct["status_reason"]                  # not the application (25 times it)
    single = rows[("Limits", "Single IPO (internal)")]                  # per issue: nothing used before
    assert (single["utilisation"], single["headroom"]) == ("0", str(10 * CR))
    mainboard = rows[("Limits", "Total main-board IPOs (internal)")]    # 50 - 45 - 10 < 0
    assert mainboard["status"] == "Fail" and mainboard["headroom"] == str(-5 * CR) and mainboard["binding"]
    assert [r["name"] for r in rows.values() if r["binding"]] == [mainboard["name"]]
    sme = rows[("Limits", "SME IPOs (internal)")]                         # no figures in this version
    assert sme["status"] == "Manual review" and sme["limit"] is None and sme["headroom"] is None
    assert ("Regulatory limits", "Aggregate capital market exposure") in rows
    assert direct["display"]["headroom"] == "₹20.00 crore"


def test_without_an_amount_tested_the_headroom_is_the_amount_available(engine, case, users):  # noqa: F811
    direct = _rows(engine, case, users.reviewer)[("Limits", "Direct capital market exposure (regulatory)")]
    assert direct["amount_tested"] == "0" and direct["headroom"] == str(30 * CR)
    assert "no amount tested" in direct["status_reason"]


def test_a_user_without_clearance_sees_the_status_and_never_the_bank_figures(engine, case, users):  # noqa: F811
    rows = _rows(engine, case, users.analyst, amount=10 * CR)          # Internal clearance; the file is Confidential
    direct = rows[("Limits", "Direct capital market exposure (regulatory)")]
    assert direct["status"] == "Conditional"
    assert all(direct[k] is None for k in ("limit", "utilisation", "pending", "headroom"))
    assert {k: v for k, v in direct["display"].items() if k != "amount_tested"} == dict.fromkeys(
        ("limit", "utilisation", "pending", "headroom"), "Restricted (Confidential)")
    assert direct["amount_tested"] == str(10 * CR)                     # the analyst's own assumption stays shown
    assert str(70 * CR) not in repr(rows)
