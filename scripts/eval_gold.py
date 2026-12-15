"""
Scores extraction against data/gold/*.yaml: field-level accuracy, coverage and citation coverage.

- Coverage: gold values the pipeline resolved to a value (Available, not in conflict).
- Accuracy: resolved values equal to gold (numbers as Decimal, dates as ISO dates, lists as sets, ratings entry by
  entry), out of all gold values; "of resolved" shows the same out of the resolved ones.
- Citation coverage: correct values cited to the gold document and page with a box overlapping the gold box.
- `--expected KEY` (with `--case-id`) also scores the case against an expected-output key (the bank's expected
  IPO Working and IC Note; kept in data/private/, never committed) per rubric line of the problem statement §10:
  extraction (fields), numerical (calculations), traceability (correct values with a citation or traced inputs),
  policy (rule status and value), completeness (IC Note sections present and printing no gap: no Not available
  line, no pending bank input, no missing narrative). A value is converted to the key's display unit and rounded
  as the key says (`display: [unit, dp, rounding]`), then compared as text. Entries marked to_confirm or excluded
  are listed, never scored.
- The key holds only the bank's expected values, as the bank states them. Where the system records the same fact
  in another representation, an explicit mapping (EQUIVALENT_REPRESENTATIONS) converts the system's value to the
  key's representation before comparing, and the row shows both. One entry today: R7, where the bank states the
  stop loss per share (₹35) and the rule records the trigger price (₹665 = price × 0.95): stop loss per share =
  trigger × (1 − factor) / factor, the factor being R7's own threshold. Nothing else is converted.
- Limit rows: LIMIT_SOURCES maps each of the key's limits to the records holding it (the limit metric, the bank
  field of its current exposure, the available metric); a row is correct when every part the key states matches,
  in the key's display (default ₹ crore, 2 dp, half up; the bank truncates some rows and the key says so).
- A field the documents do not print, recorded as "not printed" because catalogue/fields.yaml declares how it is
  derived (`derived: {metric, from}`), is scored on that metric's value, traced to its inputs; the row is labelled
  "derived by <metric>". Only a catalogue-declared derivation is used, and only when the field itself is absent.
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
from app.pipeline.s5_validate.availability import DERIVED_NOTE, load_catalogue  # noqa: E402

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


# --- expected-output key (rubric lines) -----------------------------------------------------------------------
SCALE = {"crore": Decimal("1e7"), "lakh": Decimal("1e5"), "pct": Decimal("0.01")}
RUBRIC = (("extraction", "20%", "≥95% of mandatory fields"), ("numerical", "20%", "100% of calculations"),
          ("traceability", "15%", "100%"), ("policy", "15%", "every rule"),
          ("completeness", "10%", "≥90% of note sections"))


def shown(value: Any, display: list | None) -> str | None:
    """Our value in the key's display unit and rounding, as text (Decimal only; no float)."""
    if value is None:
        return None
    unit, dp, rounding = (list(display or ["text"]) + [None, None])[:3]
    if unit == "text" or not isinstance(value, (Decimal, int)):
        return str(value)
    from decimal import ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP

    v = Decimal(value) / SCALE.get(unit, Decimal(1))
    q = Decimal(1).scaleb(-(dp or 0))
    mode = {"truncate": ROUND_DOWN, "down": ROUND_FLOOR}.get(rounding or "", ROUND_HALF_UP)
    return str(v.quantize(q, rounding=mode))


def _words(x: Any) -> set[str]:
    import re

    return set(re.findall(r"[a-z0-9]+", str(x).casefold())) - {"limited", "ltd", "the", "of", "and"}


def matches(got: Any, exp: Any, display: list | None, how: str | None = None) -> bool:
    if got is None:
        return False
    if how == "contains_words":
        return _words(exp) <= _words(got)
    if how == "names":
        have = [_words(g.get("name", g) if isinstance(g, dict) else g) for g in (got if isinstance(got, list) else [got])]
        return all(any(_words(e) <= h for h in have) for e in exp)
    if how == "rating":
        rows = got if isinstance(got, list) else [got]
        return any(_words(exp) <= _words(" ".join(str(r.get(k, "")) for k in ("agency", "grade", "outlook", "text")))
                   for r in rows if isinstance(r, dict) and r.get("term", "long") == "long")
    if how == "peers":
        def same(g: dict, e: dict) -> bool:
            return all(g.get(k) is not None and shown(Decimal(str(g[k])), ["x", 2, "half_up"]) ==
                       shown(Decimal(str(e[k])), ["x", 2, "half_up"]) for k in ("pe", "nav", "face_value")) \
                and any(g.get(k) is not None and Decimal(str(g[k])) == Decimal(str(e["eps"]))
                        for k in ("eps_diluted", "eps_basic", "eps"))
        return all(any(_words(e["name"]) <= _words(g.get("name", "")) and same(g, e) for g in got) for e in exp)
    if isinstance(exp, (list, dict)):
        return _canon(got) == _canon(exp)
    if isinstance(got, (date, datetime)):
        return got.isoformat()[:10] == str(exp)
    if isinstance(got, (Decimal, int)) and not isinstance(got, bool):
        return shown(got, display) == str(exp)
    return _canon(got) == _canon(exp)


@dataclass(frozen=True)
class KeyRow:
    line: str                  # rubric line
    item: str
    expected: Any
    got: Any
    status: str                # scored | to_confirm | excluded
    found: bool
    correct: bool
    traced: bool


def _pick(cands: list[Any], basis: str | None, period: str | None, price: str | None) -> Any:
    def ok(r: Any) -> bool:
        return ((basis is None or r.reporting_basis.value == basis)
                and (period is None and getattr(r, "period_label", None) in (None, "") or r.period_label == period)
                and (price is None or getattr(r, "price_basis", None) is None or r.price_basis.value == price))
    hits = [r for r in cands if ok(r)]
    if not hits and period is None:              # a key without a period matches the latest-period record
        hits = [r for r in cands if (basis is None or r.reporting_basis.value == basis)
                and (price is None or r.price_basis.value == price)]
    order = {"Consolidated": 0, "Not applicable": 1, "Standalone": 2}
    return sorted(hits, key=lambda r: order.get(r.reporting_basis.value, 3))[0] if hits else None


def _stop_loss_per_share(trigger: Decimal, test: Any) -> Decimal | None:
    """R7 records the trigger price (price x factor); the bank states the stop loss per share (price x (1 - f))."""
    try:
        f = Decimal(str((test.threshold or {}).get("value")))
    except ArithmeticError:
        return None
    return trigger * (1 - f) / f if 0 < f < 1 else None


# The key's limit rows -> the records that hold them (documented in the module header): the limit's metric, the
# bank field giving its current exposure, the metric giving the amount available.
LIMIT_SOURCES: dict[str, dict[str, str]] = {
    "regulatory_direct_cme_20pct": {"limit": "bank_limit_direct_cme", "current": "bank.cme_portfolio_tentative",
                                    "available": "bank_available_direct_cme"},
    "internal_single_ipo_10pct_nw": {"limit": "bank_limit_single_ipo", "available": "bank_limit_single_ipo"},
    "internal_total_mainboard_15pct_nw": {"limit": "bank_limit_mainboard_ipo", "current": "bank.cme_mainboard_ipo",
                                          "available": "bank_available_mainboard_ipo"},
    "internal_sme_1_5pct_nw": {"limit": "bank_limit_sme_ipo", "current": "bank.cme_sme_ipo",
                               "available": "bank_available_sme_ipo"},
    "statutory_shareholding_30pct": {"limit": "statutory_cap_issuer_fv"},
    "regulatory_cme_40pct": {"limit": "bank_limit_total_cme", "current": "bank.cme_reported",
                             "available": "bank_available_total_cme"},
    "single_borrower_10pct_cf": {"limit": "bank_limit_single_borrower"},
    "group_borrower_15pct_cf": {"limit": "bank_limit_group_borrower"},
}

# rule -> (the key's representation, conversion of the system's recorded value). Documented in the module header.
EQUIVALENT_REPRESENTATIONS: dict[str, tuple[str, Any]] = {
    "R7": ("stop loss per share", _stop_loss_per_share),
}


def score_expected(fields: list[Any], metrics: list[Any], tests: list[Any], sections: list[str],
                   key: dict) -> list[KeyRow]:
    """fields/metrics/tests: latest records of the case; sections: its IC Note sections in order (records, or names
    alone). A section is complete when present and printing no gap (its tags hold no "Not available")."""
    rows: list[KeyRow] = []
    by_field: dict[str, list[Any]] = {}
    for r in fields:
        by_field.setdefault(r.field_name, []).append(r)
    by_metric: dict[str, list[Any]] = {}
    for m in metrics:
        by_metric.setdefault(m.metric, []).append(m)
    derived = {d.key: d.derived[0] for d in load_catalogue() if d.derived}    # catalogue-declared derivations only
    for e in key.get("fields", []):
        status = e.get("status", "scored")
        r = _pick(by_field.get(e["field"], []), e.get("basis"), e.get("period"), None)
        got = None if r is None or r.availability != Availability.AVAILABLE \
            or r.validation_status == ValidationStatus.CONFLICT else r.value
        item = e["field"] + "".join(f" [{e[k]}]" for k in ("basis", "period") if e.get(k))
        if got is None and r is not None and (r.note or "").startswith(DERIVED_NOTE) and e["field"] in derived:
            m = _pick(by_metric.get(derived[e["field"]], []), e.get("basis"), e.get("period"), None)
            got = None if m is None or m.is_nm else m.result
            ok = status == "scored" and matches(got, e["expected"], e.get("display"), e.get("match"))
            rows.append(KeyRow("extraction", f"{item} (derived by {derived[e['field']]})", e["expected"], got,
                               status, got is not None, ok, ok and bool(m.inputs)))
            continue
        ok = status == "scored" and matches(got, e["expected"], e.get("display"), e.get("match"))
        traced = ok and r.source_document_id is not None and r.page_index is not None
        rows.append(KeyRow("extraction", item, e["expected"], got, status, got is not None, ok, traced))
    for e in key.get("calculations", []):
        status = e.get("status", "scored")
        m = _pick(by_metric.get(e["metric"], []), e.get("basis"), e.get("period"), e.get("price_basis"))
        got = None if m is None or m.is_nm else m.result
        ok = status == "scored" and matches(got, e["expected"], e.get("display"))
        traced = ok and bool(m.inputs)
        item = e["metric"] + "".join(f" [{e[k]}]" for k in ("price_basis", "basis", "period") if e.get(k))
        rows.append(KeyRow("numerical", item, e["expected"], shown(got, e.get("display")), status, got is not None,
                           ok, traced))
    by_rule = {t.rule_id: t for t in tests}
    shown_as: dict[str, str] = {}
    for e in key.get("policy", []):
        if e["rule"] == "DEVIATION":                   # the note's Deviation line: the deviations recorded, if any
            refs = [t.deviation_reference for t in tests if t.deviation_reference]
            got = "; ".join(refs) if refs else "No deviation"
            ok = bool(tests) and got == e.get("expected_value")
            rows.append(KeyRow("policy", "DEVIATION", e.get("expected_value"), got, e.get("status", "scored"),
                               bool(tests), ok, ok))
            continue
        t = by_rule.get(e["rule"])
        got_status = t.status.value if t else None
        av = (t.actual_value or {}) if t else {}
        raw = av.get("Upper band", av.get("value", av.get("applied")))
        try:
            got_value = Decimal(raw) if raw is not None and e.get("display") else raw
        except ArithmeticError:
            got_value = raw
        if t is not None and e["rule"] in EQUIVALENT_REPRESENTATIONS and isinstance(got_value, Decimal):
            name, convert = EQUIVALENT_REPRESENTATIONS[e["rule"]]
            converted = convert(got_value, t)
            if converted is not None:
                shown_as[e["rule"]] = f" ({name} from the recorded {shown(got_value, e.get('display'))})"
                got_value = converted
        ok_status = e.get("expected_status") is None or got_status == e["expected_status"]
        ok_value = "expected_value" not in e or matches(got_value, e["expected_value"], e.get("display"))
        ok = t is not None and ok_status and ok_value
        rows.append(KeyRow("policy", e["rule"], f"{e.get('expected_status')} {e.get('expected_value', '')}".strip(),
                           f"{got_status} {shown(got_value, e.get('display')) if e.get('display') else got_value}"
                           + shown_as.get(e["rule"], ""),
                           e.get("status", "scored"), t is not None, ok, ok and bool(t.inputs_used)))
    for e in key.get("limits", []):
        status = e.get("status", "scored")
        src = {**LIMIT_SOURCES.get(e["limit"], {}), **({"limit": e["metric"]} if e.get("metric") else {})}
        disp = e.get("display") or ["crore", 2, "half_up"]

        def metric_value(name: str | None) -> tuple[Any, Any]:
            m = _pick(by_metric.get(name, []), None, None, None) if name else None
            return (None if m is None or m.is_nm else m.result), m

        got, m = metric_value(src.get("limit"))
        ok = status == "scored" and got is not None and matches(got, e.get("expected_limit"), disp)
        text = shown(got, disp) if got is not None else None
        for part in ("current", "available"):
            if f"expected_{part}" not in e or got is None:
                continue
            if part == "current":
                r = _pick(by_field.get(src.get("current"), []), None, None, None)
                value = r.value if r is not None and r.availability == Availability.AVAILABLE else None
            else:
                value = metric_value(src.get("available"))[0]
            ok = ok and value is not None and matches(value, e[f"expected_{part}"], disp)
            text += f"; {part} {shown(value, disp) if value is not None else 'missing'}"
        rows.append(KeyRow("policy", f"limit {e['limit']}", e.get("expected_limit"), text, status, got is not None,
                           ok, ok and bool(m.inputs)))
    have = {(s if isinstance(s, str) else s.section_name).casefold():
            [] if isinstance(s, str) else list(s.paragraph_tags or []) for s in sections}
    sec = key.get("sections", {})
    for name in list(sec.get("expected_order", [])) + list(sec.get("policy_required", [])):
        present = name.casefold() in have
        gap = present and "Not available" in have[name.casefold()]      # the section prints a gap
        got = None if not present else "present, with gaps (Not available)" if gap else "present"
        rows.append(KeyRow("completeness", name, "present", got, "scored", present, present and not gap,
                           present and not gap))
    return rows


def rubric(rows: list[KeyRow]) -> str:
    lines = ["| Rubric line | Weight | Target | Scored | Correct | To confirm / excluded |", "|---|---|---|---|---|---|"]
    scored = [r for r in rows if r.status == "scored"]
    for line, weight, target in RUBRIC:
        if line == "traceability":
            mine = [r for r in scored if r.line in ("extraction", "numerical") and r.correct]
            lines.append(f"| traceability | {weight} | {target} | {len(mine)} correct | "
                         f"{_pct(sum(r.traced for r in mine), len(mine))} | |")
            continue
        mine = [r for r in scored if r.line == line]
        held = [r for r in rows if r.line == line and r.status != "scored"]
        lines.append(f"| {line} | {weight} | {target} | {len(mine)} | {_pct(sum(r.correct for r in mine), len(mine))} "
                     f"| {len(held)} |")
    return "\n".join(lines)


def key_table(rows: list[KeyRow]) -> str:
    lines = ["| Line | Item | Expected | Got | Status | Correct |", "|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r.line} | {r.item} | {str(r.expected)[:40]} | {'' if r.got is None else str(r.got)[:40]} "
                     f"| {r.status} | {'yes' if r.correct else 'no'} |")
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


def latest_version_sections(sections: list[Any], version_numbers: dict[Any, int]) -> list[Any]:
    """The sections of the latest frozen case version, in note order: each regeneration freezes a new version with
    its own section records, and an older version's sections are not scored."""
    if not sections:
        return []
    last = max({s.case_version_id for s in sections}, key=lambda v: version_numbers.get(v, -1))
    return sorted((s for s in sections if s.case_version_id == last), key=lambda s: s.order)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--gold", type=Path, default=REPO / "data" / "gold" / "tonbo_gold.yaml")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--raw", type=Path, default=REPO / "data" / "raw" / "tonbo")
    src.add_argument("--case-id")
    ap.add_argument("--table", action="store_true", help="print the per-value table")
    ap.add_argument("--expected", type=Path, help="with --case-id: also score an expected-output key per rubric line")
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
            if args.expected:
                from app.api.serializers import latest_versions
                from app.models.ic_note_section import IcNoteSection
                from app.pipeline.s6_calculate.records import latest_metrics
                from app.pipeline.s7_policy.records import latest_tests

                cid = uuid.UUID(args.case_id)
                from app.models.case_version import CaseVersion

                numbers = {v.id: v.version_number for v in s.query(CaseVersion).filter(CaseVersion.case_id == cid)}
                secs = latest_version_sections(latest_versions(s, IcNoteSection, cid), numbers)
                key = yaml.safe_load(args.expected.read_text(encoding="utf-8"))
                krows = score_expected(latest_fields(s, cid), latest_metrics(s, cid), latest_tests(s, cid), secs, key)
                if args.table:
                    print(key_table(krows))
                print(rubric(krows))
    else:
        rows = run_raw(args.raw, gold, args.outputs, args.simulated, args.amount_tested, args.llm, args.record_llm)
    if args.table:
        print(markdown(rows))
    print(summary(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
