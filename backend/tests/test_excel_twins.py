"""Every Excel formula of the catalogue against its Python function, on ordinary, negative, zero and blank inputs. One
case that differs in a real workbook is an Excel mismatch and blocks the export of the whole case, so a formula is
checked here on figures no reference case has: a loss, a negative net worth, an offer with one part, no reservation.
Needs LibreOffice (skipped without it)."""

import io
import random
from decimal import Decimal
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from app.models.enums import MetricExceptionStatus as MS
from app.pipeline.s5_validate.normalise import parse_period
from app.pipeline.s6_calculate.engine import Value, evaluate
from app.pipeline.s6_calculate.registry import load_registry
from app.pipeline.s8_generate.excel_recalc import reconcile, recalculate, soffice_path
from app.pipeline.s8_generate.excel_working import live_formula

D = Decimal
CASES = 40
FY25, FY26 = parse_period("Fiscal 2025"), parse_period("Fiscal 2026")
TEXT = {"issuer.subsidiaries_wholly_owned": ("yes", "no")}
SHARE = ("pct", "share_of", "printed_growth", "roe_printed", "roce_printed", "growth")      # a share of one
WHOLE = ("shares", "lot_size", "times", "face_value")


def drawn(rng: random.Random, key: str) -> object:
    """A value this input could hold. Statement figures may be negative or nil; a price or a face value may not."""
    name = key.split("|")[0].partition("@")[0]
    if name in TEXT:
        return rng.choice(TEXT[name])
    if any(w in name for w in SHARE):
        return rng.choice([D("0.1"), D("0.15"), D("0.35"), D("0.5"), D("0.75"), D("0.0425")])
    if "reservation" in name and "amount" not in name:                                       # a small part of the offer
        return D(rng.choice([75, 14_000, 100_000]))
    if name in ("shareholding.pre_issue_shares", "metric.post_issue_shares"):
        return D(rng.choice([255_616_500, 1_323_672_600]))
    if any(w in name for w in WHOLE):
        small = name.endswith(("lot_size", "times", "face_value"))
        return D(rng.choice([1, 10, 75, 140] if small else [4_000_001, 9_641_026, 84_000_070]))
    if name.startswith("financial.") or name.startswith("metric.e"):                         # ebit, eps, ebitda
        return rng.choice([D(0), D("-1140740000.00"), D("-37.55"), D("12.25"), D("480.5"), D("1307360000.00")])
    return rng.choice([D("1.5"), D("100"), D("525"), D("12500000"), D("2000000000")])


def cases(spec, rng):
    """Input sets: all present, then with optional inputs blank or Not applicable by rule."""
    for n in range(CASES):
        args = {}
        for arg, key in spec.inputs.items():
            v = Value(key.split("|")[0], drawn(rng, key))
            if spec.has_default(arg) and n % 4 and rng.random() < 0.5:
                v = Value(v.key, None, not_applicable=n % 4 == 3)
            args[arg] = v
        yield args


@pytest.mark.skipif(soffice_path() is None, reason="LibreOffice not installed")
def test_every_formula_gives_what_the_engine_gives_whatever_the_sign_of_its_inputs():
    rng = random.Random(7)
    wb = Workbook()
    ins, out = wb.active, wb.create_sheet("Calculations")
    ins.title = "Inputs"
    expected, said, row, checked = {}, {}, 0, set()
    for spec in load_registry():
        params = {p: D("0.05") for p in spec.params}
        for args in cases(spec, rng):
            if any(isinstance(v.value, list) for v in args.values()):
                continue
            try:
                result = evaluate(spec, args, params=params, period=FY26 if spec.period == "pair" else None,
                                  other_period=FY25 if spec.period == "pair" else None)
            except (TypeError, ValueError, ArithmeticError, AttributeError):
                continue                                         # list inputs (peers, anchors) and dates: tested elsewhere
            if result.value is None and (not result.is_nm or result.status == MS.NON_COMPARABLE_PERIOD):
                continue                                         # shown in words, never a formula
            row += 1
            cell_of = {}
            for col, (arg, v) in enumerate(args.items(), start=1):
                ins.cell(row, col, v.value)
                cell_of[arg] = f"Inputs!{ins.cell(row, col).coordinate}"
            for col, (p, v) in enumerate(params.items(), start=len(args) + 1):
                ins.cell(row, col, v)
                cell_of[f"param.{p}"] = f"Inputs!{ins.cell(row, col).coordinate}"
            metric = SimpleNamespace(inputs=[{"arg": a, "key": args[a].key, "record_id": a} for a in args])
            if (formula := live_formula(metric, spec, cell_of)) is None:
                continue                                         # shown as the engine's value
            out.cell(row, 1, formula)
            expected[("Calculations", f"A{row}")] = result.value if result.value is not None else "NM"
            said[f"A{row}"] = f"{spec.key} {({a: str(v.value) for a, v in args.items()})}"
            checked.add(spec.key)
    buf = io.BytesIO()
    wb.save(buf)
    r = reconcile(buf.getvalue(), recalculate(buf.getvalue()), expected)
    assert len(checked) > 60 and r.checked > 1500
    assert r.ok, "\n".join(f"{said[m.cell]}: {m.reason} (Python {m.expected}, Excel {m.actual})" for m in r.mismatches[:40])
