"""Narrative guard (s8_generate/narrative_guard.py): placeholders filled by code; unverified numbers, unknown
placeholders, uncited claims and recommendation language blocked (design §4.9)."""

import pytest

from app.core.errors import NarrativeGuardError
from app.pipeline.s8_generate.narrative_guard import Placeholder, check_sentence, guard, require_safe

P = {"P1": Placeholder("P1", "Revenue from operations (Consolidated, FY26)", "₹362.65 crore", {}),
     "P2": Placeholder("P2", "Pat margin (Consolidated, FY26)", "14.03%", {})}
PAGES = {26: "1. Our business is cyclical and depends on government budget cycles.",
         256: "We are a leading supplier of electro-optic systems to the Indian armed forces."}


def test_placeholders_are_filled_by_code_and_years_and_period_labels_are_allowed():
    s = check_sentence("Revenue from operations was {{P1}} in FY26, with a PAT margin of {{P2}} for Fiscal 2026.",
                       [], P, PAGES)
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
