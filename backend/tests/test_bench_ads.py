"""The price band ads of other companies (scripts/bench_ads.py): how an ad is scored, and each ad on disk against its key."""

import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import bench_ads as bench  # noqa: E402

PRINTED = {"band": [499, 524], "face": 2, "lot": 28, "pe": [None, 32.12], "split": [49.81, 15.16, None],
           "opens": date(2025, 11, 19), "exchanges": ["BSE", "NSE"]}


def test_an_ad_is_scored_value_by_value_and_one_it_does_not_print_is_wrong():
    got = {"issue.price_band_lower": [D("499")], "issue.price_band_upper": [D("542")], "issue.lot_size": [D("28"), D("56")],
           "valuation.pe_printed_upper": [D("32.12")], "issue.qib_pct": [D("0.4981")], "issue.employee_discount": [D("10")],
           "issue.bid_open": [date(2025, 11, 19)], "issue.listing_exchanges": [["NSE", "BSE"]]}
    assert bench.score(got, PRINTED) == {
        "issue.price_band_lower": "right", "issue.price_band_upper": "wrong", "issue.face_value": "missing",
        "issue.lot_size": "wrong", "valuation.pe_printed_upper": "right", "issue.qib_pct": "right", "issue.nib_pct": "missing",
        "issue.bid_open": "right", "issue.listing_exchanges": "right",                  # the order they're named in says nothing
        "issue.employee_discount": "wrong"}                                             # read where none is printed


@pytest.mark.parametrize("ad", bench.ads(), ids=lambda ad: ad["slug"])
def test_every_value_of_an_ad_on_disk_is_read_as_printed(ad):
    path = bench.FOLDER / f"{ad['slug']}.pdf"
    if not path.exists():
        pytest.skip("public ad not on disk: python scripts/bench_ads.py --download")
    outcomes = bench.score(bench.read(path), ad["printed"])
    assert len(outcomes) >= 11 and {f: o for f, o in outcomes.items() if o != "right"} == {}
