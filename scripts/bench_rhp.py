"""
Measures the readers on many companies' RHPs, not only Tonbo's: how much is read, and above all how much is wrong.

- Companies: data/bench/manifest.yaml, every non-lender Mainboard RHP on SEBI's site filed from 29 Nov to 23 Dec 2026
  (18, none chosen by hand). The split is mechanical, by position in filing order: odd = dev (the readers are
  developed on these), even = heldout (sealed until the readers were frozen, run once to measure, and improved on only
  after that). heldout2 is five more, filed in September, sealed until the readers were frozen again. heldout3 and
  reserve3 are nine each of the 36 filed from January to July 2026, drawn by position before any was opened: heldout3
  is the test of the widened readers, reserve3 is kept back in case they change after it. The PDFs are public
  filings and are not in git: `--download` fetches the missing ones from SEBI, one at a time, and checks each file's
  SHA-256.
- Run: the product's own stages 2-5 (orchestrator.run_extraction) on the RHP alone, one throwaway SQLite database
  per company, a few companies at a time. No LLM: LLM_PROVIDER=none, so the numbers are the rule-based readers' own.
  `--cached` replays the PDF library's own output (words, fonts, ruled grids) from data/raw/bench/.cache, which is
  what takes the time; every line of our code still runs. Published numbers come from a run without it.
- Answer keys: data/bench/gold/<company>.yaml, written by reading the RHP's pages, never from the readers' output.
- Score per expected value: correct; flagged (a Conflict: shown to the reviewer, not used); missing (Not available);
  WRONG (a value stored as read that is not the printed one). A wrong value is the one outcome the product must
  never have, so it is reported first and is never averaged away.

Inputs:   data/bench/manifest.yaml, data/bench/gold/*.yaml, data/raw/bench/<company>/rhp.pdf
Outputs:  a table per company and per field; every value read, as JSON, in data/raw/bench/.runs/<tag>/ (not in git)
Tests:    backend/tests/test_bench_rhp.py: scoring of correct, wrong, flagged and missing values
Design:   docs/design.md §13
"""

import argparse
import hashlib
import json
import os
import pickle
import re
import sys
import tempfile
import time as clock
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "data" / "bench"
RAW = REPO / "data" / "raw" / "bench"
RUNS = RAW / ".runs"
CACHE = RAW / ".cache"
sys.path.insert(0, str(REPO / "backend"))


def manifest() -> list[dict]:
    return yaml.safe_load((BENCH / "manifest.yaml").read_text(encoding="utf-8"))["companies"]


def sealed() -> list[dict]:
    """The companies of a test still to come: read only when their set is named, never with "all" or by company."""
    return yaml.safe_load((BENCH / "manifest.yaml").read_text(encoding="utf-8")).get("sealed") or []


def gold(slug: str) -> dict | None:
    path = BENCH / "gold" / f"{slug}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None


def download(entries: list[dict]) -> None:
    for e in entries:
        path = RAW / e["slug"] / "rhp.pdf"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(e["pdf"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=300) as r:            # noqa: S310 (https SEBI links only)
                path.write_bytes(r.read())
            clock.sleep(2)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"{e['slug']:20} {'ok' if sha == e['sha256'] else 'DIFFERENT FILE: ' + sha}")


# --- one company, in its own process -------------------------------------------------------------------------
def _json(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, list):
        return [_json(x) for x in v]
    if isinstance(v, dict):
        return {k: _json(x) for k, x in v.items()}
    return v


class PdfCache:
    """PyMuPDF's answers for one PDF, kept on disk: get_text and the ruled grids per page and arguments. They depend only
    on the file and the library version, both in the file name, so a replayed answer is the one the library gave.
    Installing the cache of another PDF replaces this one: a page number means nothing in another file."""

    _library: tuple | None = None                           # PyMuPDF's own functions, before any cache was installed

    def __init__(self, slug: str) -> None:
        import pymupdf

        sha = hashlib.sha256((RAW / slug / "rhp.pdf").read_bytes()).hexdigest()[:12]
        self.path = CACHE / f"{slug}-{sha}-pymupdf{pymupdf.VersionBind}.pkl"
        self.data = pickle.loads(self.path.read_bytes()) if self.path.exists() else {}        # noqa: S301 (our own)
        self.added = 0

    def install(self) -> None:
        import pymupdf
        from app.pipeline.s2_parse.ruled_grids import RuledGrids

        if PdfCache._library is None:
            PdfCache._library = (pymupdf.Page.get_text, RuledGrids.on_page)
        text, grids = PdfCache._library

        def get_text(page, option="text", **kw):
            clip = kw.get("clip")
            if set(kw) - {"clip"}:
                return text(page, option, **kw)
            return self._get(("text", page.number, option, tuple(round(v, 2) for v in clip) if clip else None),
                             lambda: self._plain(option, text(page, option, **kw)))

        def on_page(finder, index):
            return self._get(("tables", index, "[('strategy', 'lines')]"), lambda: SimpleNamespace(
                tables=[SimpleNamespace(bbox=g.bbox, row_count=g.row_count, col_count=g.col_count, cells=g.cells,
                                        rows=[SimpleNamespace(bbox=r.bbox) for r in g.rows])
                        for g in grids(finder, index)])).tables

        pymupdf.Page.get_text, RuledGrids.on_page = get_text, on_page

    @staticmethod
    def _plain(option: str, value: Any) -> Any:
        """Without the pictures' bytes, which no reader looks at."""
        if option == "dict":
            value["blocks"] = [b for b in value["blocks"] if "lines" in b]
        return value

    def _get(self, key: tuple, make: Any) -> Any:
        if key not in self.data:
            self.data[key] = make()
            self.added += 1
        return self.data[key]

    def save(self) -> None:
        if self.added:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            part = self.path.with_suffix(".part")
            part.write_bytes(pickle.dumps(self.data, protocol=pickle.HIGHEST_PROTOCOL))
            part.replace(self.path)


def run_company(slug: str, filed: str, cached: bool = False) -> dict:
    os.environ["LLM_PROVIDER"] = "none"
    import app.models  # noqa: F401
    from app.core.db import make_engine
    from app.core.storage import LocalStorage
    from app.models.base import Base
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline.orchestrator import run_extraction
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s5_validate.resolver import latest_fields
    from sqlalchemy.orm import Session

    started = clock.perf_counter()
    if cache := PdfCache(slug) if cached else None:
        cache.install()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        engine = make_engine(f"sqlite+pysqlite:///{Path(tmp, 'bench.db').as_posix()}")
        Base.metadata.create_all(engine)
        store = LocalStorage(Path(tmp) / "storage")
        as_of = datetime.combine(date.fromisoformat(filed), time(18, 0), timezone(timedelta(hours=5, minutes=30)))
        with Session(engine) as s:
            case = Case(issuer_name=slug, ipo_type=IpoType.MAINBOARD, created_by="system:bench", appraisal_as_of=as_of)
            s.add(case)
            s.flush()
            ingest(s, store, (RAW / slug / "rhp.pdf").read_bytes(),
                   DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.PUBLIC), uploaded_by="system:bench",
                   case_id=case.id)
            out = run_extraction(s, store, case.id, llm_provider="none")
            s.commit()
            records = [{"field": r.field_name, "basis": r.reporting_basis.value, "period": r.period_label,
                        "value": _json(r.value), "availability": r.availability.value,
                        "status": r.validation_status.value if r.validation_status else None,
                        "page": r.page_index} for r in latest_fields(s, case.id)]
        engine.dispose()
    if cache:
        cache.save()
    return {"slug": slug, "seconds": round(clock.perf_counter() - started, 1), "records": records,
            "issues": out.issues, "timings": {k: round(v, 1) for k, v in out.timings.items()}}


def run_all(work: dict[str, tuple], jobs: int, run: Callable[..., dict] = run_company) -> Iterator[tuple[str, dict]]:
    """Each company's result as it is ready. A reader that raises is that company's result. One whose process dies takes
    the whole pool with it, so the companies left without an answer are then read one at a time, each in a pool of its
    own: only the one that dies there is a crash."""
    left = dict(work)
    for alone in (False, True):
        for batch in ([{slug: args} for slug, args in left.items()] if alone else [dict(left)] if left else []):
            with ProcessPoolExecutor(max_workers=max(1, min(jobs, len(batch))), max_tasks_per_child=1) as pool:
                futures = {pool.submit(run, *args): slug for slug, args in batch.items()}
                for job in as_completed(futures):
                    slug = futures[job]
                    try:
                        res = job.result()
                    except Exception as err:
                        if isinstance(err, BrokenProcessPool) and not alone:
                            continue
                        res = {"slug": slug, "seconds": 0, "records": [], "issues": [f"CRASH {type(err).__name__}: {err}"],
                               "timings": {}}
                    del left[slug]
                    yield slug, res


# --- scoring -------------------------------------------------------------------------------------------------
def _norm_text(s: Any) -> str:
    text = str(s).casefold().replace("’", "'").replace("&", " and ")
    text = text.replace("private", "pvt").replace("limited", "ltd").replace("pvt.", "pvt").replace("ltd.", "ltd")
    text = re.sub(r"\b(\d{3})\s(\d{3})\b", r"\1\2", text)              # a PIN printed in two groups: "441 104"
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text).split())


def same(got: Any, expected: Any) -> bool:
    """Numbers as Decimal; dates as ISO; names and lists after case, punctuation and Private/Pvt spelling. A table's rows
    (directors, peers) are matched by name, and compared on the columns the key gives."""
    if isinstance(expected, list) and expected and isinstance(expected[0], dict):
        rows = {_norm_text(r.get("name")): r for r in got} if isinstance(got, list) else {}
        return len(rows) == len(expected) and all(
            (r := rows.get(_norm_text(e["name"]))) is not None and all(same(r.get(k), v) for k, v in e.items()) for e in expected)
    if isinstance(expected, list):
        return isinstance(got, list) and sorted(map(_norm_text, got)) == sorted(map(_norm_text, expected))
    if isinstance(expected, bool) or got is None:
        return got == expected
    try:
        return Decimal(str(got)) == Decimal(str(expected))
    except ArithmeticError:
        return _norm_text(got) == _norm_text(expected)


UNITS = {"million": Decimal(10) ** 6, "lakh": Decimal(10) ** 5, "crore": Decimal(10) ** 7, "rupee": Decimal(1)}
PER_SHARE = {"financial.basic_eps", "financial.diluted_eps"}


def _printed(raw: Any) -> Decimal:
    """A key's value as printed: brackets are negative, a dash or Nil is zero, a percentage is a ratio."""
    s = str(raw).replace(",", "").strip()
    if s.endswith("%"):
        return _printed(s[:-1]) / 100
    if s.lower() in ("-", "nil"):
        return Decimal(0)
    return -_printed(s.strip("()")) if s.startswith("(") else Decimal(s)       # "(48.65)", and "(128.20%)"


def key_errors(key: dict) -> list[str]:
    """Slips in an answer key itself: rows of the wrong length, and columns whose lines do not add up. A sum the RHP itself
    prints that way is named in the key with its reason (`untied: {message: reason}`); one that ties after all is a slip."""
    out = []
    for block in key.get("statements") or []:
        rows = {f.split(".", 1)[1]: v for f, v in block["values"].items()}
        n = len(block["periods"])
        out += [f"{f}: {len(v)} values for {n} periods" for f, v in rows.items() if len(v) != n]
        out += [] if len(block["basis"]) == n else [f"basis: {len(block['basis'])} for {n} periods"]
        for c, period in enumerate(block["periods"]):
            v = {f: _printed(x[c]) for f, x in rows.items() if len(x) == n and x[c] is not None}
            tax = v.get("total_tax_expense")
            if tax is not None and "pbt" in v and "pat" in v and abs(v["pbt"] + tax - v["pat"]) < abs(tax) / 2:
                tax = -tax                                          # printed as a deduction: "(1,042.36)"
            for total, parts in (("total_income", [v.get("revenue_from_operations"), v.get("other_income")]),
                                 ("total_assets", [v.get("total_equity"), v.get("total_liabilities")]),
                                 ("total_liabilities", [v.get("total_non_current_liabilities"),
                                                        v.get("total_current_liabilities")]),
                                 ("cash_closing", [v.get("cash_opening"), v.get("net_cash_flow"),
                                                   v.get("cash_fx_difference", Decimal(0)),
                                                   v.get("cash_acquired", Decimal(0))]),
                                 ("pbt", [v.get("pat"), tax, -v.get("profit_discontinued_operations", Decimal(0))])):
                if total == "pbt" and {"pbt", "share_of_associates"} <= v.keys() and None not in parts:
                    after = sum(parts)                                # printed before or after the associates' share
                    parts = [min(after, after - v["share_of_associates"], key=lambda x: abs(v["pbt"] - x))]
                if total in v and None not in parts and abs(v[total] - sum(parts)) > Decimal("0.05"):
                    out.append(f"{period['flow']}: {total} {v[total]} is not {sum(parts)}")
    untied = key.get("untied") or {}
    return [e for e in out if e not in untied] + [f"named as untied, but it ties: {e}" for e in untied if e not in out]


def expected_values(key: dict) -> list[tuple[str, str, str | None, Any]]:
    """(field, basis, period, value) for every value in an answer key. A null is a value the RHP does not print."""
    out = [(f, "Not applicable", None, v) for f, v in (key.get("fields") or {}).items()]
    for block in key.get("statements") or []:
        unit = UNITS[block["unit"]]
        for f, values in block["values"].items():
            for period, basis, raw in zip(block["periods"], block["basis"], values, strict=True):
                if raw is None:
                    continue
                stock = f in STOCKS
                label = period["as_at"] if stock else period["flow"]
                plain = f in PER_SHARE or "%" in str(raw)
                out.append((f, basis.capitalize(), label, _printed(raw) * (1 if plain else unit)))
    return out


STOCKS = {f"financial.{f}" for f in (
    "total_assets", "total_equity", "total_liabilities", "other_equity", "equity_share_capital", "non_controlling_interests",
    "inventories", "trade_receivables", "cash_and_equivalents", "current_borrowings", "non_current_borrowings",
    "total_borrowings", "trade_payables", "trade_payables_msme", "trade_payables_others", "total_current_liabilities",
    "total_non_current_liabilities", "net_worth")}                     # as at a date; every other figure is over a period
OUTCOMES = ("correct", "wrong", "flagged", "missing")


def score(records: list[dict], key: dict) -> list[dict]:
    by_key = {(r["field"], r["basis"], r["period"]): r for r in records}
    rows = []
    for f, basis, period, expected in expected_values(key):
        r = by_key.get((f, basis, period))
        if r is None or r["availability"] != "Available":
            outcome = "flagged" if r is not None and r["status"] == "Conflict" else "missing"
        elif r["status"] == "Conflict" or r["value"] is None:
            outcome = "flagged"
        else:
            outcome = "correct" if same(r["value"], expected) else "wrong"
        rows.append({"field": f, "basis": basis, "period": period, "expected": _json(expected),
                     "got": r["value"] if r else None, "page": r["page"] if r else None, "outcome": outcome})
    # a value stored on a basis or period the key does not print is wrong too: it would be shown as read
    want = {(f, b, p) for f, b, p, _ in expected_values(key)}
    fields = {f for f, _, _, _ in expected_values(key) if f.startswith("financial.")}
    covered = {p for f, _, p, _ in expected_values(key) if f.startswith("financial.")}
    for (f, b, p), r in by_key.items():
        if f in fields and p in covered and (f, b, p) not in want and r["availability"] == "Available" \
                and r["value"] is not None and not _allowed_extra(key, f, b, p, r["value"]):
            rows.append({"field": f, "basis": b, "period": p, "expected": None, "got": r["value"], "page": r["page"],
                         "outcome": "wrong"})
    return rows


def _allowed_extra(key: dict, f: str, basis: str, period: str, value: Any) -> bool:
    """A second set of statements the key names but does not transcribe (`also_prints: [standalone]`)."""
    return basis.lower() in (key.get("also_prints") or [])


def report(results: dict[str, dict], entries: list[dict], *, detail: bool = False) -> str:
    lines, total = [], Counter()
    by_field: dict[str, Counter] = defaultdict(Counter)
    lines += ["| Company | Split | Expected | Correct | Wrong | Flagged | Missing | Correct % | Seconds |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for e in entries:
        key, res = gold(e["slug"]), results.get(e["slug"])
        if key is None or res is None:
            continue
        rows = score(res["records"], key)
        c = Counter(r["outcome"] for r in rows)
        n = sum(1 for r in rows if r["expected"] is not None)
        total.update(c)
        total["expected"] += n
        for r in rows:
            by_field[r["field"]][r["outcome"]] += 1
        lines.append(f"| {e['company']} | {e['split']} | {n} | {c['correct']} | {c['wrong']} | {c['flagged']} | "
                     f"{c['missing']} | {100 * c['correct'] / max(n, 1):.0f}% | {res['seconds']} |")
        if detail:
            for r in rows:
                if r["outcome"] != "correct":
                    lines.append(f"    {r['outcome']:8} {r['field']} {r['basis'][:4]} {r['period'] or ''}: expected "
                                 f"{str(r['expected'])[:90]!r}, got {str(r['got'])[:90]!r} (page {r['page']})")
    n = total["expected"]
    lines.append(f"| **All** | | {n} | {total['correct']} | {total['wrong']} | {total['flagged']} | "
                 f"{total['missing']} | {100 * total['correct'] / max(n, 1):.0f}% | |")
    lines += ["", "| Field | Correct | Wrong | Flagged | Missing |", "| --- | --- | --- | --- | --- |"]
    for f, c in sorted(by_field.items()):
        lines.append(f"| {f} | " + " | ".join(str(c[o]) for o in OUTCOMES) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--split", choices=("dev", "heldout", "heldout2", "heldout3", "reserve3", "heldout4", "heldout5", "heldout6",
                                                 "heldout7", "all"), default="dev")
    ap.add_argument("--only", help="comma-separated company slugs")
    ap.add_argument("--tag", default="latest", help="name of the saved run")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--cached", action="store_true", help="replay the PDF library's output from an earlier run")
    ap.add_argument("--score", action="store_true", help="score a saved run, without running")
    ap.add_argument("--detail", action="store_true", help="list every value that is not correct")
    ap.add_argument("--download", action="store_true", help="fetch missing RHPs from SEBI and check every file")
    a = ap.parse_args(argv)
    entries = [e for e in manifest() if a.split in ("all", e["split"])] + [e for e in sealed() if a.split == e["split"]]
    if a.only:
        entries = [e for e in manifest() if e["slug"] in a.only.split(",")]
    if a.download:
        download(entries)
        return 0
    out = RUNS / a.tag
    out.mkdir(parents=True, exist_ok=True)
    if not a.score:
        started = clock.perf_counter()
        for slug, res in run_all({e["slug"]: (e["slug"], str(e["filed"]), a.cached) for e in entries}, a.jobs):
            (out / f"{slug}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            read = sum(r["availability"] == "Available" for r in res["records"])
            print(f"{slug:20} {res['seconds']:6}s  {read} values read  "
                  + (res["issues"][0][:120] if res["issues"] and res["issues"][0].startswith("CRASH") else ""), flush=True)
        print(f"run {a.tag}: {clock.perf_counter() - started:.0f} s")
    results = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*.json")}
    print(report(results, entries, detail=a.detail))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
