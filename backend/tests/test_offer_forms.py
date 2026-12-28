"""The IPO Working for every form an offer takes, recalculated in LibreOffice: one formula cell that differs from Python
blocks the export of the whole case. The figures are made up; the forms are those of filed RHPs: a fresh issue only, both
parts and the reservations stated in rupees, a loss-making issuer with a negative net worth, a NIB portion that is not
15%, no comparable listed company, peers without a printed average, and no anchor filing yet."""

import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.enums import (Availability, Confidence, ExceptionType, IpoType, PeriodType, ReportingBasis,
                              ValidationStatus)
from app.pipeline.s8_generate.excel_recalc import soffice_path
from app.pipeline.s8_generate.excel_working import KEY_FIGURES, label

D = Decimal
CONS, NONE = ReportingBasis.CONSOLIDATED, ReportingBasis.NOT_APPLICABLE

COMMON = {"issuer.legal_name": "Example Limited", "issue.price_band_lower": D("100"), "issue.price_band_upper": D("105"),
          "issue.lot_size": D("140"), "issue.face_value": D("10"), "issue.qib_pct": D("0.50"), "issue.nib_pct": D("0.15"),
          "issue.retail_pct": D("0.35"), "issue.bid_open": date(2026, 12, 4), "issue.bid_close": date(2026, 12, 8),
          "issue.refund_date": date(2026, 12, 10), "issue.listing_date": date(2026, 12, 11),
          "issue.listing_exchanges": ["BSE", "NSE"], "shareholding.pre_issue_shares": D("146019175"),
          "shareholding.promoter_pre_shares": D("60000001"), "valuation.no_listed_peers": "yes"}
NO_SALE = ("issue.ofs_shares", "issue.ofs_amount", "issue.promoter_ofs_shares", "issue.promoter_ofs_amount")
NOT_RESERVED = ("issue.employee_reservation_shares", "issue.employee_reservation_amount", "issue.employee_discount",
                "issue.shareholder_reservation_shares", "issue.shareholder_reservation_amount")
PEER = {"basis": "Consolidated", "revenue_inr_mn": "1200.5", "face_value": "10", "price": "250", "price_as_on": "2026-11-27",
        "eps_basic": "9.1", "eps_diluted": "9.1", "ronw_pct": "12.5", "nav": "88.2"}

FORMS = {
    "fresh issue only, in shares": (
        {"issue.type": "fresh", "issue.fresh_issue_shares": D("5399200"), "issue.reservations": "none"},
        (*NO_SALE, *NOT_RESERVED, "valuation.peers")),
    "both parts and the reservations in rupees": (
        {"issue.type": "both", "issue.fresh_issue_amount": D("2000000000"), "issue.ofs_amount": D("1500000000"),
         "issue.promoter_ofs_amount": D("700000000"), "issue.reservations": "employees_and_shareholders",
         "issue.employee_reservation_amount": D("50000000"), "issue.employee_discount": D("5"),
         "issue.shareholder_reservation_amount": D("120000000")}, ("valuation.peers",)),
    "a loss and a negative net worth": (
        {"issue.type": "both", "issue.fresh_issue_amount": D("2000000000"), "issue.ofs_shares": D("26437236"),
         "issue.promoter_ofs_shares": D("8700000"), "issue.qib_pct": D("0.75"), "issue.retail_pct": D("0.10"),
         "issue.reservations": "none"}, (*NOT_RESERVED, "valuation.peers")),
    "a NIB portion of 29%": (
        {"issue.type": "both", "issue.fresh_issue_shares": D("21200000"), "issue.ofs_shares": D("5200000"),
         "issue.promoter_ofs_shares": D("5200000"), "issue.qib_pct": D("0.01"), "issue.nib_pct": D("0.29"),
         "issue.retail_pct": D("0.70"), "issue.reservations": "employees", "issue.employee_reservation_shares": D("100000"),
         "issue.employee_discount": D("10")}, (*NOT_RESERVED[3:], "valuation.peers")),
    "peers without a printed average": (
        {"issue.type": "ofs", "issue.fresh_issue_amount": D(0), "issue.ofs_shares": D("12174046"),
         "issue.promoter_ofs_shares": D("2299700"), "issue.reservations": "none", "valuation.no_listed_peers": None,
         "valuation.peers": [{"name": "Peer One Limited", "pe": "27.47", **PEER},
                             {"name": "Peer Two Limited", "pe": None, **PEER}]}, NOT_RESERVED),
}


def filed(session, form):
    from app.models.case import Case
    from app.models.extracted_field import ExtractedField

    c = Case(issuer_name="Example Limited", ipo_type=IpoType.MAINBOARD, created_by="test",
             appraisal_as_of=datetime(2026, 12, 3, 3, 30, tzinfo=UTC))
    session.add(c)
    session.flush()

    def add(key, value, basis=NONE, end=None, availability=Availability.AVAILABLE):
        full = end is not None and not key.endswith(("equity", "net_worth", "share_capital", "borrowings", "equivalents"))
        unit = ("INR_per_share" if key.endswith(("_lower", "_upper", "discount", "face_value")) else
                "shares" if key.endswith(("shares", "lot_size")) else "INR" if isinstance(value, Decimal) else None)
        f = ExtractedField(case_id=c.id, field_name=key, reporting_basis=basis, availability=availability, unit=unit,
                           validation_status=ValidationStatus.EXTRACTED, confidence=Confidence.MEDIUM, created_by="test",
                           page_index=5, page_label="1")
        if end:
            f.period_type, f.period_end = PeriodType.FULL_YEAR if full else PeriodType.AS_ON, date(end, 3, 31)
            f.period_start, f.period_months = (date(end - 1, 4, 1), 12) if full else (None, None)
            f.period_label = f"FY{end % 100}" if full else f"As at 31-Mar-{end}"
        f.value = value
        session.add(f)

    values, not_applicable = FORMS[form]
    for key, value in {**COMMON, **values}.items():
        if value is not None:
            add(key, value)
    for key in not_applicable:
        add(key, None, availability=Availability.NOT_APPLICABLE)
    add("valuation.peer_pe_average", None, availability=Availability.NOT_AVAILABLE_NON_CRITICAL)
    loss = form.startswith("a loss")
    for n, end in enumerate((2024, 2025, 2026)):
        pat, equity = (D("-1140740000"), D("-5728080000")) if loss else (D("431580000") + n, D("1934450000") + n)
        for key, value in {"revenue_from_operations": D("5477690000") + n, "total_income": D("5590760000") + n, "pat": pat,
                           "pbt": pat, "ebitda": pat + D("42020000"), "finance_cost": D("28610000"), "cfo": pat,
                           "other_income": D("113070000"), "total_equity": equity, "net_worth": equity,
                           "equity_share_capital": D("10120000"), "other_equity": equity - D("10120000"),
                           "current_borrowings": D("51300000"), "non_current_borrowings": D(0),
                           "cash_and_equivalents": D("99120000")}.items():
            add(f"financial.{key}", value, CONS, end)
    session.flush()
    return c


@pytest.mark.skipif(soffice_path() is None, reason="LibreOffice not installed")
@pytest.mark.parametrize("form", FORMS)
def test_the_workbook_of_every_offer_form_recalculates_to_the_engines_figures(session, tmp_path, monkeypatch, form):
    from openpyxl import load_workbook

    from app.core.storage import LocalStorage
    from app.models.exception import ExceptionRecord
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import ic_note

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    case, store = filed(session, form), LocalStorage(tmp_path)
    g = orchestrator.run_generate(session, store, case.id, amount_tested=D("3750000000"),
                                  generated_at=datetime(2026, 12, 3, tzinfo=UTC))
    session.flush()
    wrong = [e.description for e in session.query(ExceptionRecord).filter_by(type=ExceptionType.EXCEL_MISMATCH)]
    assert not wrong, wrong
    assert any("formula cells match Python" in n for n in g.notes), g.notes
    book = load_workbook(io.BytesIO(store.get(g.outputs["xlsx"])))
    s = book["IPO Summary"]
    nib = ("=I3*2/3", "=I3/3") if "29%" in form else ("=C5*10%", "=C5*5%")
    assert (s["K3"].value, s["K4"].value, s["M5"].value) == (*nib, "=K5=I3")
    # the key figures list the parts of the offer in the form the RHP states them, and the last full year's profit
    rows = {str(r[0].value) for r in book[KEY_FIGURES].iter_rows(max_col=1)}
    for key in ("issue.fresh_issue_shares", "issue.fresh_issue_amount", "issue.ofs_amount"):
        assert (label(key) in rows) == (FORMS[form][0].get(key) is not None), (key, rows)
    assert label("financial.pat") + ", FY26" in rows
