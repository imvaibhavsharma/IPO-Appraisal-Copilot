"""Policy engine (design §8): loader, rating scale, R1–R7 status rules, limits and headroom, conclusion rule.

Bank figures are the simulated files in data/simulated/ (Simulated data); Tonbo figures are from the RHP.
"""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.core.errors import NormalisationError
from app.models.enums import ReportingBasis, RuleStatus
from app.models.policy_rule import PolicyRule
from app.pipeline.s5_validate.normalise import fiscal_year, parse_period
from app.pipeline.s6_calculate.bank_metrics import params_from_policy, params_from_ruleset
from app.pipeline.s6_calculate.engine import Value, compute
from app.pipeline.s7_policy.conclusion import (
    CONCLUSIONS,
    ELIGIBLE_WITH_CONDITIONS,
    MANUAL_REVIEW,
    NOT_ELIGIBLE,
    UNDER_DEVIATION,
    conclude,
)
from app.pipeline.s7_policy.evaluator import evaluate_rules
from app.pipeline.s7_policy.limits import LimitInput, evaluate_limits
from app.pipeline.s7_policy.loader import OPERATORS, PolicyLoadError, load_rules, parse_rules, to_records
from app.pipeline.s7_policy.rating_scale import at_least, parse_rating

PASS, FAIL, COND, MANUAL = RuleStatus.PASS, RuleStatus.FAIL, RuleStatus.CONDITIONAL, RuleStatus.MANUAL_REVIEW
RULES = load_rules()
CONFIRMED = replace(RULES, policy_version="SIM-0.1-confirmed-for-test")
PARAMS = params_from_policy(yaml.safe_load(
    (Path(__file__).resolve().parents[1] / "app" / "catalogue" / "policy_rules.yaml").read_text(encoding="utf-8")))
AS_OF = date(2026, 10, 14)
FY24, FY25, FY26 = fiscal_year(2024), fiscal_year(2025), fiscal_year(2026)
Q1 = parse_period("three months period ended June 30, 2026")
D = Decimal


def pat(period, value, basis="Consolidated"):
    return Value("financial.pat", D(value), basis=ReportingBasis(basis), period=period)


def case_values(amount_tested="3750000000", rating="CRISIL BBB-/Stable", rating_date=date(2026, 8, 1), **over):
    values = {
        "issue.type": Value("issue.type", "ofs"),
        "issue.fresh_issue_amount": Value("issue.fresh_issue_amount", None, not_applicable=True),
        "issue.ofs_shares": Value("issue.ofs_shares", D("12174046")),
        "issue.price_band_lower": Value("issue.price_band_lower", D("665")),
        "issue.price_band_upper": Value("issue.price_band_upper", D("700")),
        "issue.lot_size": Value("issue.lot_size", D("21")),
        "shareholding.pre_issue_shares": Value("shareholding.pre_issue_shares", D("57282100")),
        "shareholding.promoter_post_shares": Value("shareholding.promoter_post_shares", D("40000000")),
        "bank.existing_holding_shares": Value("bank.existing_holding_shares", D("0")),
        "case.amount_tested": Value("case.amount_tested", D(amount_tested)),
        "bank.industry_utilisation": Value("bank.industry_utilisation", D("180000000")),
        "bank.industry_pending_commitments": Value("bank.industry_pending_commitments", D("100000000")),
        "issuer.credit_rating": Value("issuer.credit_rating", [{"text": rating, "date": rating_date, "term": "long",
                                                                      "instrument": "issuer"}]),
    }
    values.update(over)
    values = [v for v in values.values() if v is not None]
    return values + [pat(FY24, "500"), pat(FY25, "700"), pat(FY26, "520"), pat(Q1, "180")]


def run(values, rules=RULES, **kw):
    metrics = compute(values, params=PARAMS)
    return {r.rule_id: r for r in evaluate_rules(rules, metrics=metrics, fields=values, as_of=AS_OF, **kw)}


# --- loader ---------------------------------------------------------------------------------------------------
GOOD = """
rules_version: "t"
policy_version: "UNCONFIRMED"
rules:
  - {id: R2, description: d, clause: c, input: metric.market_cap_post_issue, operator: gte,
     threshold: {value: "20000000000", unit: INR}, price_band: both, on_missing: manual_review}
"""


CHECKLIST = ["RBI_DEFAULTER", "TRACK_RECORD", "LITIGATION", "DEFAULTS", "LISTING", "CONFLICT_OF_INTEREST"]
ALL_CONFIRMED = [Value(f"checklist.{c.lower()}", "confirmed", ref=(f"chk-{c}", 1)) for c in CHECKLIST]


def test_catalogue_loads_seven_rules_and_the_checklist_with_decimal_thresholds():
    assert [r.id for r in RULES.rules] == [f"R{i}" for i in range(1, 8)] + CHECKLIST
    assert all(RULES[c].operator == "checklist" and RULES[c].evidence for c in CHECKLIST)
    assert RULES["R2"].value == D("20000000000") and RULES["R7"].value == D("0.95")
    assert RULES.confirmed is False and CONFIRMED.confirmed is True
    assert {r.operator for r in RULES.rules} <= OPERATORS


@pytest.mark.parametrize("bad, match", [
    (GOOD.replace("operator: gte", "operator: eval"), "operator"),
    (GOOD.replace("on_missing: manual_review", "on_missing: pass"), "on_missing"),
    (GOOD.replace('value: "20000000000"', "value: 20000000000.0"), "string"),
    (GOOD.replace("price_band: both", "price_band: sometimes"), "price_band"),
    (GOOD.replace("on_missing: manual_review}", "on_missing: manual_review, code: x}"), "unknown"),
    (GOOD.replace('rules_version: "t"', "rules_version: !!python/object/apply:os.system [echo]"), "YAML"),
    (GOOD + GOOD.split("rules:\n")[1], "duplicate"),
])
def test_loader_rejects_unsafe_or_unknown_rules(bad, match):
    with pytest.raises(PolicyLoadError, match=match):
        parse_rules(bad)


CATALOGUE_TEXT = (Path(__file__).resolve().parents[1] / "app" / "catalogue" / "policy_rules.yaml").read_text(
    encoding="utf-8")
OVERLAY = """
policy_version: "BANK-TEST-1"
rules:
  - {id: R3, alternative: {when: "issuer.tech_led == yes", input: financial.pat_last_2_fy,
                           note: "technology-led issuer: two years (test clause)"}}
  - {id: R5, clause: "Test policy clause 9.9, page 3"}
  - {id: X1, description: test limit, clause: "Test clause", input: metric.market_cap_post_issue, operator: gte,
     threshold: {value: "1", unit: INR}, price_band: both, on_missing: manual_review}
boards:
  SME:
    - {id: R4, threshold: {value: "0.3"}}
    - {id: R5, threshold: {value: "0.04"}}
"""


def test_overlay_merges_by_id_and_board_overrides_apply_only_to_that_board():
    main = parse_rules(CATALOGUE_TEXT, OVERLAY, "Mainboard")
    assert main.policy_version == "BANK-TEST-1" and main.rules_version == RULES.rules_version
    assert main["R5"].clause == "Test policy clause 9.9, page 3" and main["R5"].value == RULES["R5"].value
    assert main.rules[-1].id == "X1" and main["R3"].alternative["input"] == "financial.pat_last_2_fy"
    sme = parse_rules(CATALOGUE_TEXT, OVERLAY, "SME")
    assert sme.rules_version == f"{RULES.rules_version}/SME"
    assert (sme["R4"].value, sme["R5"].value) == (D("0.3"), D("0.04"))
    assert sme["R5"].clause == "Test policy clause 9.9, page 3"                  # the overlay, then the board
    assert params_from_ruleset(sme)["holding_limit"] == D("0.04")
    assert params_from_ruleset(main)["holding_limit"] == RULES["R5"].value
    assert parse_rules(CATALOGUE_TEXT).policy_version == RULES.policy_version   # no overlay: the committed file


@pytest.mark.parametrize("overlay, match", [
    ("secret: 1", "unknown keys"),
    ("rules: {R5: x}", "each with an id"),
    ("rules:\n  - {id: R3, alternative: {when: 'issuer.tech_led == yes', input: financial.pat_last_2_fy}}",
     "alternative"),
    ("rules:\n  - {id: R3, alternative: {when: 'eval(1)', input: a, note: b}}", "alternative"),
    ("rules:\n  - {id: R3, years_basis: whichever}", "years_basis"),
    ("bank_limits: {made_up_pct: {value: '0.1', clause: c}}", "unknown bank limit"),
    ("bank_limits: {direct_cme_pct: {value: 0.2, clause: c}}", "quoted decimal"),
    ("bank_limits: {direct_cme_pct: {value: '1.5', clause: c}}", "between 0 and 1"),
    ("bank_limits: {direct_cme_pct: {value: '0.2'}}", "clause"),
])
def test_overlay_is_validated_like_the_committed_rules(overlay, match):
    with pytest.raises(PolicyLoadError, match=match):
        parse_rules(CATALOGUE_TEXT, overlay)


def test_tech_led_alternative_applies_only_on_the_reviewers_recorded_judgement():
    rules = replace(parse_rules(CATALOGUE_TEXT, OVERLAY), policy_version="T")
    two = [v for v in case_values() if not (v.key == "financial.pat" and v.period == FY24)]
    assert run(two, rules=rules)["R3"].status == MANUAL                         # two years, no judgement recorded
    tech = run(two + [Value("issuer.tech_led", "yes", ref=("tl", 1))], rules=rules)["R3"]
    assert tech.status == PASS and tech.status_reason.startswith("technology-led issuer: two years")
    no = run(two + [Value("issuer.tech_led", "no", ref=("tl", 1))], rules=rules)["R3"]
    assert no.status == MANUAL


def test_rules_become_policy_rule_rows():
    rows = to_records(RULES, created_by="system:test")
    assert len(rows) == 13 and all(isinstance(r, PolicyRule) for r in rows)
    r7 = next(r for r in rows if r.rule_id == "R7")
    assert (r7.input_ref, r7.operator, r7.threshold, r7.policy_version) == (
        "metric.stop_loss_trigger_price", "monitoring_condition", {"value": "0.95"}, "UNCONFIRMED")


# --- rating scale ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, grade, outlook, watch, status", [
    ("CRISIL BBB-/Stable", "BBB-", "Stable", False, "active"),
    ("[ICRA]A+ (Positive)", "A+", "Positive", False, "active"),
    ("CARE AA; Rating Watch with Negative Implications", "AA", None, True, "active"),
    ("IND BBB- (Withdrawn)", "BBB-", None, False, "withdrawn"),
    ("ICRA BB+ (Stable); Issuer Not Cooperating", "BB+", "Stable", False, "not cooperating"),
    ("Acuite A/Negative", "A", "Negative", False, "active"),
])
def test_parse_rating(text, grade, outlook, watch, status):
    r = parse_rating(text)
    assert (r.grade, r.outlook, r.watch, r.status) == (grade, outlook, watch, status)


def test_short_term_or_unrecognised_ratings_raise():
    for text in ("CRISIL A1+", "Not rated", ""):
        with pytest.raises(NormalisationError):
            parse_rating(text)
    assert parse_rating("CARE BBB (CE)/Stable").enhanced


def test_ordinal_scale():
    assert at_least("BBB-", "BBB-") and at_least("AAA", "BBB-") and not at_least("BB+", "BBB-")


# --- R1 to R7 -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rating, status", [
    ("CRISIL BBB-/Stable", PASS),
    ("CRISIL BBB-/Negative", COND),
    ("CARE A; Rating Watch with Developing Implications", COND),
    ("ICRA BB+/Stable", FAIL),
    ("IND BBB (Withdrawn)", MANUAL),
    ("ICRA BBB/Stable; Issuer Not Cooperating", MANUAL),
    ("CARE BBB (CE)/Stable", MANUAL),
    ("CRISIL A1+", MANUAL),
])
def test_r1_rating(rating, status):
    assert run(case_values(rating=rating))["R1"].status == status


LONG = {"term": "long", "instrument": "issuer"}


def test_r1_lowest_rating_applies_and_age_and_absence():
    two = Value("issuer.credit_rating", [{"text": "CRISIL A/Stable", "date": date(2026, 8, 1), **LONG},
                                         {"text": "ICRA BBB-/Negative", "date": date(2026, 9, 1), **LONG}])
    assert run(case_values(**{"issuer.credit_rating": two}))["R1"].status == COND
    assert run(case_values(rating_date=date(2025, 6, 1)))["R1"].status == MANUAL
    assert run(case_values(rating_date=None))["R1"].status == MANUAL
    assert run(case_values(**{"issuer.credit_rating": None}))["R1"].status == MANUAL



def tonbo_rating(**over):
    """The RHP's risk factor 49 (PDF page index 74): Crisil long term BBB+/Stable and short term A2 on bank
    facilities, 'as on the date of this RHP' (10 Oct 2026); no rating action date is printed."""
    long_term = {"text": "BBB+/Stable", "agency": "Crisil Ratings Limited", "instrument": "long-term bank facilities",
                 "term": "long", "date": None, "as_on": date(2026, 10, 10), "as_on_source": "RHP date"}
    short_term = {"text": "A2", "agency": "Crisil Ratings Limited", "instrument": "short-term bank facilities",
                  "term": "short", "date": None, "as_on": date(2026, 10, 10)}
    long_term.update(over)
    return Value("issuer.credit_rating", [long_term, short_term])


def test_r1_tonbo_rating_passes_with_agency_instrument_outlook_and_date_basis_in_the_note():
    r = run(case_values(**{"issuer.credit_rating": tonbo_rating()}))["R1"]
    assert r.status == PASS
    for part in ("BBB+ Stable", "Crisil Ratings Limited", "long-term bank facilities",
                 "rating date not printed; stated as current as on 10 Oct 2026 (RHP date)", "A2"):
        assert part in r.status_reason, part
    assert r.actual_value["ratings"] == ["Crisil Ratings Limited BBB+/Stable, long-term bank facilities"]
    assert r.actual_value["not_tested"] == ["Crisil Ratings Limited A2, short-term bank facilities"]


def test_r1_manual_review_when_stale_short_term_only_or_term_or_instrument_unstated():
    stale_as_on = tonbo_rating(as_on=date(2025, 10, 13))            # one year and a day before 14 Oct 2026
    assert run(case_values(**{"issuer.credit_rating": stale_as_on}))["R1"].status == MANUAL
    stale_date = tonbo_rating(date=date(2025, 6, 1))                # the rating date wins over the as-on date
    r = run(case_values(**{"issuer.credit_rating": stale_date}))["R1"]
    assert r.status == MANUAL and "rating dated 01 Jun 2025" in r.status_reason
    assert run(case_values(**{"issuer.credit_rating": tonbo_rating(as_on=date(2026, 10, 15))}))["R1"].status == MANUAL
    short_only = Value("issuer.credit_rating", tonbo_rating().value[1:])
    r = run(case_values(**{"issuer.credit_rating": short_only}))["R1"]
    assert r.status == MANUAL and r.status_reason.startswith("no long-term rating")
    assert run(case_values(**{"issuer.credit_rating": tonbo_rating(term=None)}))["R1"].status == MANUAL
    assert run(case_values(**{"issuer.credit_rating": tonbo_rating(instrument=None)}))["R1"].status == MANUAL
    assert run(case_values(**{"issuer.credit_rating": tonbo_rating(date=None, as_on=None)}))["R1"].status == MANUAL

def test_r2_tonbo_market_cap_passes_at_both_bands():
    r2 = run(case_values())["R2"]
    assert r2.status == PASS
    assert r2.actual_value == {"Lower band": "38092596500", "Upper band": "40097470000"}


def test_r2_conditional_when_only_upper_band_passes_and_fail_at_both():
    # 29,500,000 shares: 1,961.75 cr at 665 and 2,065 cr at 700
    shares = Value("shareholding.pre_issue_shares", D("29500000"))
    assert run(case_values(**{"shareholding.pre_issue_shares": shares}))["R2"].status == COND
    shares = Value("shareholding.pre_issue_shares", D("20000000"))
    assert run(case_values(**{"shareholding.pre_issue_shares": shares}))["R2"].status == FAIL


def test_r3_profit_in_each_of_three_full_years():
    r3 = run(case_values())["R3"]
    assert r3.status == PASS and r3.actual_value == {"FY24": "500", "FY25": "700", "FY26": "520"}
    loss = [v for v in case_values() if not (v.key == "financial.pat" and v.period == FY25)] + [pat(FY25, "-1")]
    assert run(loss)["R3"].status == FAIL
    two_years = [v for v in case_values() if not (v.key == "financial.pat" and v.period == FY24)]
    assert run(two_years)["R3"].status == MANUAL


def test_r3_as_presented_counts_the_year_the_rhp_prints_only_standalone_and_names_the_basis():
    """Tonbo (decision 14 Dec 2026): FY24 restated on a standalone basis only, as presented in the RHP; FY25 and
    FY26 consolidated. R3 (years_basis: as_presented) passes on the three years and says so."""
    values = [v for v in case_values() if not (v.key == "financial.pat" and v.period == FY24)]
    standalone = Value("financial.pat", D("685430000"), basis=ReportingBasis.STANDALONE, period=FY24,
                       ref=("pat-fy24-sa", 1), printed="₹685.43 million",
                       cite="RHP printed page 89 (PDF page index 93), Restated financial information")
    r3 = run(values + [standalone])["R3"]
    assert r3.status == PASS and "FY24 on the Standalone basis, as presented" in r3.status_reason
    assert r3.actual_value == {"FY25": "700", "FY26": "520", "FY24 (Standalone)": "685430000"}
    loss = replace(standalone, value=D("-1"))
    assert run(values + [loss])["R3"].status == FAIL


def test_r3_year_only_on_the_other_basis_is_named_for_the_reviewer_never_combined():
    """With years_basis: primary, a year on the other basis only is shown to the reviewer, never counted."""
    values = [v for v in case_values() if not (v.key == "financial.pat" and v.period == FY24)]
    standalone = Value("financial.pat", D("685430000"), basis=ReportingBasis.STANDALONE, period=FY24,
                       ref=("pat-fy24-sa", 1), printed="₹685.43 million",
                       cite="RHP printed page 89 (PDF page index 93), Restated financial information")
    primary = replace(RULES, rules=tuple(replace(r, years_basis="primary") if r.id == "R3" else r
                                         for r in RULES.rules))
    r3 = run(values + [standalone], rules=primary)["R3"]
    assert r3.status == MANUAL
    # the counted years, then the other-basis year labelled with its basis: shown, never counted
    assert r3.actual_value == {"FY25": "700", "FY26": "520", "FY24 (Standalone)": "685430000"}
    assert "found 2 on the Consolidated basis" in r3.status_reason
    assert ("FY24 reported only on the Standalone basis (above 0 there: FY24 standalone ₹685.43 million, RHP "
            "printed page 89 (PDF page index 93), Restated financial information)") in r3.status_reason
    assert {"kind": "field", "key": "financial.pat", "record_id": "pat-fy24-sa", "version": 1,
            "basis": "Standalone", "counted": False} in r3.inputs_used


def test_r3_stub_loss_is_a_note_and_standalone_difference_is_shown():
    values = [v for v in case_values() if not (v.key == "financial.pat" and v.period == Q1)] + [pat(Q1, "-50")]
    values += [pat(FY24, "10", "Standalone"), pat(FY25, "-5", "Standalone"), pat(FY26, "8", "Standalone")]
    r3 = run(values)["R3"]
    assert r3.status == PASS
    assert "stub" in r3.status_reason.lower() and "standalone basis: fail" in r3.status_reason.lower()


def test_r4_free_float():
    """Free float = offered shares / post-issue shares (policy definition; decision 14 Dec 2026)."""
    r4 = run(case_values())["R4"]
    assert r4.status == PASS                                             # 12,174,046 / 57,282,100 = 21.25%
    small = Value("issue.ofs_shares", D("5000000"))                      # 8.7%
    assert run(case_values(**{"issue.ofs_shares": small}))["R4"].status == FAIL


def test_r4_differs_between_bands_with_a_fresh_issue():
    over = {"issue.type": Value("issue.type", "fresh"),
            "issue.ofs_shares": Value("issue.ofs_shares", None, not_applicable=True),
            "issue.fresh_issue_amount": Value("issue.fresh_issue_amount", D("3800000000")),
            "shareholding.pre_issue_shares": Value("shareholding.pre_issue_shares", D("50000000"))}
    # fresh shares 5.714m at 665 (free float 10.26%), 5.429m at 700 (9.79%)
    r4 = run(case_values(**over))["R4"]
    assert r4.status == COND and set(r4.actual_value) == {"Lower band", "Upper band"}


# The amount tested is the application; R5 and R6 test the expected allotment (application / 25, whole lots)
@pytest.mark.parametrize("amount, status", [("3750000000", PASS), ("9750000000", COND), ("12500000000", FAIL)])
def test_r5_bank_holding_lower_band_is_worst_case(amount, status):
    assert run(case_values(amount_tested=amount))["R5"].status == status


@pytest.mark.parametrize("amount, status", [("3750000000", PASS), ("6250000000", FAIL)])
def test_r6_simulated_defence_demo(amount, status):
    # Simulated data: Defence utilisation 18 cr + pending 10 cr; an expected allotment of 15 cr (375 cr applied at
    # 25x) passes, 25 cr (625 cr applied) fails
    assert run(case_values(amount_tested=amount))["R6"].status == status


def test_r6_without_industry_detail_is_manual_review():
    assert run(case_values(**{"bank.industry_utilisation": None}))["R6"].status == MANUAL


def test_r7_is_always_conditional():
    r7 = run(case_values())["R7"]
    assert r7.status == COND
    assert r7.actual_value == {"Lower band": "631.75", "Upper band": "665.00"}


def test_uncertain_input_is_never_pass_or_fail():
    results = run(case_values(), uncertain_keys=["shareholding.pre_issue_shares", "financial.pat"])
    for rule_id in ("R2", "R3", "R4", "R5"):
        assert results[rule_id].status == MANUAL, rule_id
    conflicted = Value("shareholding.pre_issue_shares", D("57282100"), conflict=True)
    results = run(case_values(**{"shareholding.pre_issue_shares": conflicted}))
    assert {results[r].status for r in ("R2", "R4", "R5")} == {MANUAL}


def test_missing_inputs_give_manual_review_or_conditional_only():
    results = run([pat(FY26, "1")])
    assert {r.status for r in results.values()} <= {MANUAL, COND}
    assert results["R7"].status == COND                                  # on_missing: conditional (never Pass)


def test_results_carry_rule_and_policy_versions():
    r2 = run(case_values())["R2"]
    assert (r2.rules_version, r2.policy_version, r2.policy_clause) == ("0.1.0-draft", "UNCONFIRMED",
                                                                       "Problem statement, Task 4")
    assert r2.threshold == {"operator": "gte", "value": "20000000000", "unit": "INR"}


# --- limits ---------------------------------------------------------------------------------------------------
SNAPSHOT = date(2026, 9, 30)


def simulated_limits():
    """Simulated data: exposure_summary.csv and pending_commitments.csv, Tonbo in Defence and Aerospace."""
    return [
        LimitInput("Issuer limit", "SIM-4.4", D("250000000"), D("0"), D("0")),
        LimitInput("Annual limit", "SIM-4.3", D("5000000000"), D("1800000000"), D("180000000")),
        LimitInput("Industry limit", "SIM-3.6", RULES["R6"].value, D("180000000"), D("100000000")),
        LimitInput("Capital market exposure limit", "SIM-4.2", D("74000000000"), D("29500000000"), D("180000000")),
    ]


def test_limits_headroom_and_binding_limit():
    rows = {r.name: r for r in evaluate_limits(simulated_limits(), D("150000000"), snapshot_as_on=SNAPSHOT,
                                              as_of=datetime(2026, 10, 14, 9, 0))}
    assert rows["Issuer limit"].headroom == D("100000000")
    assert rows["Industry limit"].headroom == D("70000000")
    assert rows["Annual limit"].headroom == D("2870000000")
    assert rows["Capital market exposure limit"].headroom == D("44170000000")
    assert [n for n, r in rows.items() if r.binding] == ["Industry limit"]
    assert {r.status for r in rows.values()} == {COND}                   # exposure data is dated


def test_negative_headroom_fails():
    rows = evaluate_limits(simulated_limits(), D("300000000"), snapshot_as_on=SNAPSHOT, as_of=date(2026, 10, 14))
    status = {r.name: r.status for r in rows}
    assert status["Issuer limit"] == FAIL and status["Industry limit"] == FAIL and status["Annual limit"] == COND


def test_stale_or_future_exposure_snapshot_is_manual_review():
    stale = evaluate_limits(simulated_limits(), D("1"), snapshot_as_on=date(2026, 8, 31), as_of=date(2026, 10, 14))
    assert {r.status for r in stale} == {MANUAL}
    future = evaluate_limits(simulated_limits(), D("1"), snapshot_as_on=date(2026, 10, 20), as_of=date(2026, 10, 14))
    assert {r.status for r in future} == {MANUAL}
    gaps = evaluate_limits([LimitInput("Issuer limit", "SIM-4.4", D("1"), None)], D("1"), snapshot_as_on=SNAPSHOT,
                           as_of=date(2026, 10, 14))
    assert gaps[0].status == MANUAL and gaps[0].headroom is None


# --- conclusion -----------------------------------------------------------------------------------------------
def test_best_possible_conclusion_is_eligible_subject_to_conditions():
    unconfirmed = conclude(list(run(case_values(), rules=CONFIRMED).values()), policy_confirmed=True)
    assert unconfirmed.text == MANUAL_REVIEW and set(CHECKLIST) <= set(unconfirmed.manual_review)
    results = list(run(case_values() + ALL_CONFIRMED, rules=CONFIRMED).values())   # the reviewer's checklist
    c = conclude(results, policy_confirmed=True)
    assert c.text == ELIGIBLE_WITH_CONDITIONS
    assert "R7" in c.conditions


def test_checklist_item_links_its_evidence_and_takes_the_reviewers_recorded_judgement():
    evidence = {"Outstanding litigation": [{"kind": "section", "document_id": "rhp", "page_index": 401}]}
    lit = run(case_values(), evidence=evidence)["LITIGATION"]
    assert lit.status == MANUAL and "1 page(s) in Outstanding litigation" in lit.status_reason
    assert lit.inputs_used == evidence["Outstanding litigation"]
    assert "no pages found" in run(case_values())["LISTING"].status_reason
    met = run(case_values() + [Value("checklist.litigation", "confirmed", ref=("chk", 1))], evidence=evidence)
    assert met["LITIGATION"].status == PASS and met["LITIGATION"].inputs_used[0]["key"] == "checklist.litigation"
    unmet = run(case_values() + [Value("checklist.litigation", "not_met", ref=("chk", 1))])["LITIGATION"]
    assert unmet.status == FAIL
    odd = run(case_values() + [Value("checklist.litigation", "maybe", ref=("chk", 1))])["LITIGATION"]
    assert odd.status == MANUAL and "neither confirmed nor not_met" in odd.status_reason


def test_unconfirmed_policy_caps_at_manual_review():
    c = conclude(list(run(case_values()).values()), policy_confirmed=RULES.confirmed)
    assert c.text == MANUAL_REVIEW and any("unconfirmed" in r for r in c.reasons)


def test_fail_without_and_with_approved_deviation():
    results = list(run(case_values(amount_tested="6250000000"), rules=CONFIRMED).values())
    c = conclude(results, policy_confirmed=True)
    assert c.text == NOT_ELIGIBLE and c.failing == ("R6",)
    deviated = [replace(r, deviation_reference="DEV-1", deviation_approved_by="cro") if r.rule_id == "R6" else r
                for r in results]
    c = conclude(deviated, policy_confirmed=True)
    assert c.text == UNDER_DEVIATION and c.deviations == ("DEV-1",)
    unapproved = [replace(r, deviation_reference="DEV-1") if r.rule_id == "R6" else r for r in results]
    assert conclude(unapproved, policy_confirmed=True).text == NOT_ELIGIBLE


def test_limit_breach_counts_as_fail_and_nothing_is_ever_plain_eligible():
    results = list(run(case_values(), rules=CONFIRMED).values())
    rows = evaluate_limits(simulated_limits(), D("300000000"), snapshot_as_on=SNAPSHOT, as_of=date(2026, 10, 14))
    assert conclude(results + rows, policy_confirmed=True).text == NOT_ELIGIBLE
    no_monitoring = [r for r in results if r.rule_id != "R7"]
    assert conclude(no_monitoring, policy_confirmed=True).text == MANUAL_REVIEW
    assert conclude([], policy_confirmed=True).text == MANUAL_REVIEW
    assert set(CONCLUSIONS) == {NOT_ELIGIBLE, UNDER_DEVIATION, MANUAL_REVIEW, ELIGIBLE_WITH_CONDITIONS}


def test_bank_limit_percentages_come_from_the_overlay_with_clauses_and_reach_the_calculations():
    from app.pipeline.s6_calculate.bank_metrics import params_from_ruleset
    from app.pipeline.s7_policy.confirmation import fingerprint

    over = "bank_limits:\n  direct_cme_pct: {value: '0.2', clause: 'synthetic clause p1'}\n"
    rules = parse_rules(CATALOGUE_TEXT, over)
    assert rules.bank_limit("direct_cme_pct") == (Decimal("0.2"), "synthetic clause p1")
    assert params_from_ruleset(rules)["direct_cme_pct"] == Decimal("0.2")
    assert "direct_cme_pct" not in params_from_ruleset(parse_rules(CATALOGUE_TEXT))   # committed: none
    moved = parse_rules(CATALOGUE_TEXT, over.replace("'0.2'", "'0.25'"))
    assert fingerprint(rules) != fingerprint(moved)                     # a confirmation covers the limits too
