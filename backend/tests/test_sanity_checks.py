"""Sanity checks on issue terms (design §16.1). Tonbo terms: price band ₹665–700 and lot of 21 from the price band
advertisement (to be confirmed against the advertisement), 1,21,74,046 OFS shares from the RHP cover."""

from decimal import Decimal

import pytest

from app.models.enums import ExceptionType, IpoType, Severity
from app.pipeline.s5_validate.sanity_checks import (
    MIN_APPLICATION_RANGE,
    CheckStatus,
    run_sanity_checks,
    sanity_exceptions,
)
from app.pipeline.s6_calculate.engine import Value


PEERS = [{"name": name, "pe": pe, "price": price, "eps_diluted": diluted, "eps_basic": basic}      # RHP page 141
         for name, pe, price, diluted, basic in (
             ("Paras Defence and Space Technologies Limited", "117.74", "1286.95", "10.93", "10.93"),
             ("Data Patterns (India) Limited", "87.29", "4231.00", "48.47", "48.47"),
             ("Astra Microwave Products Limited", "83.92", "1701.15", "20.27", "20.32"),
             ("Zen Technologies Limited", "73.44", "1580.35", "21.52", "21.52"),
             ("Bharat Electronics Limited", "45.70", "378.85", "8.29", "8.29"))]


def tonbo(**overrides: Value) -> list[Value]:
    fields = {
        "issue.type": Value("issue.type", "ofs", ref=("f-type", 1)),
        "issue.fresh_issue_amount": Value("issue.fresh_issue_amount", None, not_applicable=True, ref=("f-fresh", 1)),
        "issue.ofs_shares": Value("issue.ofs_shares", Decimal("12174046"), ref=("f-ofs", 1)),
        "issue.price_band_lower": Value("issue.price_band_lower", Decimal("665"), ref=("f-lower", 1)),
        "issue.price_band_upper": Value("issue.price_band_upper", Decimal("700"), ref=("f-upper", 1)),
        "issue.lot_size": Value("issue.lot_size", Decimal("21"), ref=("f-lot", 2)),
        "valuation.peers": Value("valuation.peers", PEERS, ref=("f-peers", 1)),
        "valuation.peer_pe_average": Value("valuation.peer_pe_average", Decimal("81.62"), ref=("f-avg", 1)),
    }
    fields.update(overrides)
    return list(fields.values())


STATED = Value("issue.stated_issue_size", Decimal("8521800000"), ref=("f-size", 1))   # "₹852.18 crore"
CRORE_2DP = Decimal("100000")                                                           # 0.01 crore in INR


def by_id(results):
    return {r.check_id: r for r in results}


def test_tonbo_passes_every_check():
    results = by_id(run_sanity_checks(tonbo(), ipo_type=IpoType.MAINBOARD, stated_issue_size=STATED,
                                      issue_size_precision=CRORE_2DP))
    assert {k: r.status for k, r in results.items()} == {
        "price_band_cap": CheckStatus.PASS,
        "min_application": CheckStatus.PASS,
        "issue_size": CheckStatus.PASS,
        "peer_pe": CheckStatus.PASS,
        "peer_average": CheckStatus.PASS,
    }
    assert results["min_application"].observed["application_value"] == "14700"
    assert results["issue_size"].observed["computed_issue_size"] == "8521832200"
    assert sanity_exceptions(results.values()) == []


def test_min_application_range_is_the_sebi_mainboard_range():
    assert MIN_APPLICATION_RANGE == (Decimal("10000"), Decimal("15000"))


def test_ocr_misread_cap_fails_band_and_application_value_but_is_never_corrected():
    upper = Value("issue.price_band_upper", Decimal("900"), ref=("f-upper", 1))   # "700" misread
    results = by_id(run_sanity_checks(tonbo(**{"issue.price_band_upper": upper}), ipo_type=IpoType.MAINBOARD))
    band = results["price_band_cap"]
    assert band.status == CheckStatus.FAIL
    assert band.fields == ("issue.price_band_lower", "issue.price_band_upper")
    assert band.observed["cap_to_floor"] == "1.353383458646616541353383459"
    assert results["min_application"].status == CheckStatus.FAIL          # 21 x 900 = 18,900
    assert upper.value == Decimal("900")                                   # input untouched
    assert all("corrected" not in r.observed for r in results.values())


def test_floor_above_cap_fails():
    lower = Value("issue.price_band_lower", Decimal("760"), ref=("f-lower", 1))
    results = by_id(run_sanity_checks(tonbo(**{"issue.price_band_lower": lower}), ipo_type=IpoType.MAINBOARD))
    assert results["price_band_cap"].status == CheckStatus.FAIL
    assert "floor" in results["price_band_cap"].reason


def test_fixed_price_issue_passes_band_check():
    lower = Value("issue.price_band_lower", Decimal("700"), ref=("f-lower", 1))
    results = by_id(run_sanity_checks(tonbo(**{"issue.price_band_lower": lower}), ipo_type=IpoType.MAINBOARD))
    assert results["price_band_cap"].status == CheckStatus.PASS


def test_cap_exactly_120_percent_passes():
    lower = Value("issue.price_band_lower", Decimal("600"), ref=("f-lower", 1))
    upper = Value("issue.price_band_upper", Decimal("720"), ref=("f-upper", 1))
    results = by_id(run_sanity_checks(tonbo(**{"issue.price_band_lower": lower, "issue.price_band_upper": upper}),
                                      ipo_type=IpoType.MAINBOARD))
    assert results["price_band_cap"].status == CheckStatus.PASS


def test_lot_size_misread_raises_low_confidence_exception_linking_the_fields():
    lot = Value("issue.lot_size", Decimal("12"), ref=("f-lot", 2))                 # "21" misread
    results = run_sanity_checks(tonbo(**{"issue.lot_size": lot}), ipo_type=IpoType.MAINBOARD)
    failed = by_id(results)["min_application"]
    assert failed.status == CheckStatus.FAIL
    assert failed.observed["application_value"] == "8400"
    [exc] = sanity_exceptions(results)
    assert exc["type"] == ExceptionType.LOW_CONFIDENCE
    assert exc["severity"] == Severity.MEDIUM
    assert exc["blocking"] is True
    assert {(r["record_id"], r["version"]) for r in exc["linked_records"]} == {("f-lot", 2), ("f-upper", 1)}
    assert all(r["record_type"] == "field" for r in exc["linked_records"])
    assert "₹8,400" in exc["description"] and "₹10,000" in exc["description"]


def test_fractional_lot_size_fails():
    lot = Value("issue.lot_size", Decimal("21.5"), ref=("f-lot", 2))
    assert by_id(run_sanity_checks(tonbo(**{"issue.lot_size": lot}),
                                   ipo_type=IpoType.MAINBOARD))["min_application"].status == CheckStatus.FAIL


def test_sme_issue_skips_mainboard_application_range():
    results = by_id(run_sanity_checks(tonbo(), ipo_type=IpoType.SME))
    assert results["min_application"].status == CheckStatus.NOT_APPLICABLE


def test_stated_issue_size_mismatch_fails():
    stated = Value("issue.stated_issue_size", Decimal("9521800000"), ref=("f-size", 1))   # "952.18" misread
    results = run_sanity_checks(tonbo(), ipo_type=IpoType.MAINBOARD, stated_issue_size=stated,
                                issue_size_precision=CRORE_2DP)
    assert by_id(results)["issue_size"].status == CheckStatus.FAIL
    [exc] = sanity_exceptions(results)
    assert ("f-size", 1) in {(r["record_id"], r["version"]) for r in exc["linked_records"]}


def test_issue_size_without_rounding_tolerance_is_exact():
    results = by_id(run_sanity_checks(tonbo(), ipo_type=IpoType.MAINBOARD, stated_issue_size=STATED))
    assert results["issue_size"].status == CheckStatus.FAIL                  # 32,200 off, no precision given


def test_fresh_plus_ofs_issue_size_adds_the_fresh_amount():
    fields = tonbo(**{
        "issue.type": Value("issue.type", "both", ref=("f-type", 1)),
        "issue.fresh_issue_amount": Value("issue.fresh_issue_amount", Decimal("2000000000"), ref=("f-fresh", 1)),
    })
    stated = Value("issue.stated_issue_size", Decimal("10521800000"), ref=("f-size", 1))
    results = by_id(run_sanity_checks(fields, ipo_type=IpoType.MAINBOARD, stated_issue_size=stated,
                                      issue_size_precision=CRORE_2DP))
    assert results["issue_size"].status == CheckStatus.PASS
    assert results["issue_size"].observed["computed_issue_size"] == "10521832200"


@pytest.mark.parametrize("offer, stated, computed", [
    # the fresh issue as a number of shares, the sale as an amount: each part once, never both forms of it
    ({"issue.fresh_issue_shares": "2000000", "issue.fresh_issue_amount": None, "issue.ofs_amount": "1500000000",
      "issue.ofs_shares": None}, "2900000000", "2900000000"),
    ({"issue.fresh_issue_shares": "2000000", "issue.fresh_issue_amount": "1400000000", "issue.ofs_amount": "1500000000",
      "issue.ofs_shares": "2142857"}, "2900000000", "2900000000"),
])
def test_an_offer_stated_in_shares_or_in_rupees_is_added_up_in_either_form(offer, stated, computed):
    fields = tonbo(**{"issue.type": Value("issue.type", "both", ref=("f-type", 1)),
                      **{k: Value(k, None if v is None else Decimal(v), ref=(f"f-{k}", 1)) for k, v in offer.items()}})
    results = by_id(run_sanity_checks(fields, ipo_type=IpoType.MAINBOARD, issue_size_precision=CRORE_2DP,
                                      stated_issue_size=Value("issue.stated_issue_size", Decimal(stated), ref=("f-size", 1))))
    assert results["issue_size"].status == CheckStatus.PASS
    assert Decimal(results["issue_size"].observed["computed_issue_size"]) == Decimal(computed)


def test_fresh_issue_without_amount_is_not_checked():
    fields = tonbo(**{
        "issue.type": Value("issue.type", "fresh", ref=("f-type", 1)),
        "issue.fresh_issue_amount": Value("issue.fresh_issue_amount", None, ref=("f-fresh", 1)),
    })
    results = by_id(run_sanity_checks(fields, ipo_type=IpoType.MAINBOARD, stated_issue_size=STATED))
    assert results["issue_size"].status == CheckStatus.NOT_CHECKED


def test_no_stated_issue_size_is_not_checked_and_raises_nothing():
    results = run_sanity_checks(tonbo(), ipo_type=IpoType.MAINBOARD)
    assert by_id(results)["issue_size"].status == CheckStatus.NOT_CHECKED
    assert sanity_exceptions(results) == []


@pytest.mark.parametrize("bad", [
    Value("issue.price_band_upper", Decimal("700"), conflict=True, ref=("f-upper", 1)),
    Value("issue.price_band_upper", None, ref=("f-upper", 1)),
])
def test_conflicting_or_missing_input_is_not_checked(bad):
    results = by_id(run_sanity_checks(tonbo(**{"issue.price_band_upper": bad}), ipo_type=IpoType.MAINBOARD,
                                      stated_issue_size=STATED, issue_size_precision=CRORE_2DP))
    assert {results[k].status for k in ("price_band_cap", "min_application", "issue_size")} == {CheckStatus.NOT_CHECKED}
    assert sanity_exceptions(results.values()) == []       # the Conflict or Missing field exception covers it


def peers(rows, **kw):
    return {"valuation.peers": Value("valuation.peers", rows, ref=("f-peers", 1), **kw)}


def test_a_peer_whose_pe_is_not_its_price_over_its_eps_is_flagged_and_never_corrected():
    rows = [dict(p, pe="93.44") if p["name"].startswith("Zen") else p for p in PEERS]
    results = by_id(run_sanity_checks(tonbo(**peers(rows)), ipo_type=IpoType.MAINBOARD))
    pe, average = results["peer_pe"], results["peer_average"]
    assert pe.status == CheckStatus.FAIL
    assert pe.reason == "Zen Technologies Limited: 93.44 is printed, 1580.35 / 21.52 is 73.44"
    assert average.status == CheckStatus.FAIL and average.observed["computed"] == "85.62"
    exc = sanity_exceptions([pe])[0]
    assert (exc["type"], exc["severity"], exc["blocking"]) == (ExceptionType.LOW_CONFIDENCE, Severity.MEDIUM, True)
    assert exc["linked_records"] == [{"record_type": "field", "record_id": "f-peers", "version": 1}]
    assert rows[3]["pe"] == "93.44"


def test_peers_without_a_price_are_checked_on_their_average_only_and_a_conflict_on_nothing():
    results = by_id(run_sanity_checks(tonbo(**peers([dict(p, price=None) for p in PEERS])), ipo_type=IpoType.MAINBOARD))
    assert results["peer_pe"].status == CheckStatus.NOT_CHECKED and results["peer_average"].status == CheckStatus.PASS
    results = by_id(run_sanity_checks(tonbo(**peers(None, conflict=True)), ipo_type=IpoType.MAINBOARD))
    assert {results[k].status for k in ("peer_pe", "peer_average")} == {CheckStatus.NOT_CHECKED}
