"""The five required records with the problem statement's field names, built from one frozen case version."""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import LocalStorage
from app.models.case_version import CaseVersion
from app.schemas import records
from tests.api_support import seed_case, users  # noqa: F401  (users: fixture)

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
PROBLEM_STATEMENT = Path(__file__).resolve().parents[2] / "docs" / "references" / "problem-statement.pdf"


@pytest.fixture
def case_id(engine, tmp_path, users, monkeypatch):  # noqa: F811
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "check", lambda xlsx, expected, timeout=180: None)
    storage = LocalStorage(tmp_path / "storage")
    seeded = seed_case(engine, storage, users.analyst)
    with Session(engine) as s:
        orchestrator.run_generate(s, storage, seeded.case.id, generated_at=NOW)
        s.commit()
    return seeded.case.id


def _snake(words: str) -> str:
    return re.sub(r"[^a-z]+", "_", words.lower()).strip("_")


@pytest.mark.skipif(not PROBLEM_STATEMENT.exists(), reason="problem statement not in the checkout")
def test_the_required_names_are_the_problem_statements_own():
    text = " ".join(" ".join(p.get_text() for p in pymupdf.open(PROBLEM_STATEMENT)).split())
    for record, names in records.REQUIRED.items():
        i = text.index(record, text.index("Required components"))
        printed = re.split("|".join([*records.REQUIRED, "Page"]), text[i + len(record):])[0]
        assert [_snake(w) for w in re.split(r",| and ", printed)] == names, record


def test_each_record_type_has_the_required_names_first_and_nothing_else_but_system():
    models = {"Extracted Field Record": records.ExtractedFieldRecord,
              "Calculated Metric Record": records.CalculatedMetricRecord,
              "Compliance Test Record": records.ComplianceTestRecord,
              "IC Note Section": records.IcNoteSectionRecord, "Audit Event": records.AuditEventRecord}
    for record, model in models.items():
        assert list(model.model_fields) == records.REQUIRED[record] + ["system"], record


def test_the_export_is_the_frozen_version_with_decimals_as_strings(engine, case_id):
    with Session(engine) as s:
        out = records.export(s, case_id)
        cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)).one()
        assert (out.case_version, out.manifest_hash) == (cv.version_number, cv.manifest_hash)
        assert len(out.extracted_fields) == len(cv.manifest["extracted_fields"])
        assert len(out.calculated_metrics) == len(cv.manifest["calculated_metrics"])
        assert out.compliance_tests and out.ic_note_sections and out.audit_events
    band = next(f for f in out.extracted_fields if f.field_name == "issue.price_band_upper")
    assert isinstance(band.value, Decimal) and band.source_file.file_name and band.page_section.page_label
    dumped = json.loads(out.model_dump_json())
    upper = next(f for f in dumped["extracted_fields"] if f["field_name"] == "issue.price_band_upper")
    assert isinstance(upper["value"], str) and Decimal(upper["value"]) == band.value      # never a float
    assert all(t["policy_clause"] and t["rule"].startswith("R") for t in dumped["compliance_tests"]
               if t["rule"][:1] == "R")
    assert dumped["audit_events"][0]["user_system_action"].count(": ") >= 1


def test_no_case_version_is_refused(engine, tmp_path, users):  # noqa: F811
    seeded = seed_case(engine, LocalStorage(tmp_path), users.analyst)
    with Session(engine) as s, pytest.raises(LookupError):
        records.export(s, seeded.case.id)
