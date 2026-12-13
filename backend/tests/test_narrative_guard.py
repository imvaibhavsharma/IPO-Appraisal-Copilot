"""Narrative guard (s8_generate/narrative_guard.py): placeholders filled by code; unverified numbers, unknown
placeholders, uncited claims and recommendation language blocked (design §4.9)."""

import pytest

from app.core.errors import NarrativeGuardError
from datetime import date, UTC

from app.pipeline.s8_generate.narrative_guard import KnownDates, Placeholder, check_sentence, guard, require_safe

P = {"P1": Placeholder("P1", "Revenue from operations (Consolidated, FY26)", "₹362.65 crore", {}),
     "P2": Placeholder("P2", "Pat margin (Consolidated, FY26)", "14.03%", {})}
PAGES = {26: "1. Our business is cyclical and depends on government budget cycles.",
         256: "We are a leading supplier of electro-optic systems to the Indian armed forces."}
# The Tonbo case's own periods and dates: FY24-FY26, the quarter ended 30 June 2026, the issue dates, the as-of.
KNOWN = KnownDates.build(full_years=[date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)],
                         stubs=[(3, date(2026, 6, 30))],
                         dates={"anchor date": date(2026, 10, 14), "bid/offer opens": date(2026, 10, 15),
                                "bid/offer closes": date(2026, 10, 17), "appraisal as-of": date(2026, 10, 14)})


def test_placeholders_are_filled_by_code_and_years_and_period_labels_are_allowed():
    s = check_sentence("Revenue from operations was {{P1}} in FY26, with a PAT margin of {{P2}} for Fiscal 2026.",
                       [], P, PAGES, KNOWN)
    assert s.ok and s.text == ("Revenue from operations was ₹362.65 crore in FY26, with a PAT margin of 14.03% for "
                               "Fiscal 2026.")
    assert s.placeholders == ["P1", "P2"]


@pytest.mark.parametrize("draft, reason", [
    ("The PAT margin was 34.2% in FY26.", "unverified number 34.2"),        # '34.2%' not in verified data
    ("Revenue was {{P1}}, up 0.342 on the year.", "unverified number 0.342"),
    ("Revenue more than doubled to {{P1}}.", "number word doubled"),
    ("Revenue grew by twenty percent.", "number word twenty"),
    ("Revenue was {{P9}}.", "unknown placeholder P9"),
    ("Revenue was {P1}.", "a brace that is not a placeholder"),
    ("The company is a market leader in thermal imaging.", "uncited claim"),
    ("Investors should subscribe to the issue given {{P2}}.", "recommendation language"),
    ("We recommend the bank apply for the issue.", "recommendation language"),
])
def test_blocked_sentences_say_why(draft, reason):
    s = check_sentence(draft, [], P, PAGES)
    assert not s.ok and s.text == "" and any(reason in r for r in s.reasons), s.reasons


def test_claim_words_need_a_cited_page_that_says_them():
    ok = check_sentence("The RHP describes the company as a leading supplier of electro-optic systems.", [256], P,
                        PAGES)
    assert ok.ok
    wrong_page = check_sentence("The RHP describes the company as a leading supplier.", [26], P, PAGES)
    assert any("claim 'leading' not found" in r for r in wrong_page.reasons)
    only_placeholder = check_sentence("The largest revenue line was {{P1}}.", [], P, PAGES)
    assert any("claim 'largest'" in r for r in only_placeholder.reasons)


def test_a_page_not_given_is_blocked_and_cited_risks_pass():
    assert any("not given" in r for r in check_sentence("Revenue depends on budgets.", [999], P, PAGES).reasons)
    assert check_sentence("Revenue depends on government budget cycles, which can delay orders.", [26], P, PAGES).ok


def test_guard_keeps_every_sentence_with_its_reasons_and_require_safe_raises():
    out = guard([{"text": "Revenue was {{P1}}.", "pages": []}, {"text": "Margins were 12%.", "pages": [26]}], P,
                PAGES)
    assert [s.ok for s in out] == [True, False]
    with pytest.raises(NarrativeGuardError, match="unverified number 12"):
        require_safe("Margins were 12%.", [26], P, PAGES)


@pytest.mark.parametrize("draft", [
    "Some customers contributed significantly to revenue in the three months ended June\u202f30\u202f2026 and the "
    "last three fiscal years.",                                         # the recorded Groq sentence, as written
    "Revenue in the 3 months ended 30 June 2026 reflects tender timing.",
    "Over the past three financial years the order book depended on defence budgets.",
    "Anchor investors bid on October 14, 2026, and the offer closes on October 17, 2026.",
    "Revenue was {{P1}} in FY2026, following FY24 and Fiscal Year 2025.",
    "Results for Q1 FY27 reflect the quarter ended June 30, 2026.",
    "The company has owned its intellectual property since 2024.",
])
def test_dates_and_period_phrases_of_the_case_are_allowed(draft):
    s = check_sentence(draft, [26], P, PAGES, KNOWN)
    assert s.ok, s.reasons


@pytest.mark.parametrize("draft, reason", [
    ("The company was incorporated in 2003.", "unverified number 2003"),          # a year the case does not have
    ("Revenue was {{P1}} in FY23.", "unverified number 23"),
    ("Margins fell in the three months ended March 31, 2026.", "number word three"),   # no 3-month stub ends then
    ("Revenue in the six months ended June 30, 2026 was seasonal.", "number word six"),
    ("Orders grew over the last four fiscal years.", "number word four"),
    ("A contract was signed on June 30, 2025.", "unverified number 30"),          # not a known date
    ("Results for Q2 FY27 were weaker.", "unverified number"),
])
def test_other_dates_and_period_phrases_stay_blocked(draft, reason):
    s = check_sentence(draft, [26], P, PAGES, KNOWN)
    assert not s.ok and any(reason in r for r in s.reasons), s.reasons


def test_without_the_cases_periods_no_date_or_period_label_passes():
    s = check_sentence("Revenue was {{P1}} in FY26.", [], P, PAGES)
    assert not s.ok and any("unverified number 26" in r for r in s.reasons)
    assert "FY24, FY25, FY26" in KNOWN.describe() and "3 months ended June 30, 2026" in KNOWN.describe()


def test_known_dates_come_from_the_frozen_periods_issue_dates_and_the_as_of_in_ist():
    from datetime import datetime
    from types import SimpleNamespace as NS

    from app.models.enums import PeriodType
    from app.pipeline.s8_generate.narrative import known_dates

    def rec(name="x", ptype=None, end=None, months=None, value=None):
        return NS(field_name=name, period_type=ptype, period_end=end, period_months=months, value_date=value)

    fields = [rec("fin.revenue", PeriodType.FULL_YEAR, date(y, 3, 31), 12) for y in (2024, 2025, 2026)]
    fields += [rec("fin.revenue", PeriodType.STUB, date(2026, 6, 30), 3),
               rec("issue.anchor_date", value=date(2026, 10, 14)), rec("issue.bid_open", value=date(2026, 10, 15)),
               rec("issue.bid_close", value=date(2026, 10, 17)), rec("issue.face_value")]
    frozen = NS(fields=fields, metrics=[rec("eps", PeriodType.FULL_YEAR, date(2026, 3, 31), 12)])
    known = known_dates(frozen, datetime(2026, 10, 14, 3, 30, tzinfo=UTC))    # 09:00 IST
    assert known.fiscal_years == {2024, 2025, 2026} and known.stubs == {(3, date(2026, 6, 30))}
    assert date(2026, 10, 14) in known.dates and date(2026, 10, 17) in known.dates
    assert "Appraisal as-of: October 14, 2026" in known.describe()
    s = check_sentence("Bidding closed on October 17, 2026, after the three months ended June 30, 2026.", [0],
                       {}, {0: "The Bid/Offer closes on October 17, 2026."}, known)
    assert s.ok, s.reasons
    late = known_dates(frozen, datetime(2026, 10, 14, 20, 0, tzinfo=UTC))      # 01:30 IST next day
    assert "Appraisal as-of: October 15, 2026" in late.describe()


def test_a_unit_written_after_a_placeholder_that_already_shows_it_is_not_printed_twice():
    values = {"P5": Placeholder("P5", "Share of intellectual property owned", "100.00%", {}),
              "P6": Placeholder("P6", "Peer median P/E", "83.92x", {})}
    page = {3: "it owns 100% of its intellectual property"}
    s = check_sentence("It owns {{P5}}% of its intellectual property, against a peer median of {{P6}}x.", [3],
                       values, page)
    assert s.ok and s.text == "It owns 100.00% of its intellectual property, against a peer median of 83.92x."
    assert check_sentence("It owns {{P5}} % of it.", [3], values, page).text == "It owns 100.00% of it."
