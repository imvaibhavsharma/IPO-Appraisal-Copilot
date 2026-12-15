"""Cross-checks of the bank's own figures (s7_policy/bank_figures.py), synthetic values only."""

from datetime import UTC, datetime
from decimal import Decimal

from app.models.enums import ExceptionStatus, ExceptionType, Severity
from app.pipeline.s7_policy.bank_figures import CME, NET_WORTH, findings, record

CR = Decimal("10000000")


def test_cme_figures_that_differ_are_medium_and_an_implied_net_worth_off_by_more_than_one_pct_is_low():
    values = {"bank.cme_portfolio_tentative": 1500 * CR, "bank.cme_reported": 600 * CR, "bank.net_worth": 9000 * CR}
    got = {f.kind: f for f in findings(values, implied_net_worth=Decimal("9230.77") * CR)}
    assert got[CME].severity == Severity.MEDIUM and "₹1,500.00 crore" in got[CME].description
    assert "includes pending IPO amounts" in got[CME].description and "₹600.00 crore" in got[CME].description
    assert got[NET_WORTH].severity == Severity.LOW and "₹9,230.77 crore" in got[NET_WORTH].description
    close = {"bank.cme_portfolio_tentative": 600 * CR, "bank.cme_reported": Decimal("601") * CR,
             "bank.net_worth": 9000 * CR}
    assert findings(close, implied_net_worth=9050 * CR) == []                  # within tolerance: nothing
    assert findings({"bank.cme_reported": 600 * CR}, None) == []              # one figure alone: nothing


def test_raised_once_non_blocking_and_resolved_when_the_figures_change(session):
    from app.models.case import Case
    from app.models.enums import IpoType

    c = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
             appraisal_as_of=datetime(2026, 10, 14, tzinfo=UTC))
    session.add(c)
    session.flush()
    values = {"bank.cme_portfolio_tentative": 1500 * CR, "bank.cme_reported": 600 * CR}
    (exc,) = record(session, c.id, findings(values, None))
    assert exc.type == ExceptionType.POLICY_UNCERTAINTY and not exc.blocking and not exc.clear_before_final
    assert record(session, c.id, findings(values, None)) == []                 # once while open
    (new,) = record(session, c.id, findings({**values, "bank.cme_reported": 700 * CR}, None))
    from app.models.exception import ExceptionRecord

    old = session.query(ExceptionRecord).filter_by(record_id=exc.record_id).order_by(
        ExceptionRecord.version.desc()).first()
    assert old.status == ExceptionStatus.RESOLVED and "changed" in old.rationale and new.record_id != exc.record_id
