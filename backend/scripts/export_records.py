"""
Writes the five required records of a case (Extracted Field, Calculated Metric, Compliance Test, IC Note Section,
Audit Event) as one JSON file, with the problem statement's field names (app/schemas/records.py).

- Built from the case's latest case version unless --version is given; stamped with its manifest hash.
- Reads the database in DATABASE_URL (the API's settings). Writes nothing to it.
- The file can hold Confidential figures: write it under data/private/ (gitignored) for a bank run.

Usage:    cd backend && python scripts/export_records.py --case <case ID> --out records.json [--version N]
Tests:    tests/test_records_schema.py (the export itself)
Status:   done (see docs/file-ownership.md)
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--version", type=int)
    args = ap.parse_args(argv)

    import uuid

    from sqlalchemy import select

    import app.models  # noqa: F401  (every table registered)
    from app.core import db
    from app.models.case_version import CaseVersion
    from app.schemas import records

    case_id = uuid.UUID(args.case)
    with db.SessionLocal() as s:
        cv = None
        if args.version is not None:
            cv = s.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id,
                                                     CaseVersion.version_number == args.version)).first()
            if cv is None:
                print(f"case {case_id} has no version {args.version}", file=sys.stderr)
                return 2
        out = records.export(s, case_id, cv)
    args.out.write_bytes(out.model_dump_json(indent=2).encode("utf-8"))
    print(f"{args.out}: version {out.case_version}, manifest {out.manifest_hash[:16]}; "
          f"{len(out.extracted_fields)} fields, {len(out.calculated_metrics)} metrics, "
          f"{len(out.compliance_tests)} tests, {len(out.ic_note_sections)} sections, {len(out.audit_events)} events")
    return 0


if __name__ == "__main__":
    sys.exit(main())
