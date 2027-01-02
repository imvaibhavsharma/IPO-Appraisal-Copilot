"""The benchmark over many RHPs (scripts/bench_rhp.py): what counts as correct, wrong, flagged and missing, and the answer
keys themselves. A score is only worth what these rules are worth, so a wrong value can never pass as anything else."""

import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import bench_rhp as bench  # noqa: E402

D = Decimal
KEY = {
    "fields": {"issuer.legal_name": "Example Industries Limited", "issue.face_value": "2",
               "issue.brlms": ["Alpha Capital Private Limited", "Beta Securities Limited"]},
    "statements": [{
        "unit": "million", "basis": ["consolidated", "standalone"],
        "periods": [{"flow": "FY26", "as_at": "As at 31-Mar-2026"}, {"flow": "FY25", "as_at": "As at 31-Mar-2025"}],
        "values": {"financial.revenue_from_operations": ["1,062.60", "990.10"], "financial.total_assets": ["(5.00)", None],
                   "financial.basic_eps": ["3.98", "-"]}}]}


def record(field, value, basis="Not applicable", period=None, availability="Available", status="Extracted"):
    return {"field": field, "basis": basis, "period": period, "value": value, "availability": availability,
            "status": status, "page": 1}


READ = [record("issuer.legal_name", "EXAMPLE INDUSTRIES LTD."), record("issue.face_value", "2.00"),
        record("issue.brlms", ["Beta Securities Limited", "Alpha Capital Pvt Ltd"]),
        record("financial.revenue_from_operations", "1062600000.00", "Consolidated", "FY26"),
        record("financial.revenue_from_operations", "990100000", "Standalone", "FY25"),
        record("financial.total_assets", "-5000000", "Consolidated", "As at 31-Mar-2026"),
        record("financial.basic_eps", "3.98", "Consolidated", "FY26"), record("financial.basic_eps", "0", "Standalone", "FY25")]


def outcomes(records):
    return {(r["field"], r["period"]): r["outcome"] for r in bench.score(records, KEY)}


def test_a_key_is_read_as_printed():
    """Brackets are negative, a dash is nil, an amount is in the block's unit, EPS in rupees, a balance is as at a date, and
    a null is a value the RHP does not print."""
    got = {(f, p): v for f, _, p, v in bench.expected_values(KEY) if f.startswith("financial.")}
    assert got == {("financial.revenue_from_operations", "FY26"): D("1062600000"),
                   ("financial.revenue_from_operations", "FY25"): D("990100000"),
                   ("financial.total_assets", "As at 31-Mar-2026"): D("-5000000"),
                   ("financial.basic_eps", "FY26"): D("3.98"), ("financial.basic_eps", "FY25"): D(0)}


def test_a_percentage_is_a_ratio_and_every_balance_sheet_figure_is_as_at_a_date():
    key = {"statements": [{"unit": "million", "basis": ["consolidated"],
                           "periods": [{"flow": "FY26", "as_at": "As at 31-Mar-2026"}],
                           "values": {"financial.roe_printed": ["-3646.43%"], "financial.ebitda": ["2.00"],
                                      "financial.net_worth": ["(2.50)"], "financial.trade_payables_msme": ["1.00"]}}]}
    assert {(f, p): v for f, _, p, v in bench.expected_values(key)} == {
        ("financial.roe_printed", "FY26"): D("-36.4643"), ("financial.ebitda", "FY26"): D("2000000"),
        ("financial.net_worth", "As at 31-Mar-2026"): D("-2500000"),
        ("financial.trade_payables_msme", "As at 31-Mar-2026"): D("1000000")}


@pytest.mark.parametrize("printed", ["(128.20%)", "(128.20)%", "-128.20%"])
def test_a_loss_as_a_percentage_is_never_taken_for_an_amount(printed):
    """Atomberg prints its return on net worth as "(128.20%)": still a ratio, not a figure in millions."""
    key = {"statements": [{"unit": "million", "basis": ["consolidated"], "periods": [{"flow": "FY26", "as_at": "x"}],
                           "values": {"financial.roe_printed": [printed]}}]}
    assert [v for *_, v in bench.expected_values(key)] == [D("-1.282")]


def test_every_expected_value_is_correct_or_counted_against_the_readers():
    assert set(outcomes(READ).values()) == {"correct"} and len(outcomes(READ)) == 8
    assert set(outcomes([]).values()) == {"missing"}
    changed = [*READ[:3], record("financial.revenue_from_operations", "1062600001", "Consolidated", "FY26"),
               record("financial.revenue_from_operations", None, "Standalone", "FY25", "Not available", "Conflict"),
               record("financial.total_assets", None, "Consolidated", "As at 31-Mar-2026", "Not available"),
               *READ[6:]]
    got = outcomes(changed)
    assert got[("financial.revenue_from_operations", "FY26")] == "wrong"                  # one rupee off is wrong
    assert got[("financial.revenue_from_operations", "FY25")] == "flagged"
    assert got[("financial.total_assets", "As at 31-Mar-2026")] == "missing"


def test_a_value_on_a_basis_the_rhp_does_not_print_is_wrong():
    """Consolidated FY25 revenue where the RHP prints only a standalone one: it would be shown as read."""
    extra = record("financial.revenue_from_operations", "990100000", "Consolidated", "FY25")
    rows = bench.score([*READ, extra], KEY)
    assert [(r["outcome"], r["basis"], r["expected"]) for r in rows if r["outcome"] != "correct"] == \
        [("wrong", "Consolidated", None)]
    both = {**KEY, "also_prints": ["consolidated"]}                    # a second set of statements the key does not transcribe
    assert all(r["outcome"] == "correct" for r in bench.score([*READ, extra], both))


@pytest.mark.parametrize("got, expected, equal", [
    ("441104, Vapi", "441 104, Vapi", True), ("Alpha & Sons Pvt. Ltd.", "Alpha and Sons Private Limited", True),
    ("Alpha Sons Limited", "Alpha Son Limited", False), (["A", "B"], ["B", "A"], True), (["A"], ["A", "B"], False),
    ("10", "10.00", True), (None, "10", False), ("2026-12-21", "2026-12-21", True), ("2026-12-21", "2026-12-22", False),
    ([{"name": "B Ltd", "pe": "9.10", "page": 4}, {"name": "A Limited", "pe": "12.0"}],
     [{"name": "A Ltd", "pe": "12.00"}, {"name": "B Limited", "pe": "9.1"}], True),
    ([{"name": "A Limited", "pe": "12.1"}], [{"name": "A Limited", "pe": "12.0"}], False),
    ([{"name": "A Limited", "pe": "12.0"}, {"name": "C Limited"}], [{"name": "A Limited", "pe": "12.0"}], False)])
def test_when_two_values_are_the_same(got, expected, equal):
    assert bench.same(got, expected) is equal


def test_a_slip_in_a_key_is_found_by_its_own_totals():
    def key(**values):
        return {"statements": [{"unit": "million", "basis": ["standalone"], "periods": [{"flow": "FY26", "as_at": "x"}],
                                "values": {f"financial.{k}": [v] for k, v in values.items()}}]}

    assert bench.key_errors(key(revenue_from_operations="100.00", other_income="5.00", total_income="105.00")) == []
    assert bench.key_errors(key(revenue_from_operations="100.00", other_income="5.00", total_income="150.00")) == \
        ["FY26: total_income 150.00 is not 105.00"]
    assert bench.key_errors(key(pbt="40.00", total_tax_expense="(10.00)", pat="30.00")) == []      # printed as a deduction
    assert bench.key_errors(key(cash_opening="5.00", net_cash_flow="(2.00)", cash_closing="3.00")) == []
    assert bench.key_errors(key(cash_opening="5.00", net_cash_flow="2.00", cash_closing="3.00")) == \
        ["FY26: cash_closing 3.00 is not 7.00"]
    assert bench.key_errors(key(total_non_current_liabilities="1.00", total_current_liabilities="2.00",
                                total_liabilities="4.00")) == ["FY26: total_liabilities 4.00 is not 3.00"]


def reader(slug: str) -> dict:
    """Stands in for run_company: one company's process dies, one raises."""
    if slug == "dies":
        os._exit(139)
    if slug == "raises":
        raise ValueError("no pages")
    return {"slug": slug, "seconds": 1, "records": [], "issues": [], "timings": {}}


def test_a_company_whose_process_dies_costs_only_itself():
    got = dict(bench.run_all({s: (s,) for s in ("a", "dies", "b", "raises", "c")}, 2, reader))
    assert sorted(got) == ["a", "b", "c", "dies", "raises"]
    assert [got[s]["issues"] for s in "abc"] == [[], [], []]
    assert got["dies"]["issues"][0].startswith("CRASH BrokenProcessPool")
    assert got["raises"]["issues"] == ["CRASH ValueError: no pages"]


def test_a_sum_the_rhp_prints_untied_is_named_with_its_reason():
    """The key says why; a reason for a sum that ties after all is a slip in the key."""
    def key(total):
        return {"statements": [{"unit": "million", "basis": ["standalone"], "periods": [{"flow": "FY26", "as_at": "x"}],
                                "values": {"financial.total_non_current_liabilities": ["1.00"],
                                           "financial.total_current_liabilities": ["2.00"],
                                           "financial.total_liabilities": [total]}}]}

    message = "FY26: total_liabilities 4.00 is not 3.00"
    assert bench.key_errors(key("4.00")) == [message]
    assert bench.key_errors({**key("4.00"), "untied": {message: "the RHP prints a third line"}}) == []
    assert bench.key_errors({**key("3.00"), "untied": {message: "stale"}}) == [f"named as untied, but it ties: {message}"]


def test_the_answer_keys_and_the_split():
    """Every key belongs to a company of the manifest and its totals add up; the split is by position, never by hand."""
    companies = bench.manifest()
    assert [c["position"] for c in companies] == list(range(1, len(companies) + 1))
    def split(p):
        late = next((name for start, name in ((73, "heldout7"), (60, "heldout6"), (52, "heldout5"), (42, "heldout4"),
                                              (33, "reserve3"), (24, "heldout3"), (19, "heldout2")) if p >= start), None)
        return late or ("dev" if p % 2 else "heldout")
    assert all(c["split"] == split(c["position"]) for c in companies)
    keys = {p.stem for p in (REPO / "data" / "bench" / "gold").glob("*.yaml")}
    assert keys <= {c["slug"] for c in companies} and {c["slug"] for c in companies if c["split"] == "dev"} <= keys
    wrong = {slug: errors for slug in sorted(keys) if (errors := bench.key_errors(bench.gold(slug)))}
    assert not wrong, wrong


def test_the_report_counts_wrong_values_in_the_open(monkeypatch):
    monkeypatch.setattr(bench, "gold", lambda slug: KEY)
    bad = [*READ[:3], record("financial.revenue_from_operations", "1", "Consolidated", "FY26"), *READ[4:]]
    text = bench.report({"x": {"records": bad, "seconds": 1.0}}, [{"slug": "x", "company": "X", "split": "dev"}], detail=True)
    assert "| X | dev | 8 | 7 | 1 | 0 | 0 | 88% | 1.0 |" in text
    assert "wrong    financial.revenue_from_operations Cons FY26: expected '1062600000.00', got '1' (page 1)" in text


def test_a_sealed_set_is_read_only_when_it_is_named(monkeypatch):
    """Its companies are in none of the other sets, have no answer key before their run, and "all" leaves them out."""
    assert not {e["slug"] for e in bench.sealed()} & {c["slug"] for c in bench.manifest()}
    asked, waiting = [], {"slug": "still-to-come", "split": "reserve3", "pdf": "https://x/rhp.pdf", "sha256": "0" * 64}
    monkeypatch.setattr(bench, "download", asked.append)
    monkeypatch.setattr(bench, "sealed", lambda: [waiting])
    bench.main(["--split", "all", "--download"])
    assert [e["slug"] for e in asked[0]] == [c["slug"] for c in bench.manifest()]
    bench.main(["--split", "reserve3", "--download"])
    assert waiting in asked[1] and {e["split"] for e in asked[1]} == {"reserve3"}
