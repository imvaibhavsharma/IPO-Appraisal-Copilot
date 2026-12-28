"""Seven accounting consistency checks (design §7.3), per reporting basis and period.

Statement figures below are illustrative and internally consistent, not Tonbo's restated statements, except FY26
consolidated PAT (₹508.80 million, RHP printed page 89) and the pre-issue share count (5,72,82,100, page 106).
Tables are in ₹ million to two decimals, so the rounding unit is ₹10,000.
"""

from decimal import Decimal

import pytest

from app.core.errors import MixedBasisError
from app.models.enums import ExceptionType, ReportingBasis, Severity
from app.pipeline.s5_validate.accounting_checks import accounting_exceptions, fields_to_lower, run_accounting_checks
from app.pipeline.s5_validate.normalise import fiscal_year, parse_period
from app.pipeline.s5_validate.sanity_checks import CheckStatus
from app.pipeline.s6_calculate.engine import Value

CONS, STAND = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE
FY26 = fiscal_year(2026)
FY26_END = parse_period("31-Mar-2026", statement="stock")
UNIT = Decimal("10000")


def mn(s: str) -> Decimal:
    return Decimal(s) * Decimal("1000000")


def v(key: str, value, period=FY26, basis=CONS, **kw) -> Value:
    return Value(f"financial.{key}", value, basis, period, ref=(f"{basis.value[:4]}-{key}", 1), **kw)


def statement(basis=CONS, **overrides) -> list[Value]:
    flow = {
        "total_income": mn("3700.00"), "total_expenses": mn("3020.40"), "exceptional_items": mn("10.00"),
        "pbt": mn("669.60"), "total_tax_expense": mn("160.80"), "pat": mn("508.80"),
        "pat_attributable_to_owners": mn("508.80"), "weighted_average_shares_basic": Decimal("57282100"),
        "basic_eps": Decimal("8.88"),
        "cash_opening": mn("410.25"), "net_cash_flow": mn("-95.10"), "cash_fx_difference": mn("0.35"),
        "cash_closing": mn("315.50"), "revenue_from_operations": mn("3626.48"),
        "segment_revenue.defence": mn("3000.00"), "segment_revenue.commercial": mn("626.48"),
    }
    stock = {"total_assets": mn("6100.00"), "total_equity": mn("4200.25"), "total_liabilities": mn("1899.75")}
    flow.update({k: x for k, x in overrides.items() if k in flow or k.startswith("segment_revenue.")})
    stock.update({k: x for k, x in overrides.items() if k in stock})
    return ([v(k, x, basis=basis) for k, x in flow.items() if x is not None]
            + [v(k, x, FY26_END, basis) for k, x in stock.items() if x is not None])


def by_id(results):
    return {(r.check_id, r.basis, r.period): r for r in results}


def status(results, check_id, basis=CONS):
    [r] = [r for r in results if r.check_id == check_id and r.basis == basis]
    return r.status


def test_consistent_statement_passes_all_six_statement_checks():
    results = run_accounting_checks(statement(), rounding_unit=UNIT)
    assert {r.check_id: r.status for r in results} == {
        "balance_sheet": CheckStatus.PASS,
        "income_to_pbt": CheckStatus.PASS,
        "pbt_to_pat": CheckStatus.PASS,
        "eps": CheckStatus.PASS,
        "cash_roll_forward": CheckStatus.PASS,
        "segment_revenue": CheckStatus.PASS,
    }
    assert accounting_exceptions(results) == []
    assert {r.period for r in results} == {"FY26", "As at 31-Mar-2026"}


def test_planted_mismatch_raises_exception_and_never_fixes_the_value():
    planted = statement(pat=mn("580.80"))                       # 508.80 misread as 580.80
    results = run_accounting_checks(planted, rounding_unit=UNIT)
    assert status(results, "pbt_to_pat") == CheckStatus.FAIL
    [exc] = [e for e in accounting_exceptions(results) if "PBT" in e["description"]]
    assert exc["type"] == ExceptionType.ACCOUNTING_CHECK_FAILED
    assert exc["severity"] == Severity.HIGH and exc["blocking"] is True
    assert {r["record_id"] for r in exc["linked_records"]} == {"Cons-pbt", "Cons-total_tax_expense", "Cons-pat"}
    assert "Consolidated" in exc["description"] and "FY26" in exc["description"]
    assert next(x for x in planted if x.key == "financial.pat").value == mn("580.80")    # untouched


def test_failed_check_names_every_field_involved_for_the_confidence_drop():
    results = run_accounting_checks(statement(total_assets=mn("6200.00")), rounding_unit=UNIT)
    [bs] = [r for r in results if r.check_id == "balance_sheet"]
    assert bs.status == CheckStatus.FAIL
    assert bs.fields == ("financial.total_assets", "financial.total_equity", "financial.total_liabilities")
    assert bs.observed["difference"] == "100000000.00"


def test_tolerance_scales_with_the_number_of_items():
    # three items: tolerance 3 x ₹5,000 = ₹15,000
    within = run_accounting_checks(statement(total_assets=mn("6100.01")), rounding_unit=UNIT)
    assert status(within, "balance_sheet") == CheckStatus.PASS
    beyond = run_accounting_checks(statement(total_assets=mn("6100.02")), rounding_unit=UNIT)
    assert status(beyond, "balance_sheet") == CheckStatus.FAIL
    [bs] = [r for r in beyond if r.check_id == "balance_sheet"]
    assert bs.observed["tolerance"] == "15000"


def test_exceptional_items_are_deducted_as_schedule_iii_prints_them():
    # Schedule III: PBT (VII) = profit before exceptional items (V) - exceptional items (VI). Tonbo FY25 prints
    # 1,000.41 - 7.76 = 992.65; adding the line instead is off by twice its amount.
    assert status(run_accounting_checks(statement(), rounding_unit=UNIT), "income_to_pbt") == CheckStatus.PASS
    added = run_accounting_checks(statement(pbt=mn("689.60")), rounding_unit=UNIT)          # 3700 - 3020.40 + 10
    assert status(added, "income_to_pbt") == CheckStatus.FAIL
    gain = run_accounting_checks(statement(exceptional_items=mn("-10.00"), pbt=mn("689.60"), pat=mn("528.80"),
                                           pat_attributable_to_owners=mn("528.80"), basic_eps=Decimal("9.23")),
                                 rounding_unit=UNIT)                                       # a gain printed (10.00)
    assert status(gain, "income_to_pbt") == CheckStatus.PASS


EXC_REF = "Cons-exceptional_items"               # the record ID v() gives the consolidated exceptional line


def pbt_check(label: str | None, exceptional: str, pbt: str):
    """Check 2 alone on 3700.00 income and 3020.40 expenses (profit before exceptional items 679.60)."""
    values = statement(exceptional_items=mn(exceptional), pbt=mn(pbt))
    labels = {EXC_REF: label} if label is not None else None
    [r] = [r for r in run_accounting_checks(values, rounding_unit=UNIT, labels=labels) if r.check_id == "income_to_pbt"]
    return r


@pytest.mark.parametrize("label", ["Exceptional items", "Exceptional items (refer note 34)", "Exceptional expense",
                                   "Exceptional (gain)/loss", "Exceptional items ((income)/expense)", None])
def test_a_charge_label_deducts_the_line_positive_or_negative(label):
    # positive: a charge, deducted (Tonbo FY25: 1,000.41 - 7.76 = 992.65)
    assert pbt_check(label, "10.00", "669.60").status == CheckStatus.PASS
    # negative: a gain printed in brackets under the same label, deducting it adds it back
    assert pbt_check(label, "-10.00", "689.60").status == CheckStatus.PASS


@pytest.mark.parametrize("label", ["Exceptional income", "Exceptional gain/(loss)",
                                   "Exceptional items - income/(expense)", "Exceptional items (Income/(Expense))"])
def test_a_gain_label_adds_the_line_positive_or_negative(label):
    assert pbt_check(label, "10.00", "689.60").status == CheckStatus.PASS        # a gain, added
    assert pbt_check(label, "-10.00", "669.60").status == CheckStatus.PASS       # a loss printed (10.00)


def test_a_gain_printed_as_plain_exceptional_items_is_told_by_the_totals():
    # Supreet Chemicals, 3 months to 30 Jun 2026: before exceptional items 205.35, exceptional items 137.10, PBT 342.45
    r = pbt_check("Exceptional items", "10.00", "689.60")
    assert r.status == CheckStatus.PASS and "are a gain, by the statement's own totals" in r.reason
    r = pbt_check("Exceptional items", "-10.00", "669.60")                       # a charge printed (10.00)
    assert r.status == CheckStatus.PASS


@pytest.mark.parametrize("label,exceptional,wrong_pbt", [
    ("Exceptional expense", "10.00", "689.60"),        # the charge added instead of deducted: off by twice it
    ("Exceptional (gain)/loss", "-10.00", "669.60"),   # a bracketed gain deducted again
    ("Exceptional income", "10.00", "669.60"),         # the gain deducted instead of added
    ("Exceptional items", "10.00", "668.60"),          # a misread PBT (669.60 read as 668.60)
    ("Exceptional items", "10.00", "688.60"),          # a misread PBT whichever side the line is on
])
def test_a_planted_mismatch_still_fails_whatever_the_label(label, exceptional, wrong_pbt):
    r = pbt_check(label, exceptional, wrong_pbt)
    assert r.status == CheckStatus.FAIL
    assert EXC_REF in {ref for ref, _ in r.refs}       # the exceptional line is among the fields lowered


def test_a_label_naming_both_sides_is_not_checked():
    r = pbt_check("Exceptional income and expense", "10.00", "669.60")
    assert r.status == CheckStatus.NOT_CHECKED and "does not say whether a positive figure" in r.reason


def test_totals_the_balance_sheet_does_not_print_come_from_its_own_lines():
    lines = {"equity_share_capital": "114.56", "other_equity": "4000.69", "non_controlling_interests": "85.00",
             "total_non_current_liabilities": "899.75", "total_current_liabilities": "1000.00"}
    printed = statement(total_equity=None, total_liabilities=None)

    def check(**changed):
        parts = [v(k, mn(x), FY26_END) for k, x in {**lines, **changed}.items() if x]
        [r] = [r for r in run_accounting_checks(printed + parts, rounding_unit=UNIT) if r.check_id == "balance_sheet"]
        return r

    r = check()
    assert r.status == CheckStatus.PASS and "total equity and total liabilities not printed, taken as the sum" in r.reason
    assert "financial.non_controlling_interests" in r.fields
    r = check(non_controlling_interests=None)                     # a line may not have been read: no failure to report
    assert r.status == CheckStatus.NOT_CHECKED and "do not make up the whole" in r.reason
    assert check(total_current_liabilities=None).status == CheckStatus.NOT_CHECKED


ASSOCIATES, TAX = "Cons-share_of_associates", "Cons-total_tax_expense"


@pytest.mark.parametrize("label, share, pbt, status, said", [
    ("Share of profit of associates", "5.00", "674.60", CheckStatus.PASS, ""),
    ("Share of loss of associates", "5.00", "664.60", CheckStatus.PASS, ""),                    # a loss printed unsigned
    ("Share of profit/(loss) of associates", "-5.00", "664.60", CheckStatus.PASS, ""),
    ("Share of profit of associates", "5.00", "669.60", CheckStatus.PASS, "is printed after tax"),
    ("Share of associates", "5.00", "664.60", CheckStatus.PASS, "is a loss"),
    ("Share of profit of associates", "5.00", "670.60", CheckStatus.FAIL, "differs from")])
def test_the_share_of_associates_wherever_the_statement_prints_it(label, share, pbt, status, said):
    values = statement(pbt=mn(pbt)) + [v("share_of_associates", mn(share))]
    [r] = [r for r in run_accounting_checks(values, rounding_unit=UNIT, labels={ASSOCIATES: label})
           if r.check_id == "income_to_pbt"]
    assert r.status == status and said in r.reason


@pytest.mark.parametrize("label, tax, extra, pat, status, said", [
    ("Total tax expense", "160.80", {}, "508.80", CheckStatus.PASS, "PBT - tax"),
    ("Total tax expense", "-20.00", {}, "689.60", CheckStatus.PASS, "PBT - tax"),                              # a credit
    ("Income tax (expense)/credit", "-160.80", {}, "508.80", CheckStatus.PASS, "PBT + tax credit"),
    ("Total tax expense", "-160.80", {}, "508.80", CheckStatus.PASS, "printed as a deduction"),
    ("Total tax expense", "160.80", {"share_of_associates": "4.00"}, "512.80", CheckStatus.PASS, "share of associates"),
    ("Total tax expense", "160.80", {"profit_discontinued_operations": "-8.80"}, "500.00", CheckStatus.PASS,
     "discontinued operations"),
    ("Total tax expense", "160.80", {"profit_discontinued_operations": "-8.80"}, "508.00", CheckStatus.FAIL, "differs"),
    ("Total tax expense", "160.80", {}, "580.80", CheckStatus.FAIL, "differs")])                       # digits transposed
def test_tax_as_the_statement_prints_it(label, tax, extra, pat, status, said):
    values = statement(total_tax_expense=mn(tax), pat=mn(pat)) + [v(k, mn(x)) for k, x in extra.items()]
    [r] = [r for r in run_accounting_checks(values, rounding_unit=UNIT, labels={TAX: label}) if r.check_id == "pbt_to_pat"]
    assert r.status == status and said in r.reason


@pytest.mark.parametrize("closing, acquired, status, said", [
    ("315.50", None, CheckStatus.PASS, ""),
    ("315.15", None, CheckStatus.PASS, "printed after exchange differences"),              # already in the net cash flow
    ("335.50", "20.00", CheckStatus.PASS, ""),
    ("315.50", "20.00", CheckStatus.PASS, "exchange differences"),                          # the cash acquired already is
    ("351.50", None, CheckStatus.FAIL, "differs from"), ("353.50", "20.00", CheckStatus.FAIL, "differs from")])
def test_lines_the_net_cash_flow_already_holds_are_not_counted_twice(closing, acquired, status, said):
    values = statement(cash_closing=mn(closing)) + ([v("cash_acquired", mn(acquired))] if acquired else [])
    [r] = [r for r in run_accounting_checks(values, rounding_unit=UNIT) if r.check_id == "cash_roll_forward"]
    assert r.status == status and said in r.reason


def test_absent_optional_lines_are_taken_as_nil_and_said_so():
    results = run_accounting_checks(statement(exceptional_items=None, pbt=mn("679.60"), pat=mn("518.80"),
                                              pat_attributable_to_owners=mn("518.80"), basic_eps=Decimal("9.06"),
                                              cash_fx_difference=None, cash_closing=mn("315.15")),
                                    rounding_unit=UNIT)
    [r] = [r for r in results if r.check_id == "income_to_pbt"]
    assert r.status == CheckStatus.PASS
    assert "exceptional items not reported, taken as nil" in r.reason
    assert status(results, "cash_roll_forward") == CheckStatus.PASS


def test_eps_decimal_misread_fails():
    results = run_accounting_checks(statement(basic_eps=Decimal("88.8")), rounding_unit=UNIT)
    assert status(results, "eps") == CheckStatus.FAIL


def test_the_whole_profit_stands_in_where_the_owners_share_is_not_printed():
    results = run_accounting_checks(statement(pat_attributable_to_owners=None), rounding_unit=UNIT)
    [r] = [r for r in results if r.check_id == "eps"]
    assert r.status == CheckStatus.PASS and "the whole PAT is taken" in r.reason and "financial.pat" in r.fields
    short = {"pat_attributable_to_owners": None, "basic_eps": Decimal("8.70")}
    [r] = [r for r in run_accounting_checks(statement(**short), rounding_unit=UNIT) if r.check_id == "eps"]
    assert r.status == CheckStatus.NOT_CHECKED and "non-controlling interests" in r.reason       # a part may be theirs
    alone = run_accounting_checks(statement(ReportingBasis.STANDALONE, **short), rounding_unit=UNIT)
    assert status(alone, "eps", ReportingBasis.STANDALONE) == CheckStatus.FAIL                   # nobody else's here
    owners = "pat_attributable_to_owners"
    disputed = [v(owners, mn("508.80"), conflict=True) if x.key.endswith(owners) else x for x in statement()]
    assert status(run_accounting_checks(disputed, rounding_unit=UNIT), "eps") == CheckStatus.NOT_CHECKED


def test_eps_with_non_positive_share_count_fails():
    results = run_accounting_checks(statement(weighted_average_shares_basic=Decimal("0")), rounding_unit=UNIT)
    assert status(results, "eps") == CheckStatus.FAIL


def test_segment_check_not_applicable_without_segments():
    fields = [x for x in statement() if not x.key.startswith("financial.segment_revenue.")]
    results = run_accounting_checks(fields, rounding_unit=UNIT)
    assert status(results, "segment_revenue") == CheckStatus.NOT_APPLICABLE


def test_segment_sum_mismatch_fails():
    results = run_accounting_checks(statement(**{"segment_revenue.commercial": mn("526.48")}), rounding_unit=UNIT)
    assert status(results, "segment_revenue") == CheckStatus.FAIL


def test_missing_or_conflicting_input_is_not_checked():
    fields = [x for x in statement() if x.key != "financial.total_tax_expense"]
    fields = [Value(x.key, x.value, x.basis, x.period, conflict=True, ref=x.ref) if x.key == "financial.total_assets"
              else x for x in fields]
    results = run_accounting_checks(fields, rounding_unit=UNIT)
    assert status(results, "pbt_to_pat") == CheckStatus.NOT_CHECKED
    assert status(results, "balance_sheet") == CheckStatus.NOT_CHECKED
    assert accounting_exceptions(results) == []


def test_each_basis_is_checked_separately_and_never_mixed():
    fields = statement(CONS) + statement(STAND, pat=mn("500.00"))
    results = run_accounting_checks(fields, rounding_unit=UNIT)
    assert status(results, "pbt_to_pat", CONS) == CheckStatus.PASS
    assert status(results, "pbt_to_pat", STAND) == CheckStatus.FAIL
    # standalone without a tax line is Not checked; the consolidated tax line is never borrowed
    stand_no_tax = [x for x in statement(STAND) if x.key != "financial.total_tax_expense"]
    results = run_accounting_checks(statement(CONS) + stand_no_tax, rounding_unit=UNIT)
    assert status(results, "pbt_to_pat", STAND) == CheckStatus.NOT_CHECKED


def test_each_period_is_checked_separately():
    fy25 = fiscal_year(2025)
    fields = statement() + [v("pbt", mn("900.00"), fy25), v("total_tax_expense", mn("200.00"), fy25),
                            v("pat", mn("727.57"), fy25)]
    results = [r for r in run_accounting_checks(fields, rounding_unit=UNIT) if r.check_id == "pbt_to_pat"]
    assert {r.period: r.status for r in results} == {"FY25": CheckStatus.FAIL, "FY26": CheckStatus.PASS}


def test_summary_table_against_restated_statement():
    summary = v("pat", mn("508.80"))
    restated = Value("financial.pat", mn("508.81"), CONS, FY26, ref=("Cons-pat-restated", 1))
    [r] = [r for r in run_accounting_checks([], rounding_unit=UNIT, cross_source=[(summary, restated)])
           if r.check_id == "summary_vs_statement"]
    assert r.status == CheckStatus.PASS                                          # within ₹10,000
    far = Value("financial.pat", mn("508.90"), CONS, FY26, ref=("Cons-pat-restated", 1))
    [r] = run_accounting_checks([], rounding_unit=UNIT, cross_source=[(summary, far)])
    assert r.status == CheckStatus.FAIL
    assert {ref for ref in r.refs} == {("Cons-pat", 1), ("Cons-pat-restated", 1)}


def test_summary_pair_on_different_bases_is_refused():
    other = Value("financial.pat", mn("508.80"), STAND, FY26)
    with pytest.raises(MixedBasisError):
        run_accounting_checks([], rounding_unit=UNIT, cross_source=[(v("pat", mn("508.80")), other)])


def test_rounding_unit_must_be_decimal():
    with pytest.raises(TypeError):
        run_accounting_checks(statement(), rounding_unit=10000.0)


def test_fields_to_lower_maps_each_failed_field_to_its_checks():
    results = run_accounting_checks(statement(pbt=mn("700.00")), rounding_unit=UNIT)
    lowered = fields_to_lower(results)
    assert lowered[("Cons-pbt", 1)] == ["income_to_pbt", "pbt_to_pat"]
    assert ("Cons-total_assets", 1) not in lowered


def test_every_input_key_is_in_the_field_catalogue():
    import re
    from pathlib import Path

    import yaml

    import app.pipeline.s5_validate.accounting_checks as ac
    catalogue = Path(ac.__file__).resolve().parents[2] / "catalogue" / "fields.yaml"
    keys = {f["key"] for f in yaml.safe_load(catalogue.read_text(encoding="utf-8"))["fields"]}
    used = {"financial." + k for k in re.findall(r'F \+ "([a-z_]+)"', Path(ac.__file__).read_text(encoding="utf-8"))}
    assert used and used <= keys
