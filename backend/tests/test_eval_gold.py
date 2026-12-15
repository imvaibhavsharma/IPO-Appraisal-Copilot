"""scripts/eval_gold.py: coverage, accuracy and citation coverage per gold value."""

import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.models.enums import Availability, ReportingBasis, ValidationStatus

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("eval_gold", REPO / "scripts" / "eval_gold.py")
eval_gold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_gold)
NA, C = ReportingBasis.NOT_APPLICABLE, ReportingBasis.CONSOLIDATED
GOLD = {"fields": {
    "issue.lot_size": {"expected": "21", "source": {"doc": "price_band_ad_en", "pdf_page_index": 0,
                                                    "bbox": [466.5, 679.7, 479.3, 693.7]}},
    "issue.bid_open": {"expected": "2026-10-15", "source": {"doc": "rhp", "pdf_page_index": 1, "bbox": [1, 1, 5, 5]}},
    "issue.brlms": {"expected": ["A Limited", "B Limited"], "source": {"doc": "rhp", "pdf_page_index": 1,
                                                                       "bbox": [1, 1, 5, 5]}},
    "issue.registrar": {"expected": "KFin", "source": {"doc": "rhp", "pdf_page_index": 1, "bbox": [1, 1, 5, 5]}}},
    "financials": {"basis_by_period": {"FY25": "consolidated"}, "source": {"doc": "rhp", "pdf_page_index": 93},
                   "financial.pat": {"values": {"FY25": {"expected": "727570000", "bbox": [1, 1, 5, 5]}}}}}


def rec(field, value, doc, page, bbox, basis=NA, period=None, status=ValidationStatus.EXTRACTED):
    return SimpleNamespace(field_name=field, reporting_basis=basis, period_label=period, value=value,
                           availability=Availability.AVAILABLE, validation_status=status,
                           source_document_id=doc, page_index=page, bbox=bbox)


def test_scores_value_equality_by_type_and_citation_by_document_page_and_box():
    records = [rec("issue.lot_size", Decimal("21"), "ad", 0, [466.6, 679.7, 479.3, 693.7]),
               rec("issue.bid_open", date(2026, 10, 15), "rhp", 2, [1, 1, 5, 5]),            # wrong page
               rec("issue.brlms", ["B Limited", "A Limited"], "rhp", 1, [1, 1, 5, 5]),        # order ignored
               rec("financial.pat", Decimal("727570000.00"), "rhp", 93, [2, 2, 3, 3], C, "FY25"),
               rec("issue.registrar", None, None, None, None, status=ValidationStatus.CONFLICT)]
    rows = {r.gold.field: r for r in eval_gold.score(records, {"ad": "price_band_ad_en", "rhp": "rhp"}, GOLD)}
    assert rows["issue.lot_size"].cited and rows["financial.pat"].cited and rows["issue.brlms"].correct
    assert rows["issue.bid_open"].correct and not rows["issue.bid_open"].cited
    assert not rows["issue.registrar"].resolved                                    # a Conflict is not resolved
    line = eval_gold.summary(list(rows.values()))
    assert line == ("eval_gold: coverage 4/5 (80%), accuracy 4/5 (80%) (of resolved 4/4 (100%)), "
                    "citation 3/4 (75%)")
    assert "| issue.lot_size |" in eval_gold.markdown(list(rows.values()))


# --- expected-output key: synthetic values only (the real key is Confidential and never committed) ---------------
def metric(name, result, basis=NA, price="None", period=None, inputs=({"kind": "field"},)):
    from app.models.enums import PriceBasis

    return SimpleNamespace(metric=name, result=Decimal(result) if result is not None else None, is_nm=result is None,
                           reporting_basis=basis, price_basis=PriceBasis(price), period_label=period,
                           inputs=list(inputs))


def test_display_rounding_converts_units_and_rounds_as_the_key_says():
    assert eval_gold.shown(Decimal("3626489000"), ["crore", 2, "truncate"]) == "362.64"
    assert eval_gold.shown(Decimal("3626489000"), ["crore", 2, "half_up"]) == "362.65"
    assert eval_gold.shown(Decimal("-177300000"), ["crore", 2, "truncate"]) == "-17.73"
    assert eval_gold.shown(Decimal("0.212527"), ["pct", 2, "half_up"]) == "21.25"
    assert eval_gold.shown(Decimal("339990"), ["lakh", 2, "down"]) == "3.39"
    assert eval_gold.shown(Decimal("21"), ["shares"]) == "21"


def test_expected_key_scores_each_rubric_line_and_never_scores_held_entries():
    key = {"fields": [
               {"field": "issue.lot_size", "expected": "21", "display": ["shares"]},
               {"field": "financial.pat", "basis": "Consolidated", "period": "FY25", "expected": "72.75",
                "display": ["crore", 2, "truncate"]},
               {"field": "issue.brlms", "expected": ["A Capital Limited", "B Ltd"], "match": "names"},
               {"field": "issue.objects", "expected": "x", "status": "excluded"}],
           "calculations": [
               {"metric": "pe", "price_basis": "Upper band", "expected": "50.00", "display": ["x", 2, "half_up"]},
               {"metric": "pe", "price_basis": "Lower band", "expected": "40.00", "display": ["x", 2, "half_up"]},
               {"metric": "new_metric", "expected": "1"},
               {"metric": "pb", "expected": None, "status": "excluded"}],
           "policy": [{"rule": "R2", "expected_status": "Pass", "expected_value": "100.00",
                       "display": ["crore", 2, "half_up"]},
                      {"rule": "R4", "expected_status": "Pass"}],
           "limits": [{"limit": "some_limit", "expected_limit": "9", "status": "to_confirm"}],
           "sections": {"expected_order": ["Executive summary", "Proposal"], "policy_required": ["Key risks"]}}
    fields = [rec("issue.lot_size", Decimal("21"), "ad", 0, [1, 1, 2, 2]),
              rec("financial.pat", Decimal("727570000.00"), "rhp", 93, [1, 1, 2, 2], C, "FY25"),
              rec("issue.brlms", ["A Capital Limited", "B Limited"], "rhp", 1, [1, 1, 2, 2])]
    metrics = [metric("pe", "50.004", C, "Upper band"), metric("pe", "39.99", C, "Lower band")]
    tests = [SimpleNamespace(rule_id="R2", status=SimpleNamespace(value="Pass"), inputs_used=[{"k": 1}],
                             actual_value={"Lower band": "900000000", "Upper band": "1000000000"}),
             SimpleNamespace(rule_id="R4", status=SimpleNamespace(value="Fail"), inputs_used=[], actual_value={})]
    rows = eval_gold.score_expected(fields, metrics, tests, ["Executive summary", "Key risks"], key)
    got = {(r.line, r.item): r for r in rows}
    assert got[("extraction", "issue.lot_size")].correct and got[("extraction", "issue.brlms")].correct
    assert got[("extraction", "financial.pat [Consolidated] [FY25]")].correct
    assert got[("numerical", "pe [Upper band]")].correct and not got[("numerical", "pe [Lower band]")].correct
    assert not got[("numerical", "new_metric")].found
    assert got[("policy", "R2")].correct and not got[("policy", "R4")].correct
    assert [r.item for r in rows if r.line == "completeness" and r.correct] == ["Executive summary", "Key risks"]
    held = {r.item for r in rows if r.status != "scored"}
    assert held == {"issue.objects", "pb", "limit some_limit"} and not any(r.correct for r in rows if r.item in held)
    table = eval_gold.rubric(rows)
    assert "| extraction | 20% | ≥95% of mandatory fields | 3 | 3/3 (100%) | 1 |" in table
    assert "| numerical | 20% | 100% of calculations | 3 | 1/3 (33%) | 1 |" in table
    assert "| completeness | 10% | ≥90% of note sections | 3 | 2/3 (67%) | 0 |" in table


def test_deviation_line_is_no_deviation_unless_a_test_records_one():
    key = {"policy": [{"rule": "DEVIATION", "expected_status": None, "expected_value": "No deviation"}]}
    plain = [SimpleNamespace(rule_id="R6", status=SimpleNamespace(value="Pass"), deviation_reference=None)]
    (row,) = eval_gold.score_expected([], [], plain, [], key)
    assert (row.item, row.got, row.correct) == ("DEVIATION", "No deviation", True)
    deviated = [SimpleNamespace(rule_id="R6", status=SimpleNamespace(value="Fail"), deviation_reference="DEV-1")]
    (row,) = eval_gold.score_expected([], [], deviated, [], key)
    assert (row.got, row.correct) == ("DEV-1", False)
    assert not eval_gold.score_expected([], [], [], [], key)[0].correct              # nothing evaluated


def test_a_limit_the_engine_computes_is_scored_on_its_metric():
    key = {"limits": [{"limit": "cap", "metric": "statutory_cap_issuer_fv", "expected_limit": "3.44",
                       "display": ["crore", 2, "half_up"]},
                      {"limit": "bank", "expected_limit": "9", "status": "to_confirm"}]}
    metrics = [metric("statutory_cap_issuer_fv", "34369260")]
    cap, bank = eval_gold.score_expected([], metrics, [], [], key)
    assert cap.correct and cap.traced and cap.got == "3.44"
    assert not bank.found and not bank.correct


def test_r7_trigger_price_is_mapped_to_the_banks_stop_loss_per_share_explicitly():
    key = {"policy": [{"rule": "R7", "expected_status": None, "expected_value": "35.00",
                       "display": ["inr", 2, "half_up"]}]}
    r7 = SimpleNamespace(rule_id="R7", status=SimpleNamespace(value="Conditional"), inputs_used=[{"k": 1}],
                         threshold={"value": "0.95"}, actual_value={"Upper band": "665.0000", "Lower band": "631.75"},
                         deviation_reference=None)
    (row,) = eval_gold.score_expected([], [], [r7], [], key)
    assert row.correct and "stop loss per share from the recorded 665.00" in row.got
    assert set(eval_gold.EQUIVALENT_REPRESENTATIONS) == {"R7"}                   # nothing else is converted


def test_a_field_not_printed_is_scored_on_the_metric_the_catalogue_derives_it_by():
    key = {"fields": [{"field": "shareholding.promoter_post_shares", "expected": "800", "display": ["shares"]},
                      {"field": "issue.lot_size", "expected": "21"}]}
    not_printed = SimpleNamespace(field_name="shareholding.promoter_post_shares", reporting_basis=NA,
                                  period_label=None, value=None, availability=Availability.NOT_AVAILABLE_NON_CRITICAL,
                                  validation_status=ValidationStatus.EXTRACTED, note="not printed; derived by …",
                                  source_document_id=None, page_index=None, bbox=None)
    missing = SimpleNamespace(**{**vars(not_printed), "field_name": "issue.lot_size", "note": "not found"})
    metrics = [metric("promoter_post_shares_derived", "800")]
    post, lot = eval_gold.score_expected([not_printed, missing], metrics, [], [], key)
    assert post.correct and post.traced and "derived by promoter_post_shares_derived" in post.item
    assert not lot.found and "derived" not in lot.item                  # only a catalogue-declared derivation


def test_a_section_counts_as_complete_only_when_it_prints_no_gap():
    key = {"sections": {"expected_order": ["Proposal", "Key risks", "Limits"]}}
    secs = [SimpleNamespace(section_name="Proposal", paragraph_tags=["Calculated", "Extracted"]),
            SimpleNamespace(section_name="Key risks", paragraph_tags=["AI narrative", "Not available"])]
    proposal, risks, limits = eval_gold.score_expected([], [], [], secs, key)
    assert proposal.correct and proposal.got == "present"
    assert risks.found and not risks.correct and risks.got == "present, with gaps (Not available)"
    assert not limits.found and not limits.correct


def test_a_bank_limit_is_scored_on_its_limit_current_and_available_through_the_documented_mapping():
    cr = Decimal("10000000")
    key = {"limits": [{"limit": "regulatory_direct_cme_20pct", "expected_limit": "2000.00",
                       "expected_current": "1500.00", "expected_available": "500.00"},
                      {"limit": "group_borrower_15pct_cf", "expected_limit": "1799.99",
                       "display": ["crore", 2, "truncate"]},
                      {"limit": "internal_sme_1_5pct_nw", "expected_limit": "135.00", "expected_current": "1.00"}]}
    metrics = [metric("bank_limit_direct_cme", str(2000 * cr)), metric("bank_available_direct_cme", str(500 * cr)),
               metric("bank_limit_group_borrower", str(Decimal("1799.999") * cr)),
               metric("bank_limit_sme_ipo", str(135 * cr))]
    fields = [rec("bank.cme_portfolio_tentative", 1500 * cr, "bank", 0, [0, 0, 1, 1]),
              rec("bank.cme_sme_ipo", Decimal(0), "bank", 0, [0, 0, 1, 1])]
    cme, group, sme = eval_gold.score_expected(fields, metrics, [], [], key)
    assert cme.correct and cme.traced and cme.got == "2000.00; current 1500.00; available 500.00"
    assert group.correct and group.got == "1799.99"                      # the bank truncates this row
    assert sme.found and not sme.correct and "current 0.00" in sme.got
    assert set(eval_gold.LIMIT_SOURCES) >= {"regulatory_direct_cme_20pct", "regulatory_cme_40pct",
                                            "single_borrower_10pct_cf", "statutory_shareholding_30pct"}


def test_completeness_reads_only_the_sections_of_the_latest_frozen_version():
    """A regeneration freezes a new version with its own section records: the older version's sections (e.g. a gap
    the reviewer has since filled) are not scored."""
    old = SimpleNamespace(section_name="Proposal", case_version_id="v1", order=1, paragraph_tags=["Not available"])
    new = SimpleNamespace(section_name="Proposal", case_version_id="v2", order=1, paragraph_tags=["Calculated"])
    limits = SimpleNamespace(section_name="Limits", case_version_id="v2", order=0, paragraph_tags=["Calculated"])
    picked = eval_gold.latest_version_sections([old, new, limits], {"v1": 1, "v2": 2})
    assert picked == [limits, new]
    assert eval_gold.latest_version_sections([], {}) == []
