"""Excel recalculation and reconciliation (s8_generate/excel_recalc.py): every formula cell against Python; any
mismatch is an Excel mismatch. The real LibreOffice recalculation runs when LibreOffice is installed."""

import io
from datetime import date, datetime
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.pipeline.s8_generate.excel_recalc import reconcile, recalculate, soffice_path

D = Decimal


def book(**cells):
    wb = Workbook()
    ws = wb.active
    ws.title = "Calculations"
    for ref, v in cells.items():
        ws[ref] = v
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


FORMULAS = book(A1=2, A2=3, E1="=A1/A2", E2='=IFERROR(A1/0,"NM")', E3="=A1+A2", E4='=IF(A1>0,"No finance cost",1)')


def test_matching_values_within_double_precision_nm_as_text_and_equal_text():
    recalculated = book(E1=2 / 3, E2="NM", E3=5, E4="No finance cost")
    expected = {("Calculations", "E1"): D(2) / D(3), ("Calculations", "E2"): "NM", ("Calculations", "E3"): D("5"),
                ("Calculations", "E4"): "NM"}                          # a guard's own words are NM too
    r = reconcile(FORMULAS, recalculated, expected)
    assert r.ok and r.checked == 4


def test_every_kind_of_mismatch_is_reported_with_its_cell():
    recalculated = book(E1=0.7, E2=1.5, E4="other")                    # E3 has no result
    expected = {("Calculations", "E1"): D(2) / D(3), ("Calculations", "E2"): "NM", ("Calculations", "E3"): D("5")}
    r = reconcile(FORMULAS, recalculated, expected)
    reasons = {m.cell: m.reason for m in r.mismatches}
    assert reasons == {"E1": "values differ", "E2": "a number where Python has NM", "E3": "no result",
                       "E4": "no Python value"}
    assert str(r.mismatches[0]).startswith("Calculations!E1: values differ")


@pytest.mark.skipif(soffice_path() is None, reason="LibreOffice not installed")
def test_libreoffice_recalculates_openpyxl_formulas_that_have_no_cached_values():
    out = recalculate(FORMULAS)
    r = reconcile(FORMULAS, out, {("Calculations", "E1"): D(2) / D(3), ("Calculations", "E2"): "NM",
                                  ("Calculations", "E3"): D("5"), ("Calculations", "E4"): "No finance cost"})
    assert r.ok, [str(m) for m in r.mismatches]


def test_anchor_list_columns_and_constants_become_live_ranges_and_text():
    from types import SimpleNamespace

    from app.pipeline.s6_calculate.registry import load_registry
    from app.pipeline.s8_generate.excel_working import live_formula

    reg = load_registry()
    m = SimpleNamespace(inputs=[{"arg": "allocations", "key": "anchor.allocations", "record_id": "r1"}])
    cells = {"r1": "Inputs!$E$3", "anchor.allocations.amount": "'Anchor analysis'!$E$3:$E$45",
             "anchor.allocations.category": "'Anchor analysis'!$G$3:$G$45"}
    top5 = live_formula(m, reg["anchor_top5_concentration"], cells)
    assert "{" not in top5 and top5.count("'Anchor analysis'!$E$3:$E$45") == 3
    mix = live_formula(m, reg["anchor_mix_mf"], cells)
    assert mix == ('=IFERROR(IFERROR(SUMIF(\'Anchor analysis\'!$G$3:$G$45,"MF",\'Anchor analysis\'!$E$3:$E$45)/'
                   'SUM(\'Anchor analysis\'!$E$3:$E$45),"NM"),"NM")')
    assert live_formula(m, reg["anchor_mix_mf"], {"r1": "Inputs!$E$3"}) is None     # no anchor rows: no formula


def test_a_linked_date_matches_as_a_date_whatever_form_the_recalculated_cell_takes():
    """A date field linked from the Inputs sheet (IPO Summary: anchor, bid, refund, listing dates) is reconciled as a
    date: LibreOffice may give back a datetime, a date or the Excel serial number."""
    formulas = book(A1=date(2026, 10, 14), E1="=A1", E2="=A1", E3="=A1", E4="=A1", E5="=A1", E6="=A1")
    recalculated = book(E1=datetime(2026, 10, 14), E2=date(2026, 10, 14), E3=46309, E4=datetime(2026, 10, 15),
                        E5="2026-10-14", E6="14 Oct")                  # E5: the Inputs cell holds the ISO text
    expected = {("Calculations", f"E{i}"): date(2026, 10, 14) for i in range(1, 7)}
    r = reconcile(formulas, recalculated, expected)
    assert r.checked == 6
    assert [(m.cell, m.reason) for m in r.mismatches] == [("E4", "dates differ"),
                                                          ("E6", "no date where Python has a date")]
