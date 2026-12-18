"""
Loads the frozen Tonbo demo case: the demo users, the case, its documents and one full pipeline run, through the
API's own endpoints (in-process), so the case is exactly what an analyst would get from the review workspace.

- Frozen and reproducible: the Tonbo PDFs (data/raw/tonbo, never in git; see data/sources.yaml) and the simulated
  bank files (data/simulated, labelled Simulated data); appraisal as-of 17 Oct 2026 09:00 IST (the date of
  the bank's IC Note; decision 14 Dec 2026); application
  (amount tested) ₹375 crore, so the expected allotment R5 and R6 test is ₹15 crore at 25x; LLM provider
  forced to mock, so the vision reader and the narrative replay the recorded answers in
  tests/fixtures/llm (no network, same answers every run). OCR needs Tesseract and the Excel check LibreOffice:
  run it in the API image (make demo). The run prints a fingerprint of the case's results (fields, metrics,
  policy checks, exception counts); two loads of the same inputs give the same fingerprint (FINGERPRINT below
  is the one this commit produces; a different one means an input or the code changed).
- Pre-processed: the run is done when the command ends (six to eight minutes: OCR of the scans, 15 vision pages
  replayed, LibreOffice recalculation). The demo opens the case in review; it does not wait for the pipeline.
- Reviewer inputs (--reviewer-inputs FILE, optional): a YAML with application_amount_inr and reason replaces the
  demo application, as a reviewer would enter the bank's own figure; with gmp_per_share, gmp_source and gmp_as_of
  the Demo Reviewer enters the grey market premium after the run (correction "correct", source and time in the
  reason), and the analyst then regenerates the outputs from a new frozen version. For private evaluation runs only (the file
  stays in data/private); the fingerprint is then not comparable and says so.
- Bank files (--bank-files DIR, optional, private evaluation runs only): DIR's exposure_summary.csv and
  pending_commitments.csv replace the simulated ones, filed as Confidential and not simulated.
- Idempotent: the case has a fixed ID (DEMO_CASE_ID); a second load finds it and only prints its fingerprint.
  To rebuild from scratch, drop the database (docker compose down -v) and load again.
- Users: fixed IDs (the same as the frontend mocks), for X-Demo-User / VITE_DEMO_USER: Demo Analyst (maker),
  Demo Reviewer and Second Reviewer (checkers), IC Member, Demo Viewer. Created if absent, never changed.
- Documents: RHP, DRHP, English price band ad, the Jansatta ad (a scan, read by OCR), the anchor allocation letter
  (text layer) and its scanned copy (OCR), both dated 14 Oct 2026. The two copies carry the same figures, so the
  text copy is used and the scan's investor-name misreads are logged as Info on the record (resolver rule,
  14 Dec 2026); a figure difference between them would still be a Conflict.

Usage:    make demo
          docker compose run --rm -v ./data:/data:ro api sh -c "alembic upgrade head && python scripts/seed_demo.py --data /data"
Tests:    tests/test_seed_demo.py: missing sources, fixed IDs, fingerprint stable for the same records
Design:   docs/design.md §13, docs/demo-script.md
Status:   done (see docs/file-ownership.md)
"""

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

os.environ["LLM_PROVIDER"] = "mock"                  # before app.config is imported: recorded answers only

NS = uuid.UUID("6f1c2b7e-0000-4000-8000-1c1633b84e1a")   # the namespace of make_frontend_mocks.py (same IDs)


def uid(*parts: str) -> uuid.UUID:
    return uuid.uuid5(NS, ":".join(parts))


DEMO_CASE_ID = uid("case", "tonbo")
FINGERPRINT = "0e97fc4bd82b0a34"                     # what this commit's code gives on the Tonbo inputs
USERS = {   # key: (name, role, clearance)
    "analyst": ("Demo Analyst", "Analyst", "Internal"),
    "reviewer": ("Demo Reviewer", "Reviewer", "Confidential"),
    "reviewer2": ("Second Reviewer", "Reviewer", "Confidential"),
    "ic": ("IC Member", "IC member", "Confidential"),
    "viewer": ("Demo Viewer", "Demo viewer", "Public"),
}
IST = timezone(timedelta(hours=5, minutes=30))
AS_OF = datetime(2026, 10, 17, 9, 0, tzinfo=IST)     # the bank's IC Note date (decision 14 Dec 2026)
AMOUNT_TESTED = "3750000000"                        # application; 25x gives ₹15 crore expected
DOCS = [    # (file, doc_type, source owner, version or date, confidentiality, simulated)
    ("raw/tonbo/rhp.pdf", "rhp", "Tonbo Imaging India Ltd (SEBI filing)", "RHP", "Public", False),
    ("raw/tonbo/drhp.pdf", "drhp", "Tonbo Imaging India Ltd (SEBI filing)", "DRHP", "Public", False),
    ("raw/tonbo/price_band_ad_en.pdf", "price_band_ad_en", "Business Standard e-paper", None, "Public", False),
    ("raw/tonbo/price_band_ad_jansatta.pdf", "price_band_ad_hi", "Jansatta e-paper (scan)", None, "Public", False),
    ("raw/tonbo/anchor_letter.pdf", "anchor_filing", "Issuer's filing to the exchanges", "2026-10-14", "Public",
     False),
    ("raw/tonbo/anchor_letter_scanned.pdf", "anchor_filing", "Issuer's filing to the exchanges", "2026-10-14",
     "Public", False),
    ("simulated/exposure_summary.csv", "exposure_summary", "Treasury MIS (simulated)", None, "Confidential", True),
    ("simulated/pending_commitments.csv", "exposure_summary", "Treasury MIS (simulated)", None, "Confidential",
     True),
]
DEFAULT_DATA = Path(__file__).resolve().parents[2] / "data"     # repo/data locally, /data in the container


# The data package's official public inputs (private evaluation runs only: --package DIR, the package's
# 02_Public_Input_Data folder): the same RHP, the Financial Express and Jansatta ads (scans, read by OCR), the
# issuer's anchor intimation letter, NSE's issue information and post-anchor parameters, and the rating rationale.
# Marked Confidential (the package is), never sent to a hosted model. The bank files stay simulated unless
# --bank-files names the bank's own (exposure_summary.csv, pending_commitments.csv).
PACKAGE_DOCS = [
    ("Tonbo imaging India limited RHP.pdf", "rhp", "Tonbo Imaging India Ltd (SEBI filing)", "RHP"),
    ("TIIL_Price Band Ad_FE_12.10.2026.pdf", "price_band_ad_en", "Financial Express (scan)", "2026-10-12"),
    ("TIIL_Price Band Ad_Jansatta_12.10.2026.pdf", "price_band_ad_hi", "Jansatta (scan)", "2026-10-12"),
    ("Anchor Intimation Letter.pdf", "anchor_filing", "Issuer's filing to the exchanges", "2026-10-14"),
    ("Issue Information - NSE India.pdf", "official_filing", "NSE issue information", "2026-10-15"),
    ("POSTANCHOR_PARAMETERS_TONBO.pdf", "official_filing", "NSE post-anchor parameters", "2026-10-14"),
    ("Rating Rationale.pdf", "rating_rationale", "Crisil Ratings", "2026-08-14"),
]


def documents(data: Path, package: Path | None,
              bank_files: Path | None = None) -> list[tuple[Path, str, str, str | None, str, bool]]:
    """(path, doc_type, owner, version or date, confidentiality, simulated) of every document the case files."""
    bank = [(data / f, t, o, v, c, s) for f, t, o, v, c, s in DOCS if f.startswith("simulated/")]
    if bank_files is not None:
        bank = [(bank_files / Path(f).name, t, "Treasury MIS", v, "Confidential", False) for f, t, _, v, _, _ in
                DOCS if f.startswith("simulated/")]
    if package is None:
        return [(data / f, t, o, v, c, s) for f, t, o, v, c, s in DOCS if not f.startswith("simulated/")] + bank
    return [(package / f, t, o, v, "Confidential", False) for f, t, o, v in PACKAGE_DOCS] + bank


def missing_sources(data: Path, package: Path | None = None, bank_files: Path | None = None) -> list[str]:
    return [str(p) for p, *_ in documents(data, package, bank_files) if not p.is_file()]


def ensure_users(session) -> dict[str, str]:
    from app.models.enums import Confidentiality, Role
    from app.models.user import User

    out = {}
    for key, (name, role, clearance) in USERS.items():
        user_id = uid("user", key)
        if session.get(User, user_id) is None:
            session.add(User(id=user_id, name=name, role=Role(role), clearance=Confidentiality(clearance),
                             active=True))
        out[key] = str(user_id)
    session.commit()
    return out


def _latest(session, model, case_id) -> list:
    rows: dict = {}
    for r in session.query(model).filter(model.case_id == case_id):
        if r.record_id not in rows or r.version > rows[r.record_id].version:
            rows[r.record_id] = r
    return list(rows.values())


def _matches(fp: str) -> str:
    return "as expected" if fp == FINGERPRINT else f"EXPECTED {FINGERPRINT}: an input or the code changed"


def canonical(value) -> str:
    """A stored value as text for the fingerprint: JSON values with sorted keys (PostgreSQL's JSONB reorders them,
    SQLite does not), anything else by repr, so both databases give the same fingerprint."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str)
    return repr(value)


def fingerprint(session, case_id) -> tuple[str, dict]:
    """A hash of the case's results, free of IDs and timestamps: two loads of the same inputs give the same."""
    from collections import Counter

    from app.models.calculated_metric import CalculatedMetric
    from app.models.compliance_test import ComplianceTest
    from app.models.exception import ExceptionRecord
    from app.pipeline.s5_validate.resolver import latest_fields
    from app.pipeline.s6_calculate.records import is_retired

    fields = sorted((f.field_name, f.reporting_basis.value, f.period_label or "", canonical(f.value),
                     f.availability.value, f.confidence.value if f.confidence else "", f.validation_status.value)
                    for f in latest_fields(session, case_id))
    metrics = sorted(json.dumps({k: str(v) for k, v in vars(m).items() if k in
                                 ("metric", "reporting_basis", "price_basis", "result", "exception_status",
                                  "period_label")}, sort_keys=True)
                     for m in _latest(session, CalculatedMetric, case_id) if not is_retired(m))
    tests = sorted((t.rule_id, t.status.value, t.reporting_basis.value) for t in _latest(session, ComplianceTest,
                                                                                            case_id))
    exc = Counter((e.type.value, e.severity.value, e.status.value) for e in _latest(session, ExceptionRecord, case_id))
    body = json.dumps({"fields": fields, "metrics": metrics, "tests": tests,
                       "exceptions": sorted([*k, n] for k, n in exc.items())}, default=str)
    summary = {"fields": len(fields), "available": sum(1 for f in fields if f[4] == "Available"),
               "high": sum(1 for f in fields if f[5] == "High"), "metrics": len(metrics),
               "policy_checks": {t[0]: t[1] for t in tests},
               "open_exceptions": dict(Counter(k[1] for k, n in exc.items() for _ in range(n) if k[2] == "Open"))}
    return hashlib.sha256(body.encode()).hexdigest()[:16], summary


def load(data: Path, amount: str = AMOUNT_TESTED, reason: str | None = None, gmp: dict | None = None,
         package: Path | None = None, bank_files: Path | None = None) -> int:
    import app.models  # noqa: F401
    from fastapi.testclient import TestClient

    from app.api import jobs
    from app.core import db as db_mod
    from app.main import app
    from app.models.case import Case

    with db_mod.SessionLocal() as s:
        users = ensure_users(s)
        if s.get(Case, DEMO_CASE_ID) is not None:
            fp, summary = fingerprint(s, DEMO_CASE_ID)
            print(f"seed-demo: the Tonbo demo case is already loaded ({DEMO_CASE_ID}); fingerprint {fp}"
                  f" ({_matches(fp)})")
            print(json.dumps(summary, indent=1))
            return 0

    analyst = {"X-Demo-User": users["analyst"]}
    client = TestClient(app)
    started = time.monotonic()
    with db_mod.SessionLocal() as s:                  # as POST /cases does, with the fixed demo ID
        create_case(s, users["analyst"])
    case_id = str(DEMO_CASE_ID)
    r = client.put(f"/api/v1/cases/{case_id}/amount-tested", headers=analyst,
                   json={"amount": amount, "reason": reason or "Demo: ₹375 crore application, ₹15 crore expected "
                                                               "allotment at 25x (Simulated data)"})
    r.raise_for_status()
    for path, doc_type, owner, version, conf, simulated in documents(data, package, bank_files):
        form = {"doc_type": doc_type, "source_owner": owner, "confidentiality": conf, "simulated": str(simulated)}
        if version:
            form["version_or_date"] = version
        with path.open("rb") as fh:
            r = client.post(f"/api/v1/cases/{case_id}/documents", headers=analyst, data=form,
                            files={"file": (path.name, fh, "text/csv" if path.suffix == ".csv" else "application/pdf")})
        r.raise_for_status()
        print(f"seed-demo: uploaded {path.name} ({doc_type})", flush=True)
    r = client.post(f"/api/v1/cases/{case_id}/run", headers=analyst, json={"from_stage": "Extraction"})
    r.raise_for_status()                              # TestClient runs the background job before returning
    job = jobs.JOBS.get(r.json()["job_id"])
    if job is None or job.status != "done":
        print(f"seed-demo: the run did not finish: {job and job.status}: {job and job.error}")
        return 1
    print(f"seed-demo: run done in {time.monotonic() - started:.0f} s; notes: {job.notes[-6:]}")
    print(f"seed-demo: stage timings: {stage_timings(job.result)}", flush=True)
    if gmp:
        enter_gmp(client, case_id, {"X-Demo-User": users["reviewer"]}, gmp)
        if not regenerate(client, case_id, analyst):
            return 1
    with db_mod.SessionLocal() as s:
        fp, summary = fingerprint(s, DEMO_CASE_ID)
    print(f"seed-demo: Tonbo demo case {case_id} loaded; fingerprint {fp} ({_matches(fp)})")
    print(json.dumps(summary, indent=1))
    print("seed-demo: users (X-Demo-User):", json.dumps(users, indent=1))
    return 0


def enter_gmp(client, case_id: str, reviewer: dict, gmp: dict) -> None:
    """The reviewer enters the grey market premium on its (empty) field record, with source and time in the reason."""
    from app.core import db as db_mod
    from app.pipeline.s5_validate.resolver import latest_fields

    with db_mod.SessionLocal() as s:
        rec = next(f for f in latest_fields(s, DEMO_CASE_ID) if f.field_name == "valuation.gmp_per_share")
        record_id, version = str(rec.record_id), rec.version
    reason = (f"Grey market premium from {gmp['gmp_source']} as at {gmp['gmp_as_of']}; unofficial, "
              "for information only, not relied upon")
    r = client.post(f"/api/v1/cases/{case_id}/fields/{record_id}/corrections", headers=reviewer,
                    json={"action": "correct", "value": str(gmp["gmp_per_share"]), "reason": reason,
                          "base_version": version})
    r.raise_for_status()
    print("seed-demo: reviewer entered the grey market premium", flush=True)


def stage_timings(result: dict) -> str:
    """One line of seconds per stage from a job result (extraction, then generation), for the Evaluation Report."""
    timings = {**(result.get("extraction") or {}).get("timings", {}), **(result.get("generate") or {}).get("timings", {})}
    return ", ".join(f"{stage} {seconds:.1f} s" for stage, seconds in timings.items()) or "none recorded"


def regenerate(client, case_id: str, analyst: dict) -> bool:
    """After a reviewer input: the analyst regenerates the outputs from a new frozen version, as in the app."""
    from app.api import jobs

    r = client.post(f"/api/v1/cases/{case_id}/outputs", headers=analyst, json={})
    r.raise_for_status()                              # TestClient runs the background job before returning
    job = jobs.JOBS.get(r.json()["job_id"])
    if job is None or job.status != "done":
        print(f"seed-demo: the regeneration did not finish: {job and job.status}: {job and job.error}")
        return False
    print(f"seed-demo: outputs regenerated after the reviewer inputs; stage timings: {stage_timings(job.result)}",
          flush=True)
    return True


def create_case(session, analyst_id: str) -> None:
    """The case row and its case.created event, exactly as POST /cases writes them, with the fixed demo ID (the API
    assigns a random one). Everything after this goes through the API."""
    from app.core.audit_chain import append_event
    from app.models.case import Case
    from app.models.enums import IpoType, IssueType

    actor = f"user:{analyst_id}"
    case = Case(id=DEMO_CASE_ID, issuer_name="Tonbo Imaging India Ltd", ipo_type=IpoType("Mainboard"),
                issue_type=IssueType("ofs"), appraisal_as_of=AS_OF, created_by=actor)
    session.add(case)
    session.flush()
    append_event(session, actor=actor, action="case.created", record_type="case", record_id=case.id,
                 case_id=case.id, version=1,
                 after_value={"issuer_name": case.issuer_name, "ipo_type": "Mainboard", "issue_type": "ofs",
                              "appraisal_as_of": AS_OF.isoformat(), "note": "Tonbo demo case (scripts/seed_demo.py)"})
    session.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--reviewer-inputs", type=Path, default=None,
                        help="YAML with application_amount_inr and reason (private evaluation runs only)")
    parser.add_argument("--package", type=Path, default=None,
                        help="the data package's public input folder (private evaluation runs only)")
    parser.add_argument("--bank-files", type=Path, default=None,
                        help="folder with the bank's exposure_summary.csv and pending_commitments.csv (private runs)")
    args = parser.parse_args(argv)
    missing = missing_sources(args.data, args.package, args.bank_files)
    if missing:
        print("seed-demo: source files missing (see data/sources.yaml):\n  " + "\n  ".join(missing))
        return 2
    if args.reviewer_inputs is None:
        return load(args.data, package=args.package, bank_files=args.bank_files)
    inputs = yaml.safe_load(args.reviewer_inputs.read_text(encoding="utf-8"))
    print("seed-demo: reviewer inputs given: the fingerprint is not comparable with the demo's")
    gmp = {k: inputs[k] for k in ("gmp_per_share", "gmp_source", "gmp_as_of")} if "gmp_per_share" in inputs else None
    return load(args.data, str(inputs["application_amount_inr"]), str(inputs["reason"]), gmp, args.package,
                args.bank_files)


if __name__ == "__main__":
    sys.exit(main())
