"""
Checks the IPO Working's live formulas on the Tonbo case: builds the case end to end (ingest, extract, generate)
in a throwaway SQLite database, then reports the headless LibreOffice recalculation that run_generate performs:
formula cells reconciled against Python and every mismatch (excel_recalc.py, design §4.9).

- Documents: the Tonbo PDFs in data/raw/tonbo (never in git; see data/sources.yaml) and the simulated bank files in
  data/simulated (labelled Simulated data). Appraisal as-of 14 Oct 2026 09:00 IST, amount tested ₹15 crore.
- LLM: the mock provider only (no network; a missing narrative fixture leaves the narrative to the reviewer and
  does not affect the workbook).
- The reconciliation is observed, not repeated: the script wraps excel_recalc.check for the one run_generate call.
- Exit code 0 when every formula cell matches; 1 on any mismatch or when LibreOffice is not installed (never
  reported as reconciled); 2 when the source files are missing.

Usage:    make recalc-check                      (in the API image: docker compose run, data/ mounted read-only)
          cd backend && python scripts/recalc_check.py [--data ../data]
Tests:    tests/test_recalc_check.py (missing sources); the full run needs the PDFs and LibreOffice
Status:   done (see docs/file-ownership.md)
"""

import argparse
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

DOCS = {"rhp.pdf": "rhp", "drhp.pdf": "drhp", "price_band_ad_en.pdf": "price_band_ad_en",
        "anchor_letter.pdf": "anchor_filing"}
BANK = ("exposure_summary.csv", "pending_commitments.csv")
AS_OF = datetime(2026, 10, 14, 9, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
AMOUNT_TESTED = Decimal("150000000")
DEFAULT_DATA = Path(__file__).resolve().parents[2] / "data"     # repo/data locally, /data in the container


def missing_sources(data: Path) -> list[str]:
    return [str(p) for p in [*(data / "raw" / "tonbo" / n for n in DOCS), *(data / "simulated" / n for n in BANK)]
            if not p.is_file()]


def run(data: Path) -> int:
    import app.models  # noqa: F401
    from sqlalchemy.orm import Session

    from app.core.db import make_engine
    from app.core.storage import LocalStorage
    from app.models.base import Base
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentScope, DocumentType, IpoType
    from app.pipeline.orchestrator import run_extraction, run_generate
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s8_generate import excel_recalc

    if excel_recalc.soffice_path() is None:
        print("recalc-check: LibreOffice is not installed here: nothing recalculated (run it in the API image)")
        return 1
    seen: list = []
    check = excel_recalc.check

    def observe(xlsx, expected, **kw):
        seen.append(result := check(xlsx, expected, **kw))
        return result

    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        engine = make_engine(f"sqlite+pysqlite:///{(Path(tmp) / 'recalc.db').as_posix()}")
        Base.metadata.create_all(engine)
        store = LocalStorage(Path(tmp) / "storage")
        with Session(engine) as s:
            case = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD,
                        created_by="system:recalc_check", appraisal_as_of=AS_OF)
            s.add(case)
            s.flush()
            for name, kind in DOCS.items():
                ingest(s, store, (data / "raw" / "tonbo" / name).read_bytes(),
                       DocumentMeta(name, DocumentType(kind), Confidentiality.PUBLIC),
                       uploaded_by="system:recalc_check", case_id=case.id)
            for name in BANK:
                ingest(s, store, (data / "simulated" / name).read_bytes(),
                       DocumentMeta(name, DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL,
                                    scope=DocumentScope.BANK, simulated=True),
                       uploaded_by="system:recalc_check", case_id=case.id)
            run_extraction(s, store, case.id)
            excel_recalc.check = observe
            try:
                summary = run_generate(s, store, case.id, amount_tested=AMOUNT_TESTED, llm_provider="mock")
            finally:
                excel_recalc.check = check
            s.commit()
        engine.dispose()
    took = time.monotonic() - started
    if not seen or seen[0] is None:
        print("recalc-check: the workbook was not recalculated")
        return 1
    recon = seen[0]
    print(f"recalc-check: Tonbo case version {summary.version_number} ({'DRAFT' if summary.draft else 'final'}), "
          f"{took:.0f} s end to end")
    print(f"recalc-check: {recon.checked} formula cells recalculated by LibreOffice, "
          f"{recon.checked - len(recon.mismatches)} match Python, {len(recon.mismatches)} mismatch")
    for m in recon.mismatches:
        print(f"  MISMATCH {m}")
    return 0 if recon.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="the repo's data/ folder")
    args = parser.parse_args(argv)
    if gaps := missing_sources(args.data):
        print("recalc-check: source files missing (get the PDFs from the team's Drive; see data/sources.yaml):")
        for g in gaps:
            print(f"  {g}")
        return 2
    return run(args.data)


if __name__ == "__main__":
    sys.exit(main())
