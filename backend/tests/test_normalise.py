"""Number, unit, date and period parsing (design §4.5, §16.2, §16.4). Values go straight from strings to Decimal;
anything ambiguous raises instead of being guessed."""

from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import MissingUnitError, NormalisationError
from app.models.enums import PeriodType
from app.pipeline.s5_validate.normalise import (
    NumberKind,
    comparable_for_growth,
    fiscal_year,
    parse_amount,
    parse_date,
    parse_number,
    parse_period,
    to_base_inr,
    unit_multiplier,
)


# --- numbers ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1,21,74,046", "12174046"),          # Indian grouping (Tonbo offer shares)
        ("12,174,046", "12174046"),           # Western grouping
        ("57282100", "57282100"),
        ("4,690.80", "4690.80"),              # trailing zero kept
        ("(3.20)", "-3.20"),                  # brackets = negative (Tonbo Q1 FY27 EPS)
        ("-12.5", "-12.5"),
        ("−5.0", "-5.0"),                # unicode minus
        ("₹ 700", "700"),
        ("Rs. 665", "665"),
        ("INR 8,521.83", "8521.83"),
        ("` 700", "700"),                     # rupee glyph extracted as a backtick (old Rupee font)
        ("७००", "700"),                       # Devanagari digits in the Hindi advertisement
        ("  9.19 ", "9.19"),
        ("0.00", "0.00"),
        ("1,234.50$", "1234.50"), ("(3.20)@", "-3.20"),      # a foot-note mark after the figure
    ],
)
def test_parse_number_values(raw, expected):
    p = parse_number(raw)
    assert p.kind == NumberKind.NUMBER
    assert p.value == Decimal(expected) and str(p.value) == expected


@pytest.mark.parametrize("raw, expected", [("12.5%", "0.125"), ("(12.5)%", "-0.125"), ("(12.5%)", "-0.125"),
                                           ("100%", "1.00")])
def test_percent_becomes_a_ratio(raw, expected):
    p = parse_number(raw)
    assert p.kind == NumberKind.PERCENT and p.value == Decimal(expected)


@pytest.mark.parametrize("raw", ["-", "–", "—", "Nil", "NIL", "nil"])
def test_dash_and_nil_mean_zero(raw):
    p = parse_number(raw)
    assert p.kind == NumberKind.NIL and p.value == Decimal("0")


@pytest.mark.parametrize("raw", ["NA", "N.A.", "n.a.", "N/A", "Not available", "[●]", "[•]", "*"])
def test_not_available_is_never_zero(raw):
    p = parse_number(raw)
    assert p.kind == NumberKind.NOT_AVAILABLE and p.value is None


@pytest.mark.parametrize(
    "raw, value, note",
    [("13.63#", "13.63", "#"), ("(3.20)*", "-3.20", "*"), ("*4.45", "4.45", "*"), ("4,690.80(1)", "4690.80", "(1)"),
     ("62.61¹", "62.61", "¹"), ("8.88 #", "8.88", "#")],
)
def test_footnote_markers_are_kept_as_notes_never_digits(raw, value, note):
    p = parse_number(raw)
    assert p.value == Decimal(value)
    assert note in p.notes


@pytest.mark.parametrize("raw", ["1,23,4", "12,34", "4 690.80", "1.2.3", "abc", "", "12-13", "₹", "700 crore"])
def test_ambiguous_or_malformed_raises(raw):
    with pytest.raises(NormalisationError):
        parse_number(raw)


def test_parse_number_rejects_float_input():
    with pytest.raises(TypeError):
        parse_number(1.5)  # type: ignore[arg-type]


def test_raw_text_is_preserved():
    assert parse_number("(3.20)*").raw == "(3.20)*"


# --- units --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "note, mult",
    [("(₹ in million, except per share data)", "1000000"), ("Rs. in Lakhs", "100000"), ("(in ₹ crore)", "10000000"),
     ("₹ in thousands", "1000"), ("(Amount in ₹)", "1"), ("₹ mn", "1000000"), ("Rs in lacs", "100000"),
     ("(₹ in billion)", "1000000000")],
)
def test_unit_multiplier(note, mult):
    assert unit_multiplier(note) == Decimal(mult)


def test_missing_unit_note_is_none_never_assumed():
    assert unit_multiplier("Restated Consolidated Statement of Profit and Loss") is None
    with pytest.raises(MissingUnitError):
        to_base_inr(Decimal("4690.80"), None)


def test_conflicting_unit_words_raise():
    with pytest.raises(NormalisationError):
        unit_multiplier("₹ in lakhs and million")


def test_to_base_inr_is_exact():
    assert to_base_inr(Decimal("4690.80"), "(₹ in million)") == Decimal("4690800000.00")
    assert to_base_inr(Decimal("852.18"), "₹ crore") == Decimal("8521800000.00")


@pytest.mark.parametrize(
    "raw, inr",
    [("₹852.18 crore", "8521800000.00"), ("₹ 255.36 cr", "2553600000.00"), ("Rs. 25 lakhs", "2500000"),
     ("₹ 4,690.80 million", "4690800000.00"), ("₹14,700", "14700")],
)
def test_parse_amount_with_unit_word(raw, inr):
    assert parse_amount(raw) == Decimal(inr)


# --- dates --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [("14-10-2026", date(2026, 10, 14)), ("14/10/2026", date(2026, 10, 14)), ("03/04/2026", date(2026, 4, 3)),
     ("October 14, 2026", date(2026, 10, 14)), ("14 October 2026", date(2026, 10, 14)),
     ("Oct 14, 2026", date(2026, 10, 14)), ("14th October, 2026", date(2026, 10, 14)),
     ("2026-10-14", date(2026, 10, 14)), ("14-Oct-2026", date(2026, 10, 14))],
)
def test_dates_are_day_first(raw, expected):
    assert parse_date(raw) == expected


def test_bad_date_raises():
    with pytest.raises(NormalisationError):
        parse_date("31/02/2026")


# --- periods ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ["FY26", "FY 26", "FY2026", "FY 2025-26", "Fiscal 2026", "Financial Year 2025-26",
                                 "F.Y. 2025-26", "year ended March 31, 2026", "Fiscal Year 2026"])
def test_fiscal_year_labels(raw):
    p = parse_period(raw)
    assert p.type == PeriodType.FULL_YEAR
    assert (p.start, p.end, p.months, p.label) == (date(2025, 4, 1), date(2026, 3, 31), 12, "FY26")


def test_stub_period():
    p = parse_period("three months period ended June 30, 2026")
    assert p.type == PeriodType.STUB
    assert (p.start, p.end, p.months) == (date(2026, 4, 1), date(2026, 6, 30), 3)
    q = parse_period("six months ended September 30, 2025")
    assert (q.start, q.end, q.months) == (date(2025, 4, 1), date(2025, 9, 30), 6)


def test_as_on_period():
    p = parse_period("As at March 31, 2026")
    assert p.type == PeriodType.AS_ON and p.end == date(2026, 3, 31) and p.months is None


def test_bare_column_date_depends_on_the_statement():
    flow = parse_period("March 31, 2026", statement="flow")      # P&L / cash flow column
    stock = parse_period("March 31, 2026", statement="stock")    # balance sheet column
    stub = parse_period("June 30, 2026", statement="flow")
    assert flow.type == PeriodType.FULL_YEAR and flow.label == "FY26"
    assert stock.type == PeriodType.AS_ON
    assert stub.type == PeriodType.STUB and stub.months == 3


def test_bare_date_without_statement_is_ambiguous():
    with pytest.raises(NormalisationError):
        parse_period("March 31, 2026")


def test_fiscal_year_not_ending_in_march():
    p = fiscal_year(2025, fy_end_month=12)
    assert (p.start, p.end, p.label) == (date(2025, 1, 1), date(2025, 12, 31), "FY25")


def test_growth_needs_consecutive_full_years():
    assert comparable_for_growth(fiscal_year(2025), fiscal_year(2026))
    assert not comparable_for_growth(fiscal_year(2024), fiscal_year(2026))
    assert not comparable_for_growth(parse_period("six months ended September 30, 2025"), fiscal_year(2026))


@pytest.mark.parametrize("raw, value", [("17.75*%", "0.1775"), ("(4.31*%)", "-0.0431"), ("12.36%*", "0.1236")])
def test_a_footnote_mark_before_the_percent_sign(raw, value):
    n = parse_number(raw)
    assert (n.kind, n.value) == (NumberKind.PERCENT, Decimal(value))
