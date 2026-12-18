"""
Exception Report (design §9.2): grouped by type and severity, every row with its linked records and source page,
built from the frozen case version, on a synthetic case resolved by the real pipeline.
"""

import io
from datetime import UTC, datetime

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case_version import CaseVersion
from app.models.enums import (Availability, ExceptionStatus, ExceptionType, ReportingBasis, Severity,
                              ValidationStatus)
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.pipeline.s8_generate import exception_report as er
from app.pipeline.s8_generate.excel_recalc import soffice_path
from tests.api_support import seed_case, users  # noqa: F401  (users: fixture)
from tests.api_support import assert_excel_views_valid

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def seeded(engine, storage, users):  # noqa: F811
    return seed_case(engine, storage, users.analyst)


def _field(s, case_id, name) -> ExtractedField:
    return s.scalars(select(ExtractedField).where(ExtractedField.case_id == case_id,
                                                  ExtractedField.field_name == name)).first()


def _raise(s, case_id, type_, severity, description, links=(), **kw) -> ExceptionRecord:
    exc = ExceptionRecord(case_id=case_id, type=type_, severity=severity, description=description, created_by="test",
                          linked_records=[{"record_type": t, "record_id": str(r.record_id), "version": r.version}
                                          for t, r in links], **kw)
    s.add(exc)
    s.flush()
    return exc


def _generate(s, storage, case_id, monkeypatch):
    """run_generate with LibreOffice stubbed, then the report without its PDF."""
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    monkeypatch.setattr(er, "to_pdf", lambda xlsx, timeout=180: None)
    orchestrator.run_generate(s, storage, case_id, generated_at=NOW)
    out = er.generate(s, storage, case_id, generated_at=NOW)
    assert_excel_views_valid(storage.get(out.files["xlsx"]))
    return out, load_workbook(io.BytesIO(storage.get(out.files["xlsx"])))


def _rows(ws) -> list[dict]:
    head = [c.value for c in ws[2]]
    return [dict(zip(head, r, strict=False)) for r in ws.iter_rows(min_row=3, values_only=True) if r[0] is not None
            and isinstance(r[0], int)]


def test_every_row_shows_its_linked_records_and_source_page(engine, storage, seeded, monkeypatch):
    with Session(engine) as s:
        cid = seeded.case.id
        from app.models.calculated_metric import CalculatedMetric
        from app.pipeline.s6_calculate.records import calculate_case

        calculate_case(s, cid)
        pat = _field(s, cid, "financial.pat")
        cap = s.scalars(select(CalculatedMetric).where(CalculatedMetric.case_id == cid,
                                                       CalculatedMetric.metric == "market_cap_post_issue")).first()
        _raise(s, cid, ExceptionType.LOW_CONFIDENCE, Severity.MEDIUM, "PAT is low confidence", [("field", pat)])
        _raise(s, cid, ExceptionType.CALCULATION_GUARD, Severity.MEDIUM, "market cap check", [("metric", cap)])
        _, wb = _generate(s, storage, cid, monkeypatch)
    rows = {r["Description"]: r for r in _rows(wb["Exceptions"])}
    low = rows["PAT is low confidence"]
    assert (low["Document"], low["Printed page"], low["PDF page"]) == ("rhp.pdf", "3", 3)      # page index 2
    assert low["Linked records"] == "Field: Restated profit after tax (Consolidated, FY26)"

    conflict = next(r for r in rows.values() if r["Type"] == "Conflicting value")
    assert (conflict["Document"], conflict["Printed page"], conflict["PDF page"]) == ("rhp.pdf", "2", 2)  # suggested
    linked = [r for r in _rows(wb["Linked records"]) if r["Exception"] == conflict["No."]]
    readings = {(r["Document"], r["PDF page"]): r["Value"] for r in linked if r["Document"]}
    assert readings == {("rhp.pdf", 2): "BSE; NSE", ("snapshot.pdf", 1): "BSE"}                # both sides, cited

    assert [r["Record type"] for r in linked] == ["Field", "Suggested reading", "Candidate"]

    guard = rows["market cap check"]                        # a calculated figure: the pages of its inputs
    assert guard["Document"] == "rhp.pdf" and guard["PDF page"] in (1, 3)
    pages = {(r["Document"], r["PDF page"]) for r in _rows(wb["Linked records"]) if r["Exception"] == guard["No."]}
    assert ("rhp.pdf", 1) in pages and ("rhp.pdf", 3) in pages                                 # shares and price


def test_an_exception_without_a_source_page_says_so(engine, storage, seeded, monkeypatch):
    with Session(engine) as s:
        missing = ExtractedField(case_id=seeded.case.id, field_name="issuer.industry", created_by="test",
                                 reporting_basis=ReportingBasis.NOT_APPLICABLE,
                                 availability=Availability.NOT_AVAILABLE_CRITICAL,
                                 validation_status=ValidationStatus.EXTRACTED)
        s.add(missing)
        s.flush()
        _raise(s, seeded.case.id, ExceptionType.MISSING_FIELD, Severity.CRITICAL, "industry missing",
               [("field", missing)], blocking=True)
        _raise(s, seeded.case.id, ExceptionType.POLICY_UNCERTAINTY, Severity.HIGH, "policy version unconfirmed")
        _, wb = _generate(s, storage, seeded.case.id, monkeypatch)
    rows = {r["Description"]: r for r in _rows(wb["Exceptions"])}
    assert rows["industry missing"]["Document"] == er.NOT_FOUND and rows["industry missing"]["PDF page"] is None
    assert rows["policy version unconfirmed"]["Document"] == er.NO_PAGE


def test_grouped_by_type_and_severity_with_counts_and_closure(engine, storage, seeded, users, monkeypatch):  # noqa: F811
    with Session(engine) as s:
        cid = seeded.case.id
        for sev in (Severity.LOW, Severity.CRITICAL, Severity.LOW):
            _raise(s, cid, ExceptionType.MISSING_FIELD, sev, f"missing {sev.value}")
        _raise(s, cid, ExceptionType.LOW_CONFIDENCE, Severity.MEDIUM, "closed one", status=ExceptionStatus.RESOLVED,
               resolution={"action": "resolve"}, rationale="checked on the page",
               resolved_by=f"user:{users.reviewer.id}", resolved_at=datetime(2026, 12, 14, 10, 30, tzinfo=UTC))
        _, wb = _generate(s, storage, cid, monkeypatch)
    rows = _rows(wb["Exceptions"])
    groups = [(r["Type"], r["Severity"]) for r in rows]
    assert len(set(groups)) == sum(1 for i, g in enumerate(groups) if i == 0 or groups[i - 1] != g)   # contiguous
    assert groups.index(("Missing field", "Critical")) < groups.index(("Missing field", "Low"))
    assert [r["No."] for r in rows] == list(range(1, len(rows) + 1))
    closed = next(r for r in rows if r["Description"] == "closed one")
    assert (closed["Status"], closed["Rationale"], closed["Reviewer"]) == ("Resolved", "checked on the page",
                                                                          "Demo Reviewer")
    assert closed["Closed at"] == "2026-12-14 10:30 UTC"
    counts = {r[0]: r[1:] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}
    assert counts["Missing field"] == (1, 0, 0, 2, 3, 3)                         # by severity, total, open


def test_built_from_the_frozen_version_and_stamped(engine, storage, seeded, monkeypatch):
    with Session(engine) as s:
        out, wb = _generate(s, storage, seeded.case.id, monkeypatch)
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == seeded.case.id)).one()
        cover = {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}
        assert cover["Manifest hash"] == cv.manifest_hash and cover["Case version"] == "1"
        assert cover["Status"].startswith("DRAFT") and "Simulated data" in cover["Status"]
        assert all("DRAFT" == ws.oddHeader.center.text and ws.protection.sheet for ws in wb)
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == er.ACTION)).one()
        assert ev.case_id == seeded.case.id and ev.record_id == cv.id
        assert ev.after_value["manifest_hash"] == cv.manifest_hash and set(ev.after_value["files"]) == {"xlsx"}
        assert out.files["xlsx"].startswith(f"outputs/{seeded.case.id}/v1/")
        assert out.notes == ["LibreOffice not installed: no PDF of the Exception Report"]


def test_a_report_made_after_the_case_is_approved_says_who_approved_it_and_when(engine, storage, seeded, users,  # noqa: F811
                                                                                  monkeypatch):
    from app.models.enums import ApprovalStatus

    with Session(engine) as s:
        _, wb = _generate(s, storage, seeded.case.id, monkeypatch)
        assert "Approved" not in {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}["Status"]
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == seeded.case.id)).one()
        cv.approval_status, cv.approved_by = ApprovalStatus.APPROVED, f"user:{users.reviewer.id}"
        cv.approved_at = datetime(2026, 12, 16, 10, 30, tzinfo=UTC)
        s.flush()
        out = er.generate(s, storage, seeded.case.id, generated_at=NOW)
        wb = load_workbook(io.BytesIO(storage.get(out.files["xlsx"])))
    status = {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}["Status"]
    assert status.startswith("Approved by Demo Reviewer on 2026-12-16 10:30 UTC (case version 1)")
    assert "For review" not in status and "Simulated data" in status


def test_exceptions_raised_after_the_freeze_are_listed_apart(engine, storage, seeded, monkeypatch):
    """The Excel reconciliation and the narrative guard run on the frozen version, so what they raise is not in
    its manifest: shown on a sheet of its own, never mixed in or left out."""
    with Session(engine) as s:
        _, wb = _generate(s, storage, seeded.case.id, monkeypatch)
        assert "Raised after this version" not in wb.sheetnames
        _raise(s, seeded.case.id, ExceptionType.EXCEL_MISMATCH, Severity.HIGH, "cells differ", blocking=True)
        out = er.generate(s, storage, seeded.case.id, generated_at=NOW)
        wb = load_workbook(io.BytesIO(storage.get(out.files["xlsx"])))
    assert "cells differ" not in {r["Description"] for r in _rows(wb["Exceptions"])}
    assert [r["Description"] for r in _rows(wb["Raised after this version"])] == ["cells differ"]


def test_text_from_a_document_is_never_a_formula(engine, storage, seeded, monkeypatch):
    with Session(engine) as s:
        _raise(s, seeded.case.id, ExceptionType.LOW_CONFIDENCE, Severity.LOW, "=HYPERLINK(\"http://x\")")
        _, wb = _generate(s, storage, seeded.case.id, monkeypatch)
    cells = [c for row in wb["Exceptions"].iter_rows(min_row=3) for c in row if str(c.value).startswith("=")]
    assert cells and all(c.data_type == "s" for c in cells)


def test_text_excel_cannot_hold_never_stops_the_report(engine, storage, seeded, monkeypatch):
    """PDF text can carry control characters, and a cell holds 32,767 characters: neither may fail the run."""
    with Session(engine) as s:
        _generate(s, storage, seeded.case.id, monkeypatch)
        _raise(s, seeded.case.id, ExceptionType.LOW_CONFIDENCE, Severity.LOW, "bad\x0bbyte")
        _raise(s, seeded.case.id, ExceptionType.LOW_CONFIDENCE, Severity.LOW, "long " + "x" * 40_000)
        out = er.generate(s, storage, seeded.case.id, generated_at=NOW)
        wb = load_workbook(io.BytesIO(storage.get(out.files["xlsx"])))
    shown = [r["Description"] for r in _rows(wb[er.LATER])]
    assert "badbyte" in shown and any(d.startswith("long ") and d.endswith(er.CUT) for d in shown)


def test_no_case_version_yet(engine, storage, seeded):
    with Session(engine) as s, pytest.raises(LookupError):
        er.generate(s, storage, seeded.case.id, generated_at=NOW)


@pytest.mark.skipif(soffice_path() is None, reason="LibreOffice not installed")
def test_pdf_through_libreoffice(engine, storage, seeded, monkeypatch):
    import pymupdf

    real = er.to_pdf
    with Session(engine) as s:
        out, _ = _generate(s, storage, seeded.case.id, monkeypatch)
        pdf = real(storage.get(out.files["xlsx"]))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    text = " ".join(" ".join(p.get_text().split()) for p in doc)
    assert "Conflicting value" in text and "rhp.pdf" in text and "DRAFT" in text
    assert doc[0].rect.width > doc[0].rect.height                                  # landscape
