"""Confidence stage (s5_validate/confidence.py): accounting checks lower High to Low, raise once, restore when the
check passes; reviewer records untouched; re-runs write nothing."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.enums import (
    Availability,
    Confidence,
    ExceptionStatus,
    ExceptionType,
    ExtractionMethod,
    IpoType,
    PeriodType,
    ReportingBasis,
    ValidationBasis,
    ValidationStatus,
)
from app.pipeline.s5_validate.confidence import apply_checks, rounding_unit
from app.pipeline.s5_validate.resolver import latest_fields, split_lowered

D = Decimal
C = ReportingBasis.CONSOLIDATED


@pytest.fixture
def case(session):
    from app.models.case import Case

    c = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
             appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(c)
    session.flush()
    return c


def add(session, case, key, raw, *, status=ValidationStatus.AUTO_VALIDATED, label=None):
    from app.models.extracted_field import ExtractedField
    from app.models.field_candidate import FieldCandidate

    value = D(raw.replace(",", "")) * D(1_000_000)
    fc = FieldCandidate(case_id=case.id, field_name=key, reporting_basis=C, raw_text=raw, unit_as_printed="₹ million",
                        base_unit="INR", method=ExtractionMethod.PARSER, dedupe_key=uuid.uuid4().hex, created_by="test",
                        period_type=PeriodType.FULL_YEAR, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                        period_months=12, period_label="FY26", page_index=333,
                        table_header_path=[label, "FY26"] if label else None)
    fc.value = value
    session.add(fc)
    session.flush()
    f = ExtractedField(case_id=case.id, field_name=key, reporting_basis=C, availability=Availability.AVAILABLE,
                       validation_status=status, confidence=Confidence.HIGH, validation_basis=ValidationBasis.TWO_METHODS,
                       unit="INR", unit_as_printed="₹ million", chosen_candidate_id=fc.id, created_by="test",
                       period_type=PeriodType.FULL_YEAR, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                       period_months=12, period_label="FY26", page_index=333)
    f.value = value
    session.add(f)
    session.flush()
    return f


def statement(session, case, pbt="669.60", income_status=ValidationStatus.AUTO_VALIDATED,
              exceptional_label="Exceptional items"):
    add(session, case, "financial.total_income", "3,700.00", status=income_status)
    add(session, case, "financial.total_expenses", "3,020.40")
    add(session, case, "financial.exceptional_items", "10.00", label=exceptional_label)
    add(session, case, "financial.pbt", pbt)
    add(session, case, "financial.revenue_from_operations", "3,626.48")


def bands(session, case):
    return {r.field_name.split(".")[1]: r for r in latest_fields(session, case.id)}


def open_checks(session, case):
    from app.models.exception import ExceptionRecord

    rows = session.query(ExceptionRecord).filter_by(case_id=case.id, type=ExceptionType.ACCOUNTING_CHECK_FAILED).all()
    latest = {}
    for e in rows:
        if e.record_id not in latest or e.version > latest[e.record_id].version:
            latest[e.record_id] = e
    return [e for e in latest.values() if e.status == ExceptionStatus.OPEN]


def test_the_rounding_unit_is_the_printed_unit_note_times_its_last_decimal(session, case):
    statement(session, case)
    assert rounding_unit(session, latest_fields(session, case.id)) == D("10000")


def test_a_passing_check_keeps_high(session, case):
    statement(session, case)
    out = apply_checks(session, case.id)
    assert any(r.check_id == "income_to_pbt" and r.status.value == "Pass" for r in out.results)
    assert not out.lowered and not out.raised
    assert bands(session, case)["pbt"].confidence == Confidence.HIGH


def test_a_failed_check_lowers_every_field_it_involves_raises_once_and_restores_when_it_passes(session, case):
    from app.models.extracted_field import ExtractedField

    statement(session, case, pbt="689.60")                         # adding the exceptional line, not deducting
    out = apply_checks(session, case.id)
    assert {r.field_name.split(".")[1] for r in out.lowered} == {"total_income", "total_expenses",
                                                                 "exceptional_items", "pbt"}
    got = bands(session, case)
    assert got["pbt"].confidence == Confidence.LOW and got["pbt"].value == D("689600000")   # value never changed
    assert split_lowered(got["pbt"].note) == (True, None) and "income_to_pbt" in got["pbt"].note
    assert got["revenue_from_operations"].confidence == Confidence.HIGH                 # no check covers it
    (exc,) = open_checks(session, case)
    assert exc.blocking and "Accounting check 2 failed" in exc.description

    again = apply_checks(session, case.id)                                               # a re-run writes nothing
    assert not again.lowered and not again.raised and len(open_checks(session, case)) == 1

    pbt = got["pbt"]                                                                     # the value is corrected
    fixed = ExtractedField(case_id=case.id, field_name=pbt.field_name, reporting_basis=C,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.AUTO_VALIDATED,
                           confidence=Confidence.HIGH, validation_basis=ValidationBasis.TWO_METHODS, unit="INR",
                           unit_as_printed="₹ million", chosen_candidate_id=pbt.chosen_candidate_id, created_by="test",
                           period_type=PeriodType.FULL_YEAR, period_start=date(2025, 4, 1),
                           period_end=date(2026, 3, 31), period_months=12, period_label="FY26", page_index=333)
    fixed.value, fixed.record_id, fixed.version = D("669600000"), pbt.record_id, pbt.version + 1
    session.add(fixed)
    session.flush()
    done = apply_checks(session, case.id)
    assert {r.field_name.split(".")[1] for r in done.restored} == {"total_income", "total_expenses",
                                                                   "exceptional_items"}
    assert all(r.confidence == Confidence.HIGH and r.note is None for r in done.restored)
    assert done.resolved == 1 and not open_checks(session, case)


def test_the_printed_label_of_the_exceptional_line_decides_its_direction(session, case):
    statement(session, case, pbt="689.60", exceptional_label="Exceptional income")      # a gain: added
    out = apply_checks(session, case.id)
    assert any(r.check_id == "income_to_pbt" and r.status.value == "Pass" for r in out.results)
    assert not out.lowered and not out.raised


def test_a_reviewer_confirmed_value_is_never_lowered(session, case):
    statement(session, case, pbt="689.60", income_status=ValidationStatus.REVIEWER_CONFIRMED)
    out = apply_checks(session, case.id)
    assert "financial.total_income" not in {r.field_name for r in out.lowered}
    assert bands(session, case)["total_income"].confidence == Confidence.HIGH


def test_the_resolver_does_not_undo_a_lowering():
    assert split_lowered("Low: accounting check failed (income_to_pbt) | two pages agree") == (True, "two pages agree")
    assert split_lowered("Conflicting values; suggested ...") == (False, "Conflicting values; suggested ...")
    assert split_lowered(None) == (False, None)
