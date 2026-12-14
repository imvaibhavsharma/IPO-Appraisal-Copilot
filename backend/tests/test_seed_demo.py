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
