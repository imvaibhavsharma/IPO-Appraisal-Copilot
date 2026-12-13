"""
Scores extraction against data/gold/*.yaml: field-level accuracy, coverage and citation coverage.

- Coverage: gold values the pipeline resolved to a value (Available, not in conflict).
- Accuracy: resolved values equal to gold (numbers as Decimal, dates as ISO dates, lists as sets, ratings entry by
  entry), out of all gold values; "of resolved" shows the same out of the resolved ones.
- Citation coverage: correct values cited to the gold document and page with a box overlapping the gold box.
- `--raw DIR` runs stages 2–5 (orchestrator.run_extraction) on the case's documents in DIR in a throwaway SQLite
  database and storage; `--case-id ID` scores a case already in DATABASE_URL. With `--raw`, `--outputs DIR` also
  runs stages 6–8 (orchestrator.run_generate) and writes the IPO Working and the IC Note (.docx, .pdf) into DIR.

Inputs:   case ID or a raw documents folder, gold YAML
Outputs:  scoreboard table (markdown) and one summary line
Tests:    tests/test_eval_gold.py: prints % per rubric line
Design:   docs/design.md §13
Status:   done (see docs/file-ownership.md)
"""

import argparse
import json
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.models.enums import Availability, ReportingBasis, ValidationStatus  # noqa: E402

FILES = {"rhp.pdf": "rhp", "drhp.pdf": "drhp", "price_band_ad_en.pdf": "price_band_ad_en",
         "anchor_letter.pdf": "anchor_filing",
         "price_band_ad_jansatta.pdf": "price_band_ad_hi"}       # a scan: read only where Tesseract is installed
PERIOD_LABELS = {"3M Jun-2026": "3M ended 30-Jun-2026"}


@dataclass(frozen=True)
class Gold:
    field: str
    basis: ReportingBasis
    period: str | None
    expected: Any
    doc: str
    page_index: int
    bbox: list | None


@dataclass(frozen=True)
class Row:
    gold: Gold
    got: Any
    resolved: bool
    correct: bool
    cited: bool


def gold_values(gold: dict) -> list[Gold]:
    out = [Gold(k, ReportingBasis.NOT_APPLICABLE, None, g["expected"], g["source"]["doc"],
                g["source"]["pdf_page_index"], g["source"].get("bbox")) for k, g in gold.get("fields", {}).items()]
    fin = gold.get("financials", {})
    for key, g in fin.items():
        if not key.startswith("financial."):
            continue
        for period, v in g["values"].items():
            out.append(Gold(key, ReportingBasis(fin["basis_by_period"][period].capitalize()),
                            PERIOD_LABELS.get(period, period), v["expected"], fin["source"]["doc"],
                            fin["source"]["pdf_page_index"], v.get("bbox")))
    for key, g in gold.get("issuer_reported", {}).items():
        for period, v in g["values"].items():
            out.append(Gold(key, ReportingBasis.NOT_APPLICABLE, PERIOD_LABELS.get(period, period), v["expected"],
                            g["source"]["doc"], g["source"]["pdf_page_index"], v.get("bbox")))
    return out


def _canon(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, list):
        return sorted(json.dumps(_canon(x), sort_keys=True, default=str) for x in v)
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, Decimal):
        return v.normalize()
    return str(v).strip().casefold() if v is not None else None


def equal(got: Any, expected: Any) -> bool:
    if isinstance(got, Decimal):
        try:
            return got == Decimal(str(expected))
        except ArithmeticError:
            return False
    return _canon(got) == _canon(expected)


def _overlap(a: list | None, b: list | None) -> bool:
    if not a or not b:
        return False
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def score(records: list[Any], doc_types: dict[Any, str], gold: dict) -> list[Row]:
    """records: latest Extracted Field Records; doc_types: document ID -> document type."""
    by_key = {(r.field_name, r.reporting_basis, r.period_label): r for r in records}
    rows = []
    for g in gold_values(gold):
        r = by_key.get((g.field, g.basis, g.period))
        resolved = (r is not None and r.availability == Availability.AVAILABLE
                    and r.validation_status != ValidationStatus.CONFLICT and r.value is not None)
        correct = resolved and equal(r.value, g.expected)
        cited = correct and doc_types.get(r.source_document_id) == g.doc and r.page_index == g.page_index \
            and _overlap(r.bbox, g.bbox)
        rows.append(Row(g, r.value if r is not None else None, resolved, correct, cited))
    return rows


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "0/0"


def summary(rows: list[Row]) -> str:
    total, resolved = len(rows), sum(r.resolved for r in rows)
    correct, cited = sum(r.correct for r in rows), sum(r.cited for r in rows)
    return (f"eval_gold: coverage {_pct(resolved, total)}, accuracy {_pct(correct, total)} "
            f"(of resolved {_pct(correct, resolved)}), citation {_pct(cited, correct)}")


def markdown(rows: list[Row]) -> str:
    lines = ["| Field | Basis | Period | Expected | Got | Resolved | Correct | Cited |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        got = "" if r.got is None else str(r.got)[:40]
        lines.append(f"| {r.gold.field} | {r.gold.basis.value} | {r.gold.period or ''} | {str(r.gold.expected)[:40]} "
                     f"| {got} | {'yes' if r.resolved else 'no'} | {'yes' if r.correct else 'no'} "
                     f"| {'yes' if r.cited else 'no'} |")
    return "\n".join(lines)


def run_raw(raw: Path, gold: dict, outputs: Path | None = None, simulated: Path | None = None,
            amount_tested: Decimal | None = None, llm: str | None = None, record_llm: bool = False) -> list[Row]:
    """Stages 2–5 on the documents in `raw`, in a throwaway database, then score; with `outputs`, stages 6–8 too.
    With `simulated`, the bank's simulated exposure summary and commitment ledger are added (Confidential, marked
    simulated, so every output says "Simulated data")."""
    import app.models  # noqa: F401
    from sqlalchemy.orm import Session

    from app.core.db import make_engine
    from app.core.storage import LocalStorage
    from app.models.base import Base
    from app.models.case import Case
    from app.models.document import Document
    from app.models.enums import Confidentiality, DocumentScope, DocumentType, IpoType
    from app.pipeline.orchestrator import run_extraction
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import latest_fields

    with tempfile.TemporaryDirectory() as tmp:
        engine = make_engine(f"sqlite+pysqlite:///{Path(tmp, 'eval.db').as_posix()}")
        Base.metadata.create_all(engine)
        store = LocalStorage(Path(tmp) / "storage")
        as_of = datetime.combine(date.fromisoformat(str(gold["appraisal_as_of"])), time(9, 0),
                                 timezone(timedelta(hours=5, minutes=30)))
        with Session(engine) as s:
            case = Case(issuer_name=gold["case"], ipo_type=IpoType.MAINBOARD, created_by="system:eval_gold",
                        appraisal_as_of=as_of)
            s.add(case)
            s.flush()
            for name, doc_type in FILES.items():
                if (raw / name).exists():
                    ingest(s, store, (raw / name).read_bytes(),
                           DocumentMeta(name, DocumentType(doc_type), Confidentiality.PUBLIC),
                           uploaded_by="system:eval_gold", case_id=case.id)
            for name in ("exposure_summary.csv", "pending_commitments.csv") if simulated else ():
                ingest(s, store, (simulated / name).read_bytes(),
                       DocumentMeta(name, DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL,
                                    scope=DocumentScope.BANK, simulated=True),
                       uploaded_by="system:eval_gold", case_id=case.id)
            run_extraction(s, store, case.id)
            s.commit()
            if outputs is not None:
                from app.pipeline.orchestrator import run_generate

                g = run_generate(s, store, case.id, amount_tested=amount_tested, llm_provider=llm,
                                 record_llm=record_llm)
                s.commit()
                outputs.mkdir(parents=True, exist_ok=True)
                for key in g.outputs.values():
                    (outputs / key.rsplit("/", 1)[-1].split("-", 1)[-1]).write_bytes(store.get(key))
                print(f"generate: version {g.version_number}, {'DRAFT' if g.draft else 'for review'} "
                      f"({len(g.draft_reasons)} open), {g.conclusion}; files {sorted(g.outputs)} in {outputs}"
                      + (f"; {'; '.join(g.notes)}" if g.notes else ""))
            docs = {d.id: d.doc_type.value for d in s.query(Document)}
            rows = score(latest_fields(s, case.id), docs, gold)
        engine.dispose()
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--gold", type=Path, default=REPO / "data" / "gold" / "tonbo_gold.yaml")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--raw", type=Path, default=REPO / "data" / "raw" / "tonbo")
    src.add_argument("--case-id")
    ap.add_argument("--table", action="store_true", help="print the per-value table")
    ap.add_argument("--outputs", type=Path, help="with --raw: also generate the IPO Working and IC Note here")
    ap.add_argument("--simulated", type=Path, help="with --raw: add the simulated exposure summary and ledger here")
    ap.add_argument("--amount-tested", type=Decimal, help="with --outputs: the analyst's amount tested, INR")
    ap.add_argument("--llm", help="with --outputs: LLM provider for the narrative (default: settings; mock)")
    ap.add_argument("--record-llm", action="store_true",
                    help="with --llm groq: record real answers as fixtures in backend/tests/fixtures/llm/")
    args = ap.parse_args(argv)
    gold = yaml.safe_load(args.gold.read_text(encoding="utf-8"))
    if args.case_id:
        import uuid

        from app.core.db import SessionLocal
        from app.models.document import Document
        from app.pipeline.s5_validate.resolver import latest_fields

        with SessionLocal() as s:
            docs = {d.id: d.doc_type.value for d in s.query(Document)}
            rows = score(latest_fields(s, uuid.UUID(args.case_id)), docs, gold)
    else:
        rows = run_raw(args.raw, gold, args.outputs, args.simulated, args.amount_tested, args.llm, args.record_llm)
    if args.table:
        print(markdown(rows))
    print(summary(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
