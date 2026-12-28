"""Calculation engine (design §4.7, §7): every registered metric, NM guards, both price bands, one basis per metric.

Tonbo figures are from the RHP (capital structure, PDF index 110; basis for offer price, printed page 139).
Other figures are illustrative hand calculations.
"""

from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.core.errors import MixedBasisError
from app.models.enums import MetricExceptionStatus as MS
from app.models.enums import PriceBasis, ReportingBasis
from app.pipeline.s5_validate.normalise import fiscal_year, parse_period
from app.pipeline.s6_calculate import graph
from app.pipeline.s6_calculate.bank_metrics import headroom, params_from_policy, pending_commitments_total
from app.pipeline.s6_calculate import issuer_reported
from app.pipeline.s6_calculate.engine import Value, compute, evaluate
from app.pipeline.s6_calculate.registry import RegistryError, build_registry, load_registry

CATALOGUE = Path(__file__).resolve().parents[1] / "app" / "catalogue"
REPO = Path(__file__).resolve().parents[2]
C, S, NA = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE, ReportingBasis.NOT_APPLICABLE
LOWER, UPPER, NONE = PriceBasis.LOWER, PriceBasis.UPPER, PriceBasis.NONE
FY23, FY24, FY25, FY26 = (fiscal_year(y) for y in (2023, 2024, 2025, 2026))
Q1 = parse_period("three months period ended June 30, 2026")
PARAMS = params_from_policy(yaml.safe_load((CATALOGUE / "policy_rules.yaml").read_text(encoding="utf-8")))


def D(s):
    return Decimal(s)


def as_at(period):
    return parse_period(f"As at {period.end:%B %d, %Y}")


def fin(key, period, value, basis=C):
    return Value(f"financial.{key}", D(value), basis=basis, period=period)


def tonbo():
    """Tonbo Imaging: offer for sale only, so the fresh issue is Not applicable (set by rule)."""
    return [
        Value("issue.type", "ofs"),
        Value("issue.fresh_issue_amount", None, not_applicable=True),
        Value("issue.fresh_issue_expenses", None, not_applicable=True),
        Value("issue.ofs_shares", D("12174046")),
        Value("issue.price_band_lower", D("665")),
        Value("issue.price_band_upper", D("700")),
        Value("shareholding.pre_issue_shares", D("57282100")),
        fin("diluted_eps", FY24, "13.63"),
        fin("diluted_eps", FY25, "12.70"),
        fin("diluted_eps", FY26, "8.88"),
        fin("diluted_eps", Q1, "3.20"),
        fin("pat", FY26, "508800000"),
        fin("pat", Q1, "-177370000"),
    ]


TONBO_EPS = D("508800000") / D("57282100")          # bank method: FY26 PAT / post-issue shares (8.8824)


def run(values, **kw):
    return compute(values, params=PARAMS, **kw)


# --- registry -------------------------------------------------------------------------------------------------
def test_every_catalogue_metric_is_registered_with_an_excel_twin():
    reg = load_registry()
    keys = [m["key"] for m in yaml.safe_load((CATALOGUE / "calculations.yaml").read_text(encoding="utf-8"))["metrics"]]
    assert sorted(reg.keys()) == sorted(keys)
    for spec in reg:
        assert spec.excel.startswith("=") and spec.formula and spec.unit
        for arg in spec.inputs:
            assert "{" + arg in spec.excel, (spec.key, arg)


def test_every_input_key_is_a_field_metric_or_case_input():
    fields = {f["key"] for f in yaml.safe_load((CATALOGUE / "fields.yaml").read_text(encoding="utf-8"))["fields"]}
    reg = load_registry()
    for spec in reg:
        for key in spec.input_keys:
            ok = key in fields or key in {"case.price", "case.amount_tested"} or (
                key.startswith("metric.") and key[7:] in reg.keys())
            assert ok, (spec.key, key)


def test_registry_rejects_unknown_function_and_bad_placeholders():
    good = {"key": "pe", "formula": "f", "excel": '=IF({eps}<=0,"NM",{price}/{eps})', "unit": "x",
            "period": "latest_fy", "price_basis": "both", "inputs": {"eps": "financial.diluted_eps", "price": "case.price"}}
    with pytest.raises(RegistryError, match="no function"):
        build_registry({"metrics": [{**good, "key": "not_a_metric"}]}, require_all=False)
    with pytest.raises(RegistryError, match="placeholder"):
        build_registry({"metrics": [{**good, "excel": "={price}/{earnings}"}]}, require_all=False)
    with pytest.raises(RegistryError, match="case.price"):
        build_registry({"metrics": [{**good, "price_basis": "none"}]}, require_all=False)
    with pytest.raises(RegistryError, match="unknown"):
        build_registry({"metrics": [{**good, "threshold": "0.95"}]}, require_all=False)
    assert build_registry({"metrics": [good]}, require_all=False).keys() == ["pe"]


def test_cycle_is_rejected_at_start_up():
    with pytest.raises(graph.CycleError, match="a -> b -> a"):
        graph.topological_order({"a": ["b", "financial.pat"], "b": ["a"]})


def test_order_puts_dependencies_first_and_downstream_is_minimal():
    reg = load_registry()
    order = reg.order
    assert order.index("fresh_issue_shares") < order.index("post_issue_shares") < order.index("market_cap_post_issue")
    assert order.index("market_cap_post_issue") < order.index("pb")
    assert reg.downstream(["financial.diluted_eps"]) == []          # P/E uses the bank's EPS (14 Dec 2026)
    assert reg.downstream(["valuation.pe_printed_upper"]) == ["pe_printed_check"]
    assert {"eps_annualised", "pe", "pe_printed_check", "pe_premium_to_peer_median"} <= set(
        reg.downstream(["financial.pat"]))
    hit = set(reg.downstream(["shareholding.pre_issue_shares"]))
    assert {"post_issue_shares", "market_cap_post_issue", "free_float_post_issue", "bank_holding_post_allotment",
            "pb", "ev_ebitda", "eps_annualised", "pe"} <= hit
    assert "ebitda_margin" not in hit


# --- issue and valuation: Tonbo at both price-band ends -------------------------------------------------------
def test_tonbo_market_cap_at_both_bands():
    res = run(tonbo())
    assert res.one("market_cap_post_issue", price=LOWER).value == D("38092596500")
    assert res.one("market_cap_post_issue", price=UPPER).value == D("40097470000")
    assert res.one("market_cap_post_issue", price=LOWER).reporting_basis == NA


def test_ofs_only_shares_are_not_price_dependent():
    res = run(tonbo())
    fresh = res.one("fresh_issue_shares")
    assert (fresh.value, fresh.price_basis) == (D("0"), NONE)
    post = res.one("post_issue_shares")
    assert (post.value, post.price_basis) == (D("57282100"), NONE)


def test_tonbo_issue_size_matches_gold_at_upper_band():
    res = run(tonbo())
    assert res.one("issue_size", price=UPPER).value == D("8521832200")
    assert res.one("issue_size", price=LOWER).value == D("8095740590")


def test_pe_uses_latest_full_year_not_the_stub():
    """Decision 14 Dec 2026: EPS = latest full-year PAT / post-issue shares (the bank's working), not the stub
    and not the printed diluted EPS: Tonbo 8.8824, P/E 74.87 / 78.81."""
    res = run(tonbo())
    eps = res.one("eps_annualised", basis=C)
    assert (eps.value, eps.period.label) == (TONBO_EPS, "FY26")
    lower = res.one("pe", price=LOWER, basis=C)
    assert lower.period.label == "FY26"
    assert lower.value == D("665") / TONBO_EPS
    assert res.one("pe", price=UPPER, basis=C).value == D("700") / TONBO_EPS
    assert lower.value.quantize(D("0.01")) == D("74.87")
    assert res.one("pe", price=UPPER, basis=C).value.quantize(D("0.01")) == D("78.81")
    assert lower.formula == "Price / EPS (latest full-year PAT annualised / post-issue shares)"
    used = {v.key for v in lower.inputs}
    assert used == {"metric.eps_annualised", "issue.price_band_lower"}


def test_price_dependent_metrics_exist_at_both_bands():
    res = run(tonbo())
    for spec in load_registry():
        if spec.price_basis == "both":
            prices = {r.price_basis for r in res.find(spec.key)}
            assert prices == (set() if spec.skip_if_missing else {LOWER, UPPER}), spec.key   # Tonbo prints the shares


def test_fresh_issue_makes_shares_price_dependent():
    values = [
        Value("issue.type", "fresh"),
        Value("issue.ofs_shares", None, not_applicable=True),                  # set by rule: a fresh issue only
        Value("issue.fresh_issue_amount", D("1000000000")),
        Value("issue.price_band_lower", D("500")),
        Value("issue.price_band_upper", D("520")),
        Value("shareholding.pre_issue_shares", D("48000000")),
        Value("shareholding.promoter_post_shares", D("30000000")),
    ]
    res = run(values)
    assert res.one("fresh_issue_shares", price=LOWER).value == D("2000000")
    assert res.one("post_issue_shares", price=LOWER).value == D("50000000")
    assert res.one("free_float_post_issue", price=LOWER).value == D("0.04")             # offered / post-issue
    fresh_upper = D("1000000000") / D("520")
    assert res.one("free_float_post_issue", price=UPPER).value == fresh_upper / (D("48000000") + fresh_upper)
    assert res.one("public_holding_post_issue", price=LOWER).value == D("0.4")        # supplementary


def test_a_fresh_issue_stated_as_a_number_of_shares_gives_its_amount_at_each_band():
    values = [Value("issue.type", "both"), Value("issue.fresh_issue_shares", D("1000000")),
              Value("issue.ofs_shares", D("500000")), Value("issue.fresh_issue_amount", None),   # not printed
              Value("issue.price_band_lower", D("95")), Value("issue.price_band_upper", D("100")),
              Value("shareholding.pre_issue_shares", D("9000000")), fin("pat", FY26, "20000000"),
              fin("net_worth", as_at(FY26), "300000000")]
    res = run(values)
    assert {(r.price_basis, r.value) for r in res.find("fresh_issue_shares")} == {(LOWER, D("1000000")), (UPPER, D("1000000"))}
    assert res.one("fresh_issue_amount_derived", price=LOWER).value == D("95000000")
    assert res.one("issue_size", price=UPPER).value == D("150000000")                      # (10 lakh + 5 lakh) x 100
    assert res.one("post_issue_shares", price=UPPER).value == D("10000000")
    assert res.one("free_float_post_issue", price=UPPER).value == D("0.15")
    assert res.one("pe", price=UPPER, basis=C).value == D("50")
    after = res.one("post_issue_net_worth", price=UPPER, basis=C)
    assert after.value == D("400000000") and "expenses, which are not printed" in after.note


def test_an_offer_for_sale_stated_as_an_amount_keeps_the_amount_and_derives_the_shares():
    values = [Value("issue.type", "ofs"), Value("issue.fresh_issue_amount", None, not_applicable=True),
              Value("issue.fresh_issue_shares", None, not_applicable=True), Value("issue.ofs_shares", None),
              Value("issue.ofs_amount", D("28300000000")), Value("issue.price_band_lower", D("290")),
              Value("issue.price_band_upper", D("307")), Value("shareholding.pre_issue_shares", D("1000000000")),
              *SPLIT, Value("issue.employee_reservation_shares", None, not_applicable=True),
              Value("issue.shareholder_reservation_shares", None, not_applicable=True)]
    res = run(values)
    assert {r.value for r in res.find("issue_size")} == {D("28300000000")}                # the printed amount, exactly
    assert res.one("full_book_size", price=UPPER).value == D("28300000000") * D("0.7")
    shares = res.one("ofs_shares_derived", price=UPPER).value
    assert shares == D("28300000000") / D("307")
    assert res.one("free_float_post_issue", price=UPPER).value == shares / D("1000000000")
    assert res.one("post_issue_shares").value == D("1000000000")                          # no fresh issue: one value
    assert res.one("retail_portion_shares", price=UPPER).value == (shares * D("0.35")).to_integral_value(ROUND_CEILING)


def test_the_other_form_is_derived_only_where_it_is_not_printed():
    keys = ("fresh_issue_amount_derived", "ofs_shares_derived", "employee_reservation_shares_derived",
            "shareholder_reservation_shares_derived")
    assert not [r for k in keys for r in run(tonbo()).find(k)]                             # nothing to derive
    both = run([v for v in tonbo() if v.key not in ("issue.type", "issue.fresh_issue_amount")] + [
        Value("issue.type", "both"), Value("issue.fresh_issue_shares", D("1000000")),
        Value("issue.fresh_issue_amount", D("690000000"))])                                # both forms printed
    assert not both.find("fresh_issue_amount_derived")
    assert both.one("fresh_issue_shares", price=LOWER).value == D("1000000")
    assert both.one("issue_size", price=LOWER).value == D("690000000") + D("12174046") * 665


def test_post_issue_net_worth_ev_ebitda_and_pb():
    values = tonbo() + [
        fin("net_worth", as_at(FY25), "4000000000"),
        fin("net_worth", as_at(FY26), "5000000000"),
        fin("net_worth", as_at(Q1), "5300000000"),
        fin("ebitda", FY26, "1200000000"),
        fin("total_borrowings", as_at(FY26), "300000000"),
        fin("cash_and_equivalents", as_at(FY26), "500000000"),
    ]
    res = run(values)
    nw = res.one("post_issue_net_worth", basis=C)
    assert (nw.value, nw.period.end) == (D("5000000000"), FY26.end)          # OFS: no proceeds, latest FY end
    assert res.one("pb", basis=C, price=UPPER).value == D("40097470000") / D("5000000000")
    ev = D("38092596500") + D("300000000") - D("500000000")
    assert res.one("ev_ebitda", basis=C, price=LOWER).value == ev / D("1200000000")


def test_peer_premium_excludes_nm_peers_and_lists_them():
    peers = [{"name": "A", "pe": D("40")}, {"name": "B", "pe": None}, {"name": "C", "pe": D("60")},
             {"name": "D", "pe": D("-5")}, {"name": "E", "pe": D("50")}]
    res = run(tonbo() + [Value("valuation.peers", peers)])
    r = res.one("pe_premium_to_peer_median", basis=C, price=UPPER)
    assert r.value == (D("700") / TONBO_EPS) / D("50") - 1
    assert "B" in r.note and "D" in r.note


# --- financial metrics ----------------------------------------------------------------------------------------
def financials(basis=C):
    rows = {
        "revenue_from_operations": {FY24: "100", FY25: "120", FY26: "150", Q1: "40"},
        "ebitda": {FY24: "20", FY25: "30", FY26: "45", Q1: "8"},
        "pat": {FY24: "10", FY25: "15", FY26: "18", Q1: "3"},
        "total_income": {FY26: "150", Q1: "40"},
        "pat_attributable_to_owners": {FY26: "17"},
        "pbt": {FY26: "24"},
        "finance_cost": {FY26: "6"},
        "other_income": {FY26: "3"},
        "cfo": {FY26: "36"},
        "trade_receivables": {as_at(FY26): "30", as_at(Q1): "12"},
        "net_worth": {as_at(FY26): "100"},
        "total_borrowings": {as_at(FY26): "50"},
    }
    return [fin(k, p, v, basis) for k, per in rows.items() for p, v in per.items()]


def test_growth_margins_and_returns():
    res = run(financials())
    assert res.one("revenue_growth_yoy", basis=C, period="FY25").value == D("0.2")
    assert res.one("revenue_growth_yoy", basis=C, period="FY26").value == D("0.25")
    assert not res.find("revenue_growth_yoy", period=Q1.label)              # stubs never mixed with full years
    cagr = res.one("revenue_cagr", basis=C)
    assert abs(cagr.value - (D("1.5").sqrt() - 1)) < D("1e-20") and "FY24 to FY26" in cagr.note
    assert res.one("ebitda_margin", basis=C, period="FY26").value == D("0.3")
    assert res.one("ebitda_margin", basis=C, period=Q1.label).value == D("0.2")
    assert res.one("pat_margin", basis=C, period="FY26").value == D("0.12")          # PAT / total income
    assert res.one("roe_computed", basis=C, period="FY26").value == D("0.17")
    assert res.one("ebit", basis=C, period="FY26").value == D("30")
    assert res.one("roce_computed", basis=C, period="FY26").value == D("0.2")
    assert res.one("debt_to_equity", basis=C).value == D("0.5")
    assert res.one("interest_coverage", basis=C, period="FY26").value == D("5")
    assert res.one("cash_conversion", basis=C, period="FY26").value == D("0.8")
    assert res.one("other_income_share", basis=C, period="FY26").value == D("0.125")


def test_roe_and_roce_are_the_rhp_printed_kpis_and_the_computed_ones_are_supplementary():
    printed = [fin("roe_printed", FY26, "0.2020"), fin("roce_printed", FY26, "0.2741")]
    res = run(financials() + printed)
    roe, roce = res.one("roe", basis=C, period="FY26"), res.one("roce", basis=C, period="FY26")
    assert (roe.value, roce.value) == (D("0.2020"), D("0.2741"))
    assert roe.note == "as printed in the RHP (KPI table)" and [v.key for v in roe.inputs] == ["financial.roe_printed"]
    assert res.one("roe_computed", basis=C, period="FY26").value == D("0.17")       # different definition, kept apart
    assert not [m.value for m in run(financials()).find("roe") if m.value is not None]   # never computed in its place


def test_days_use_the_period_day_count():
    res = run(financials())
    assert res.one("receivable_days", basis=C, period="FY26").value == D("30") / D("150") * 365
    assert res.one("receivable_days", basis=C, period=Q1.label).value == D("12") / D("40") * 91


def test_negative_or_zero_denominators_give_nm():
    values = [fin("revenue_from_operations", FY25, "-10"), fin("revenue_from_operations", FY26, "50"),
              fin("ebitda", FY26, "5"), fin("pbt", FY26, "10"), fin("finance_cost", FY26, "0"),
              fin("net_worth", as_at(FY26), "-20"), fin("total_borrowings", as_at(FY26), "5")]
    res = run(values)
    growth = res.one("revenue_growth_yoy", basis=C, period="FY26")
    assert (growth.value, growth.status, growth.is_nm) == (None, MS.NEGATIVE_DENOMINATOR, True)
    assert res.one("debt_to_equity", basis=C).status == MS.NEGATIVE_DENOMINATOR
    cover = res.one("interest_coverage", basis=C, period="FY26")
    assert (cover.value, cover.status, cover.note) == (None, MS.DIVISION_BY_ZERO, "No finance cost")
    assert res.one("revenue_cagr", basis=C).is_nm


def test_non_consecutive_years_are_not_comparable():
    res = run([fin("revenue_from_operations", FY23, "100"), fin("revenue_from_operations", FY25, "120")])
    assert res.one("revenue_growth_yoy", basis=C).status == MS.NON_COMPARABLE_PERIOD


def test_each_basis_is_computed_separately():
    res = run(financials(C) + [fin("revenue_from_operations", FY26, "140", S), fin("ebitda", FY26, "28", S)])
    assert res.one("ebitda_margin", basis=C, period="FY26").value == D("0.3")
    assert res.one("ebitda_margin", basis=S, period="FY26").value == D("0.2")
    for r in res:
        assert {v.basis for v in r.inputs} - {NA} <= {r.reporting_basis}


def test_growth_across_bases_is_reported_not_computed_or_dropped():
    """Tonbo: FY24 restated on a standalone basis only, FY25 onwards consolidated."""
    values = [fin("revenue_from_operations", FY24, "4281.89", S), fin("revenue_from_operations", FY25, "4690.80", C),
              fin("revenue_from_operations", FY26, "3626.48", C)]
    res = run(values)
    fy25 = res.one("revenue_growth_yoy", basis=C, period="FY25")
    assert (fy25.value, fy25.status) == (None, MS.NON_COMPARABLE_PERIOD)
    assert fy25.note == "FY24 is reported only on the Standalone basis; growth across bases is not computed"
    assert {v.basis for v in fy25.inputs} == {C}
    assert res.one("revenue_growth_yoy", basis=C, period="FY26").value == D("3626.48") / D("4690.80") - 1
    cagr = res.one("revenue_cagr", basis=C)
    assert "FY25 to FY26" in cagr.note and "FY24 is reported only on the Standalone basis" in cagr.note
    assert not res.find("revenue_growth_yoy", basis=S)                  # one standalone year: nothing to compare



ISSUER_GROWTH = "financial.revenue_growth_issuer_reported"


def test_reported_only_fields_are_never_calculation_or_rule_inputs():
    reported = issuer_reported.reported_only_fields()
    assert reported == {ISSUER_GROWTH: "revenue_growth_yoy"}
    reg = load_registry()
    assert all(m in reg.keys() for m in reported.values())
    assert not {k for spec in reg for k in spec.input_keys} & reported.keys()
    rules = yaml.safe_load((CATALOGUE / "policy_rules.yaml").read_text(encoding="utf-8"))["rules"]
    assert not [r["id"] for r in rules if any(r["input"].startswith(k) for k in reported)]


def test_issuer_reported_growth_is_shown_beside_a_non_comparable_growth_only_and_never_computed_with():
    """Tonbo risk factor 1 (RHP printed page 22) prints FY25 revenue growth 9.55%: standalone FY24 to consolidated
    FY25. It sits beside the Non-comparable FY25 growth, labelled; the calculation does not change."""
    values = [fin("revenue_from_operations", FY24, "4281.89", S), fin("revenue_from_operations", FY25, "4690.80", C),
              fin("revenue_from_operations", FY26, "3626.48", C)]
    printed = Value(ISSUER_GROWTH, D("0.0955"), period=FY25, ref=("growth-rf1", 1), printed="9.55%")
    res, with_printed = run(values), run([*values, printed])
    assert [(r.metric, r.value, r.status) for r in res] == [(r.metric, r.value, r.status) for r in with_printed]
    shown = issuer_reported.beside(with_printed, [*values, printed])
    assert list(shown) == [("revenue_growth_yoy", "FY25")]
    item = shown[("revenue_growth_yoy", "FY25")]
    assert (item.value, item.ref, item.printed) == (D("0.0955"), ("growth-rf1", 1), "9.55%")
    assert (item.label, item.caveat) == ("Issuer-reported", "as presented by the issuer; bases differ")
    comparable = [fin("revenue_from_operations", FY24, "4281.89", C), *values[1:]]
    assert issuer_reported.beside(run(comparable), [*comparable, printed]) == {}

def test_mixed_basis_raises():
    spec = load_registry()["ebitda_margin"]
    with pytest.raises(MixedBasisError):
        evaluate(spec, {"revenue": fin("revenue_from_operations", FY26, "150", C),
                        "ebitda": fin("ebitda", FY26, "45", S)})


def test_inputs_from_different_periods_are_not_comparable():
    spec = load_registry()["ebitda_margin"]
    r = evaluate(spec, {"revenue": fin("revenue_from_operations", FY26, "150"), "ebitda": fin("ebitda", Q1, "8")})
    assert (r.value, r.status) == (None, MS.NON_COMPARABLE_PERIOD)


def test_missing_and_conflicting_inputs():
    res = run([fin("revenue_from_operations", FY26, "150"), fin("ebitda", FY26, "40"), fin("ebitda", FY26, "45"),
               fin("pat", FY25, "10"), fin("total_income", FY25, "120"), fin("revenue_from_operations", FY25, "120")])
    assert res.one("ebitda_margin", basis=C, period="FY26").status == MS.CONFLICT_IN_INPUT     # never silently pick
    assert res.one("ebitda_margin", basis=C, period="FY25").status == MS.UNSUPPORTED
    flagged = res.one("pat_margin", basis=C, period="FY25")
    assert flagged.value == D("10") / D("120")
    conflicted = run([Value("shareholding.pre_issue_shares", D("1"), conflict=True), *tonbo()[:6]])
    assert conflicted.one("post_issue_shares").status == MS.CONFLICT_IN_INPUT
    assert conflicted.one("market_cap_post_issue", price=UPPER).status == MS.CONFLICT_IN_INPUT   # propagated


def test_not_applicable_is_zero_only_where_a_rule_says_so():
    values = tonbo() + [Value("issue.employee_reservation_shares", None, not_applicable=True),
                        Value("issue.employee_discount", D("65"))]
    assert run(values).one("employee_discount_amount").status == MS.UNSUPPORTED       # not counted as zero
    fresh_only = [v for v in tonbo() if v.key != "issue.ofs_shares"] + [Value("issue.ofs_shares", None,
                                                                              not_applicable=True)]
    assert run(fresh_only).one("issue_size", price=UPPER).value == D("0")              # na_as_zero: ofs_shares


def test_issue_size_is_net_of_the_employee_discount_when_printed():
    """Decision 14 Dec 2026: as the price band ad (Rs 8,094.83 mn / 8,520.92 mn) and the bank's working."""
    res = run(tonbo() + [Value("issue.employee_reservation_shares", D("14000")),
                         Value("issue.employee_discount", D("65"))])
    upper, lower = res.one("issue_size", price=UPPER), res.one("issue_size", price=LOWER)
    assert upper.value == D("8521832200") - D("910000") == D("8520922200")
    assert lower.value == D("8094830590") and "net of the employee discount" in upper.note
    assert res.one("employee_discount_amount").value == D("910000")
    gross = run(tonbo()).one("issue_size", price=UPPER)
    assert gross.value == D("8521832200") and gross.note == "no employee discount printed: gross offer size"


def test_pe_printed_is_a_cited_cross_check_that_raises_a_conflict_beyond_its_rounding():
    """The ad prints 78.83 / 74.89 (diluted EPS); the bank's method gives 78.81 / 74.87: a source conflict for the
    reviewer, never silently picked. Within half a unit of the printed 2 dp the printed value agrees."""
    from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT

    printed = [Value("valuation.pe_printed_lower", D("74.89")), Value("valuation.pe_printed_upper", D("78.83"))]
    res = run(tonbo() + printed)
    for band, shown in ((UPPER, "78.81"), (LOWER, "74.87")):
        r = res.one("pe_printed_check", price=band, basis=C)
        assert r.value is None and r.status == MS.CONFLICT_IN_INPUT and r.note.startswith(DERIVED_CONFLICT)
        assert f"computed {shown}" in r.note
    near = [Value("valuation.pe_printed_lower", D("74.87")), Value("valuation.pe_printed_upper", D("78.81"))]
    ok = run(tonbo() + near).one("pe_printed_check", price=UPPER, basis=C)
    assert (ok.value, ok.status) == (D("78.81"), MS.NONE)
    assert run(tonbo()).one("pe_printed_check", price=UPPER, basis=C).status == MS.UNSUPPORTED   # nothing printed


def test_free_float_public_and_promoter_holdings_follow_the_bank_working():
    """Tonbo: offered 12,174,046 / 57,282,100 = 21.25% (free float); public 85.44% post, 81.42% pre; promoter
    18.58% pre (computed), 14.56% post; share capital 11.46 crore pre and post."""
    res = run(tonbo() + [Value("shareholding.promoter_pre_shares", D("10642300")),
                         Value("shareholding.promoter_post_shares", D("8342600")),
                         Value("issue.face_value", D("2"))])
    pct = {k: res.one(k).value.scaleb(2).quantize(D("0.01")) for k in (
        "free_float_post_issue", "public_holding_post_issue", "public_holding_pre_issue", "promoter_pre_pct",
        "promoter_post_pct")}
    assert pct == {"free_float_post_issue": D("21.25"), "public_holding_post_issue": D("85.44"),
                   "public_holding_pre_issue": D("81.42"), "promoter_pre_pct": D("18.58"),
                   "promoter_post_pct": D("14.56")}
    assert res.one("share_capital_pre_issue").value == res.one("share_capital_post_issue").value == D("114564200")


def test_promoter_post_shares_derived_from_the_rhp_where_the_ad_rows_are_not_read_and_checked_where_they_are():
    """Tonbo: 10,642,300 pre-offer less 2,299,700 offered by the promoters and the promoter group = 8,342,600."""
    from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT

    base = tonbo() + [Value("shareholding.promoter_pre_shares", D("10642300")),
                      Value("issue.promoter_ofs_shares", D("2299700"))]
    res = run(base)
    derived = res.one("promoter_post_shares_derived")
    assert derived.value == D("8342600") and "full subscription" in derived.note
    post = res.one("promoter_post_pct")
    assert post.value.scaleb(2).quantize(D("0.01")) == D("14.56")
    assert "metric.promoter_post_shares_derived" in [v.key for v in post.inputs]
    assert res.one("public_holding_post_issue").value.scaleb(2).quantize(D("0.01")) == D("85.44")
    agree = run(base + [Value("shareholding.promoter_post_shares", D("8342600"))]).one("promoter_post_pct")
    assert "shareholding.promoter_post_shares" in [v.key for v in agree.inputs]           # the printed rows win
    differ = run(base + [Value("shareholding.promoter_post_shares", D("8000000"))]).one("promoter_post_pct")
    assert differ.status == MS.CONFLICT_IN_INPUT and differ.note.startswith(DERIVED_CONFLICT)
    over = run(tonbo() + [Value("shareholding.promoter_pre_shares", D("100")),
                          Value("issue.promoter_ofs_shares", D("101"))])
    assert over.one("promoter_post_shares_derived").status == MS.UNSUPPORTED


def test_float_inputs_are_refused():
    with pytest.raises(TypeError):
        Value("issue.price_band_upper", 700.0)
    with pytest.raises(TypeError):
        compute(tonbo(), params={"stop_loss_factor": 0.95})


def test_results_are_decimal_and_unrounded():
    res = run(tonbo())
    pe = res.one("pe", price=UPPER, basis=C).value
    assert isinstance(pe, Decimal) and len(pe.as_tuple().digits) > 20


# --- anchor ---------------------------------------------------------------------------------------------------
ALLOCATIONS = [
    {"name": "Fund A", "category": "Mutual Fund", "amount": D("300")},
    {"name": "Life Co", "category": "Insurance Company", "amount": D("200")},
    {"name": "Global B", "category": "Foreign Portfolio Investor", "amount": D("150")},
    {"name": "Fund C", "category": "MF", "amount": D("100")},
    {"name": "Fund D", "category": "mutual fund", "amount": D("100")},
    {"name": "AIF E", "category": "Alternative Investment Fund", "amount": D("100")},
    {"name": "Unknown", "category": "", "amount": D("50")},
]


def test_anchor_metrics():
    values = tonbo() + [Value("anchor.total_amount", D("1000")), Value("anchor.allocations", ALLOCATIONS),
                        Value("anchor.total_shares", D("1500000")), Value("issue.qib_portion_shares", D("6000000"))]
    res = run(values)
    assert res.one("anchor_top5_concentration").value == D("850") / D("1000")
    mix = {k: res.one(f"anchor_mix_{k}").value for k in ("mf", "insurer", "fpi", "other")}
    assert mix == {"mf": D("0.5"), "insurer": D("0.2"), "fpi": D("0.15"), "other": D("0.15")}
    assert sum(mix.values()) == 1
    assert res.one("anchor_share_of_qib").value == D("0.25")
    assert res.one("anchor_share_of_issue", price=UPPER).value == D("1000") / D("8521832200")


# --- bank metrics (simulated exposure data) -------------------------------------------------------------------
def bank_values(amount_tested):
    """amount_tested: the application; R5 and R6 test the expected allotment, application / 25 in whole lots."""
    return tonbo() + [
        Value("issue.lot_size", D("21")),
        Value("bank.existing_holding_shares", D("0")),
        Value("case.amount_tested", D(amount_tested)),
        Value("bank.industry_utilisation", D("180000000")),
        Value("bank.industry_pending_commitments", D("100000000")),
    ]


def test_stop_loss_factor_comes_from_the_policy_rules():
    assert PARAMS == {"stop_loss_factor": D("0.95"), "holding_limit": D("0.01")}
    res = run(tonbo())
    assert res.one("stop_loss_trigger_price", price=UPPER).value == D("665.00")
    assert res.one("stop_loss_trigger_price", price=LOWER).value == D("631.75")
    with pytest.raises(ValueError, match="stop_loss_factor"):
        compute(tonbo(), params={})


def test_bank_holding_lower_band_is_worst_case():
    res = run(bank_values("3750000000"))
    lower = res.one("bank_holding_post_allotment", price=LOWER).value
    upper = res.one("bank_holding_post_allotment", price=UPPER).value
    assert lower == D("225561") / D("57282100")              # 15 cr / 665 = 225,563.9 shares; 10,741 lots of 21
    assert lower > upper


def test_industry_exposure_after_includes_pending_and_the_expected_allotment():
    res = run(bank_values("3750000000"))                    # 375 cr applied: 15 cr expected at 25x
    assert res.one("industry_group_exposure_after").value == D("430000000")
    grouped = run(bank_values("3750000000") + [Value("bank.group_utilisation", D("400000000")),
                                               Value("bank.group_pending_commitments", D("0"))])
    r = grouped.one("industry_group_exposure_after")
    assert r.value == D("550000000") and "group" in r.note
    no_group = run(bank_values("3750000000") + [Value("bank.group_utilisation", None, not_applicable=True),
                                                Value("bank.group_pending_commitments", None, not_applicable=True)])
    r = no_group.one("industry_group_exposure_after")         # Not applicable by rule: absent, not Unsupported
    assert r.value == D("430000000") and r.status == MS.NONE and "no group exposure" in r.note


def test_application_and_allotment_scenarios_follow_the_bank_working():
    """Synthetic application of 500 cr on Tonbo's public terms (lot 21, face value 2, post-issue 57,282,100)."""
    res = run(bank_values("5000000000") + [Value("issue.face_value", D("2"))])
    assert res.one("application_shares", price=UPPER).value == D("5000000000") / D("700")
    assert res.one("application_pct_post_issue", price=UPPER).value == D("5000000000") / D("700") / D("57282100")
    assert res.one("max_application_shares_lot", price=UPPER).value == D("7142856")      # 340,136 lots of 21
    assert res.one("max_application_shares_lot", price=LOWER).value == D("7518777")
    for times in ("25", "50", "75", "100"):
        amount = res.one(f"allotment_amount_{times}x")
        assert amount.value == D("5000000000") / D(times) and amount.price_basis == NONE
        assert res.one(f"allotment_shares_{times}x", price=UPPER).value == amount.value / D("700")
        assert res.one(f"allotment_pct_post_{times}x", price=UPPER).value == amount.value / D("700") / D("57282100")
    assert res.one("allotment_shares_lot_25x", price=UPPER).value == D("285705")          # 285,714.29 rounded to lots
    assert res.one("allotment_fv_25x", price=UPPER).value == D("571410")
    assert res.one("bank_holding_post_allotment", price=UPPER).value == D("285705") / D("57282100")
    assert res.one("stop_loss_per_share", price=UPPER).value == D("35.00")                 # 5% of 700
    assert res.one("max_holding_shares").value == D("572821")                              # 1% of post-issue, down
    assert res.one("max_holding_fv_amount").value == D("1145642")
    assert res.one("statutory_cap_issuer_fv").value == D("34369260.0")                     # 30% of post-issue capital


def test_full_book_is_the_net_offer_less_the_maximum_anchor_portion():
    res = run(tonbo() + SPLIT + RESERVED + [Value("issue.employee_discount", D("65"))])
    book = res.one("full_book_size", price=UPPER)
    assert book.value == D("5958422540.0")             # (852.09 cr - 14,000 x 635) x (1 - 50% x 60%) = 595.84 cr
    assert "anchor portion at its maximum" in book.note


def test_days_money_blocked_from_bid_close_to_refunds():
    res = run([Value("issue.bid_close", "2026-10-19"), Value("issue.refund_date", "2026-10-22")])
    assert res.one("days_money_blocked").value == D("3")
    bad = run([Value("issue.bid_close", "2026-10-23"), Value("issue.refund_date", "2026-10-22")])
    assert bad.one("days_money_blocked").status == MS.CONFLICT_IN_INPUT


def load_commitments():
    import csv
    rows = csv.DictReader((REPO / "data" / "simulated" / "pending_commitments.csv").open(encoding="utf-8"))
    return [SimpleNamespace(issuer=r["issuer"], group_name=r["group"] or None, industry=r["industry"],
                            amount=D(r["amount_inr"]), status=r["status"], as_of=datetime.fromisoformat(r["as_of"]))
            for r in rows]


def test_pending_commitments_exclude_released_and_later_approvals():
    commitments = load_commitments()
    as_of = datetime.fromisoformat("2026-10-14T09:00:00+05:30")
    snap = datetime.fromisoformat("2026-09-30T00:00:00+05:30").date()
    total = pending_commitments_total
    assert total(commitments, industry="Defence and Aerospace", snapshot_as_on=snap, as_of=as_of) == D("100000000")
    assert total(commitments, industry="Banking and Financial Services", snapshot_as_on=snap, as_of=as_of) == 0
    assert total(commitments, group="Northbridge Group", snapshot_as_on=snap, as_of=as_of) == D("80000000")
    early = datetime.fromisoformat("2026-10-13T09:00:00+05:30")             # point-in-time: SIM-PC-001 not yet approved
    assert total(commitments, industry="Defence and Aerospace", snapshot_as_on=snap, as_of=early) == 0
    with pytest.raises(ValueError):
        total(commitments, industry="x", group="y", snapshot_as_on=snap, as_of=as_of)


def test_headroom_for_the_simulated_defence_demo():
    # R6 demo (data/simulated/README.md): limit 50 cr, utilisation 18 cr, pending 10 cr -> 22 cr before testing
    assert headroom(D("500000000"), D("180000000"), D("100000000"), D("0")) == D("220000000")
    assert headroom(D("500000000"), D("180000000"), D("100000000"), D("150000000")) == D("70000000")
    assert headroom(D("500000000"), D("180000000"), D("100000000"), D("250000000")) == D("-30000000")


# --- printed or derived (catalogue printed|metric.<derived>; approved 13 Dec 2026) -----------------------------
def _without(values, *keys):
    return [v for v in values if v.key.removeprefix("financial.") not in keys]


def _components(current="30", non_current="20", period=None):
    period = period or as_at(FY26)
    return [fin("current_borrowings", period, current), fin("non_current_borrowings", period, non_current)]


def test_total_borrowings_derived_where_not_printed_and_cited_to_its_components():
    res = run(_without(financials(), "total_borrowings") + _components())
    derived = res.one("total_borrowings_derived", basis=C, period=as_at(FY26).label)
    assert derived.value == D("50") and derived.note is None and derived.input_args == ("current", "non_current")
    assert [v.key for v in derived.inputs] == ["financial.current_borrowings", "financial.non_current_borrowings"]
    de = res.one("debt_to_equity", basis=C)
    assert de.value == D("0.5") and "metric.total_borrowings_derived" in [v.key for v in de.inputs]
    assert res.one("roce_computed", basis=C, period="FY26").value == D("0.2")
    spec = load_registry()["total_borrowings_derived"]
    assert spec.note == "derived: sum of printed components" and spec.excel == "={current}+{non_current}"


def test_printed_total_wins_when_it_agrees_and_a_disagreement_is_a_conflict_never_picked():
    agree = run(financials() + _components("30", "20.004"))                      # rounding of printed components
    de = agree.one("debt_to_equity", basis=C)
    assert de.value == D("0.5") and "financial.total_borrowings" in [v.key for v in de.inputs]
    differ = run(financials() + _components("30", "25"))
    bad = differ.one("debt_to_equity", basis=C)
    assert bad.status == MS.CONFLICT_IN_INPUT and bad.value is None
    assert bad.note.startswith("printed and derived differ: financial.total_borrowings 50 against "
                               "metric.total_borrowings_derived 55")
    assert differ.one("roce_computed", basis=C, period="FY26").status == MS.CONFLICT_IN_INPUT


def test_pat_attributable_equals_pat_only_on_the_wholly_owned_statement():
    base = _without(financials(), "pat_attributable_to_owners")
    assert run(base).one("roe_computed", basis=C, period="FY26").status == MS.UNSUPPORTED      # stays missing
    no = run(base + [Value("issuer.subsidiaries_wholly_owned", "no")])
    assert no.one("pat_attributable_derived", basis=C, period="FY26").status == MS.UNSUPPORTED
    yes = run(base + [Value("issuer.subsidiaries_wholly_owned", "yes")])
    assert yes.one("pat_attributable_derived", basis=C, period="FY26").value == D("18")
    assert yes.one("roe_computed", basis=C, period="FY26").value == D("0.18")
    # or the balance sheet at the year's end shows no other holders: total equity is share capital and other equity
    def equity(capital, other, total):
        return [fin(k, as_at(FY26), v) for k, v in
                (("equity_share_capital", capital), ("other_equity", other), ("total_equity", total))]

    bare = [v for v in base if v.key not in ("financial.equity_share_capital", "financial.other_equity",
                                             "financial.total_equity")]
    shown = run(bare + equity("10", "90", "100"))
    assert shown.one("pat_attributable_derived", basis=C, period="FY26").value == D("18")
    others = run(bare + equity("10", "85", "100"))                     # 5 belongs to somebody else
    assert others.one("pat_attributable_derived", basis=C, period="FY26").status == MS.UNSUPPORTED
    printed = run(financials() + [Value("issuer.subsidiaries_wholly_owned", "yes")])
    assert printed.one("roe_computed", basis=C, period="FY26").status == MS.CONFLICT_IN_INPUT  # 17 printed, PAT 18: a conflict


def test_not_applicable_by_rule_on_the_printed_field_is_never_overridden_by_the_derived_value():
    values = _without(financials(), "total_borrowings") + _components() + [
        Value("financial.total_borrowings", None, basis=C, period=as_at(FY26), not_applicable=True)]
    assert run(values).one("debt_to_equity", basis=C).status == MS.UNSUPPORTED


def test_registry_alternatives_are_a_printed_field_then_derived_metrics():
    good = {"key": "debt_to_equity", "formula": "f", "excel": "={borrowings}/{net_worth}", "unit": "x",
            "period": "each", "inputs": {"borrowings": "financial.a|metric.debt_to_equity", "net_worth": "financial.n"}}
    with pytest.raises(RegistryError, match="alternatives"):
        build_registry({"metrics": [{**good, "inputs": {"borrowings": "financial.a|financial.b",
                                                        "net_worth": "financial.n"}}]}, require_all=False)
    with pytest.raises(RegistryError, match="alternatives"):
        build_registry({"metrics": [{**good, "inputs": {"borrowings": "metric.x|financial.b",
                                                        "net_worth": "financial.n"}}]}, require_all=False)
    spec = load_registry()["debt_to_equity"]
    assert spec.input_groups[0] == ("financial.total_borrowings", "metric.total_borrowings_derived")
    assert "metric.total_borrowings_derived" in spec.input_keys


def test_peer_median_pe_is_its_own_metric_and_both_peer_notes_flag_a_standalone_peer():
    def peer(name, pe, basis="Consolidated"):
        return {"name": name, "basis": basis, "pe": pe}

    peers = [peer("Paras", "117.74"), peer("Data Patterns", "87.29", "Standalone"), peer("Astra", "83.92"),
             peer("Zen", "73.44"), peer("BEL", "45.70"), peer("Loss Co", None)]
    res = run([Value("valuation.peers", peers)])
    median = res.one("peer_median_pe")
    assert median.value == D("83.92") and median.unit == "x"
    assert median.note == ("Peer median P/E over 5 peers; excluded as NM: Loss Co; reported on a standalone basis "
                           "(the others consolidated): Data Patterns")
    spec = load_registry()["peer_median_pe"]
    assert spec.excel == '=IFERROR(MEDIAN({peers.pe}),"NM")'
    premium = run(tonbo() + [Value("valuation.peers", peers)]).find("pe_premium_to_peer_median")
    assert premium and all("standalone basis (the others consolidated): Data Patterns" in r.note for r in premium)


def test_promoter_pre_pct_is_cross_checked_against_the_shares_and_the_printed_value_is_kept():
    """Decision 14 Dec 2026 (reverses 13 Dec): the computed 10,642,300 / 57,282,100 = 18.58% is the value
    (promoter_pre_pct); the printed 18.57% (sum of rounded row percentages) is checked, within rounding."""
    from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT

    base = [Value("shareholding.promoter_pre_shares", D("10642300")), Value("shareholding.pre_issue_shares",
                                                                              D("57282100"))]
    res = run(base + [Value("shareholding.promoter_pre_pct", D("0.1857"))])
    check = res.one("promoter_pre_pct_computed")
    assert check.value == D("10642300") / D("57282100") and check.status == MS.NONE
    assert check.note == "cross-check of the printed value: within rounding of summed percentages"
    off = run(base + [Value("shareholding.promoter_pre_pct", D("0.1830"))]).one("promoter_pre_pct_computed")
    assert off.value is None and off.status == MS.CONFLICT_IN_INPUT and off.note.startswith(DERIVED_CONFLICT)
    assert "0.1830" in off.note and "0.1858" in off.note
    assert run(base).one("promoter_pre_pct_computed").status == MS.UNSUPPORTED        # nothing printed to check
    spec = load_registry()["promoter_pre_pct_computed"]
    assert spec.unit == "ratio" and spec.excel == ('=IF({total}>0,IF(ABS({held}/{total}-{printed})<={tolerance},'
                                                   '{held}/{total},"Conflict"),"NM")')


SPLIT = [Value("issue.qib_pct", D("0.50")), Value("issue.nib_pct", D("0.15")), Value("issue.retail_pct", D("0.35"))]
RESERVED = [Value("issue.employee_reservation_shares", D("14000")),
            Value("issue.shareholder_reservation_shares", None, not_applicable=True)]          # none for shareholders


def test_qib_portion_max_is_the_net_offer_less_the_retail_and_non_institutional_portions():
    """No document prints the QIB share count; the ad and the RHP print 'not more than 50% of the Net Offer' and
    the minimum portions. As the bank's working: retail and non-institutional rounded up, QIB the remainder."""
    base = tonbo() + SPLIT + RESERVED + [Value("anchor.total_shares", D("3648013"))]
    res = run(base)
    qib = res.one("qib_portion_max")
    assert qib.value == D("6080022")             # 12,160,046 - 4,256,017 - 1,824,007 (a plain 50% floor is 6,080,023)
    assert qib.input_args == ("ofs", "fresh", "employee", "shareholder", "retail_pct", "nib_pct")
    share = res.one("anchor_share_of_qib")
    assert "metric.qib_portion_max" in [v.key for v in share.inputs]
    assert abs(share.value - D("0.6")) < D("0.000001")
    odd = run([v for v in base if v.key != "issue.ofs_shares"] + [Value("issue.ofs_shares", D("12174047"))])
    assert odd.one("qib_portion_max").value == D("6080022")                              # the extra share: QIB
    unread = run([v for v in base if v.key not in ("issue.type", "issue.fresh_issue_amount")]
                 + [Value("issue.type", "both")])
    assert {r.status for r in unread.find("qib_portion_max")} == {MS.UNSUPPORTED}        # needs the fresh shares
    unknown = run([v for v in base if v.key != "issue.shareholder_reservation_shares"])
    assert unknown.one("qib_portion_max").status == MS.UNSUPPORTED                       # what is set aside: unknown
    printed = run(base + [Value("issue.qib_portion_shares", D("6080022"))])               # printed wins, agrees
    assert "issue.qib_portion_shares" in [v.key for v in printed.one("anchor_share_of_qib").inputs]
    spec = load_registry()["qib_portion_max"]
    assert spec.excel.startswith("=(N({ofs})+{fresh}-N({employee})-N({shareholder}))-ROUNDUP(")


def test_category_split_leaves_out_what_is_reserved_for_employees_and_shareholders():
    """A listed parent's issue: a fresh issue in shares, both reservations stated as amounts (synthetic figures)."""
    res = run([Value("issue.type", "fresh"), Value("issue.ofs_shares", None, not_applicable=True),
               Value("issue.fresh_issue_shares", D("10000000")), Value("issue.fresh_issue_amount", None),
               Value("issue.price_band_lower", D("90")), Value("issue.price_band_upper", D("100")),
               Value("issue.employee_reservation_amount", D("9000000")), Value("issue.employee_discount", D("10")),
               Value("issue.employee_reservation_shares", None), Value("issue.shareholder_reservation_shares", None),
               Value("issue.shareholder_reservation_amount", D("90000000")), *SPLIT])
    assert res.one("employee_reservation_shares_derived", price=UPPER).value == D("100000")          # 90 lakh / (100 - 10)
    assert res.one("shareholder_reservation_shares_derived", price=UPPER).value == D("900000")
    assert res.one("retail_portion_shares", price=UPPER).value == D("3150000")                       # 35% of 90 lakh shares
    assert res.one("qib_portion_max", price=UPPER).value == D("4500000")
    assert res.one("full_book_size", price=UPPER).value == (D("999000000") - D("9000000") - D("90000000")) * D("0.7")


def test_category_split_follows_the_bank_working():
    res = run(tonbo() + SPLIT + RESERVED)
    assert res.one("retail_portion_shares").value == D("4256017")       # 35% of 12,160,046 = 4,256,016.1, up
    assert res.one("nib_portion_shares").value == D("1824007")          # 15%: 1,824,006.9, up
    assert res.one("nib1_shares").value == D("608002")                  # one-third, down
    assert res.one("nib2_shares").value == D("1216005")                 # the remainder


def test_gmp_premium_is_a_reviewer_input_with_the_non_reliance_caveat():
    res = run(tonbo() + [Value("valuation.gmp_per_share", D("70"))])          # synthetic GMP
    gmp = res.one("gmp_premium_pct", price=UPPER)
    assert gmp.value == D("0.1") and "not relied upon" in gmp.note
    assert not [m for m in run(tonbo()).find("gmp_premium_pct") if m.value is not None]   # never without the input


BANK_PARAMS = {"direct_cme_pct": D("0.20"), "total_cme_pct": D("0.40"), "single_ipo_pct": D("0.10"),
               "mainboard_ipo_pct": D("0.15"), "sme_ipo_pct": D("0.015"), "single_borrower_pct": D("0.10"),
               "group_borrower_pct": D("0.15")}                    # synthetic, like the bank's overlay supplies


def bank_figures():
    """Synthetic bank figures (crore x 1e7): capital and reserves 10,000; net worth 9,000; capital funds 12,000;
    portfolio exposure 1,500 (of which main-board IPOs 1,200, SME 0); reported CME 600 = 6.50% of net worth."""
    cr = D("10000000")
    return [Value("bank.paid_up_capital_reserves", 10000 * cr), Value("bank.net_worth", 9000 * cr),
            Value("bank.capital_funds", 12000 * cr), Value("bank.cme_portfolio_tentative", 1500 * cr),
            Value("bank.cme_mainboard_ipo", 1200 * cr), Value("bank.cme_sme_ipo", D("0")),
            Value("bank.cme_reported", 600 * cr), Value("bank.cme_reported_pct_net_worth", D("0.065"))]


def test_bank_limits_take_their_percentages_from_the_policy_and_their_bases_from_the_bank_figures():
    cr = D("10000000")
    res = compute(tonbo() + bank_figures(), params={**PARAMS, **BANK_PARAMS})
    got = {k: res.one(k).value / cr for k in (
        "bank_limit_direct_cme", "bank_available_direct_cme", "bank_limit_total_cme", "bank_available_total_cme",
        "bank_limit_single_ipo", "bank_limit_mainboard_ipo", "bank_available_mainboard_ipo", "bank_limit_sme_ipo",
        "bank_available_sme_ipo", "bank_limit_single_borrower", "bank_limit_group_borrower")}
    assert got == {"bank_limit_direct_cme": 2000, "bank_available_direct_cme": 500, "bank_limit_total_cme": 4000,
                   "bank_available_total_cme": 3400, "bank_limit_single_ipo": 900, "bank_limit_mainboard_ipo": 1350,
                   "bank_available_mainboard_ipo": 150, "bank_limit_sme_ipo": 135, "bank_available_sme_ipo": 135,
                   "bank_limit_single_borrower": 1200, "bank_limit_group_borrower": 1800}
    implied = res.one("bank_net_worth_implied")
    assert (implied.value / cr).quantize(D("0.01")) == D("9230.77")       # 600 / 6.5%, the deck's own ratio
    assert [v.key for v in res.one("bank_available_direct_cme").inputs] == ["metric.bank_limit_direct_cme",
                                                                            "bank.cme_portfolio_tentative"]


def test_a_bank_limit_without_its_percentage_in_the_policy_is_unsupported_never_guessed():
    res = compute(tonbo() + bank_figures(), params=PARAMS)               # the committed rules carry no bank limits
    lim = res.one("bank_limit_direct_cme")
    assert lim.value is None and lim.status == MS.UNSUPPORTED and "direct_cme_pct" in lim.note
    assert res.one("bank_available_direct_cme").value is None
    assert res.one("stop_loss_trigger_price", price=UPPER).value == D("665.00")     # the rest is unaffected
