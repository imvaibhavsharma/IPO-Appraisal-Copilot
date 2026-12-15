"""Demo loader (scripts/seed_demo.py): refuses without its sources, uses the frontend mocks' fixed IDs, and its
fingerprint carries no IDs (two loads of the same inputs compare equal). The full load runs in the API image."""

import json
import sys
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))

import seed_demo  # noqa: E402


def test_missing_sources_stop_the_load(tmp_path, capsys):
    assert seed_demo.main(["--data", str(tmp_path)]) == 2
    out = capsys.readouterr().out
    assert "rhp.pdf" in out and "exposure_summary.csv" in out


def test_package_run_files_the_official_inputs_as_confidential_and_keeps_the_simulated_bank_files(tmp_path):
    docs = seed_demo.documents(tmp_path / "data", tmp_path / "pkg")
    package = [d for d in docs if d[0].parent == tmp_path / "pkg"]
    assert len(package) == len(seed_demo.PACKAGE_DOCS) and all(d[4] == "Confidential" and not d[5] for d in package)
    assert {d[1] for d in package} >= {"rhp", "price_band_ad_en", "anchor_filing", "official_filing", "rating_rationale"}
    assert [d[0].name for d in docs if d[5]] == ["exposure_summary.csv", "pending_commitments.csv"]   # still simulated
    assert not any("drhp" in d[0].name for d in package)
    assert seed_demo.main(["--data", str(tmp_path), "--package", str(tmp_path / "pkg")]) == 2      # files missing


def test_bank_files_replace_the_simulated_ones_as_confidential_not_simulated(tmp_path):
    docs = seed_demo.documents(tmp_path / "data", tmp_path / "pkg", tmp_path / "bank")
    bank = [d for d in docs if d[0].parent == tmp_path / "bank"]
    assert [d[0].name for d in bank] == ["exposure_summary.csv", "pending_commitments.csv"]
    assert all(d[1] == "exposure_summary" and d[4] == "Confidential" and not d[5] for d in bank)
    assert not any(d[5] for d in docs)                                         # nothing simulated is filed
    assert seed_demo.main(["--data", str(tmp_path), "--bank-files", str(tmp_path / "bank")]) == 2


def test_ids_are_the_frontend_mocks_ids():
    mocks = BACKEND.parent / "frontend" / "src" / "mocks"
    me = json.loads((mocks / "me.json").read_text(encoding="utf-8"))["user"]
    assert str(seed_demo.uid("user", "reviewer")) == me["user_id"]
    case = json.loads((mocks / "case.json").read_text(encoding="utf-8"))
    assert str(seed_demo.DEMO_CASE_ID) == case.get("case_id", case.get("case", {}).get("case_id"))


def test_users_are_created_once(session):
    from app.models.user import User

    first = seed_demo.ensure_users(session)
    again = seed_demo.ensure_users(session)
    assert first == again and session.query(User).count() == len(seed_demo.USERS)
    assert session.get(User, uuid.UUID(first["reviewer2"])).role.value == "Reviewer"


def test_the_fingerprint_carries_no_ids(session):
    a, summary = seed_demo.fingerprint(session, uuid.uuid4())
    b, _ = seed_demo.fingerprint(session, uuid.uuid4())
    assert a == b and len(a) == 16 and summary["fields"] == 0


def test_a_json_value_is_fingerprinted_the_same_on_sqlite_and_postgresql():
    """PostgreSQL's JSONB gives a stored object back with its keys reordered; SQLite keeps them as written. The
    fingerprint compares the content, so the same inputs give the same fingerprint on both databases."""
    from decimal import Decimal

    written = [{"name": "A", "shares": "10", "bbox": [1.0, 2.0], "category": None}]
    reordered = [{"bbox": [1.0, 2.0], "category": None, "name": "A", "shares": "10"}]
    assert seed_demo.canonical(written) == seed_demo.canonical(reordered)
    assert seed_demo.canonical(Decimal("700.00")) == repr(Decimal("700.00"))      # scalars as before
    assert seed_demo.canonical([{"a": 1}]) != seed_demo.canonical([{"a": 2}])


def test_stage_timings_print_one_line_of_seconds_per_stage_in_run_order():
    result = {"extraction": {"timings": {"s2_parse": 12.34, "s5_validate": 0.5}},
              "generate": {"timings": {"s6_calculate": 1.0, "s8_excel": 20.06}}}
    assert seed_demo.stage_timings(result) == "s2_parse 12.3 s, s5_validate 0.5 s, s6_calculate 1.0 s, s8_excel 20.1 s"
    assert seed_demo.stage_timings({}) == "none recorded"


def test_reviewer_inputs_are_followed_by_a_regeneration_from_a_new_frozen_version(monkeypatch):
    """A reviewer input changes a field after the outputs were built: the analyst regenerates, as in the app, so the
    frozen version and the IC Note carry it (the rubric's "reviewer can correct, approve, regenerate")."""
    from app.api import jobs

    calls = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"job_id": "j-1"}

    class Client:
        def post(self, url, headers=None, json=None):
            calls.append((url, headers, json))
            return Response()

    class Job:
        status, error, result = "done", None, {"generate": {"timings": {"s6_calculate": 0.2}}}

    monkeypatch.setattr(jobs.JOBS, "get", lambda job_id: Job() if job_id == "j-1" else None)
    assert seed_demo.regenerate(Client(), "case-1", {"X-Demo-User": "analyst"}) is True
    assert calls == [("/api/v1/cases/case-1/outputs", {"X-Demo-User": "analyst"}, {})]
    Job.status, Job.error = "failed", "boom"
    assert seed_demo.regenerate(Client(), "case-1", {"X-Demo-User": "analyst"}) is False
