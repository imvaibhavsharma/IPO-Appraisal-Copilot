"""The IPO Working's first two sheets in the DCM desk's layout (s8_generate/bank_sheets.py). Figures are the Tonbo
RHP's public ones; the desk's working is the layout reference."""

import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

D = Decimal


@pytest.fixture
def case(session):
    from app.models.case import Case
    from app.models.enums import Availability, Confidence, IpoType, PeriodType, ReportingBasis, ValidationStatus
    from app.models.extracted_field import ExtractedField

    c = Case(issuer_name="Tonbo Imaging India Limited", ipo_type=IpoType.MAINBOARD, created_by="test",
             appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(c)
    session.flush()

    def add(key, value, unit=None, basis=ReportingBasis.NOT_APPLICABLE, period=None):
        f = ExtractedField(case_id=c.id, field_name=key, unit=unit, reporting_basis=basis,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=5, page_label="1")
        if period:
            f.period_type, f.period_start, f.period_end, f.period_months, f.period_label = (
                PeriodType.FULL_YEAR, date(period - 1, 4, 1), date(period, 3, 31), 12, f"FY{period % 100}")
        f.value = value
        session.add(f)

    add("issuer.legal_name", "Tonbo Imaging India Limited")
    add("issuer.nse_symbol", "TONBO")
    add("issue.type", "ofs")
    add("issue.price_band_lower", D("665"), "INR_per_share")
    add("issue.price_band_upper", D("700"), "INR_per_share")
    add("issue.ofs_shares", D("12174046"), "shares")
    add("issue.fresh_issue_amount", D("0"), "INR")
    add("valuation.gmp_per_share", D("300"), "INR_per_share")                  # a test value, not a market figure
    add("issue.face_value", D("2"), "INR_per_share")
    add("issue.lot_size", D("21"), "shares")
    add("issue.employee_discount", D("65"), "INR_per_share")
    add("issue.employee_reservation_shares", D("14000"), "shares")
    add("issue.qib_pct", D("0.50"), "ratio")
    add("issue.nib_pct", D("0.15"), "ratio")
    add("issue.retail_pct", D("0.35"), "ratio")
    add("issue.bid_open", date(2026, 10, 15))
    add("issue.bid_close", date(2026, 10, 19))
    add("issue.refund_date", date(2026, 10, 22))
    add("issue.listing_date", date(2026, 10, 23))
    add("issue.listing_exchanges", ["BSE", "NSE"])
    add("issue.promoter_ofs_shares", D("2299700"), "shares")
    add("shareholding.pre_issue_shares", D("57282100"), "shares")
    add("shareholding.promoter_pre_shares", D("10642300"), "shares")
    add("anchor.total_shares", D("3648013"), "shares")
    for year, rev, pat in ((2024, "4281890000", "685430000"), (2025, "4690800000", "727570000"),
                           (2026, "3626480000", "508800000")):
        add("financial.revenue_from_operations", D(rev), "INR", ReportingBasis.CONSOLIDATED, year)
        add("financial.pat", D(pat), "INR", ReportingBasis.CONSOLIDATED, year)
    session.flush()
    return c


def _build(session, case, monkeypatch, tmp_path, assumptions_extra=None):
    """Run the generate stage, then build the workbook again from its frozen version (with extra assumptions)."""
    from app.core.storage import LocalStorage
    from app.models.case_version import CaseVersion
    from app.pipeline import orchestrator
    from app.pipeline.s8_generate import excel_recalc, excel_working, ic_note
    from app.pipeline.s8_generate.freeze import load_frozen

    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "recalculate", lambda xlsx, timeout=180: None)
    seen: dict = {}
    real = excel_working.build_workbook

    def spy(*a, **kw):
        if assumptions_extra:
            kw["assumptions"] = {**kw["assumptions"], **assumptions_extra}
        out = real(*a, **kw)
        seen.update(kw["expected"])
        return out

    monkeypatch.setattr(excel_working, "build_workbook", spy)
    store = LocalStorage(tmp_path)
    g = orchestrator.run_generate(session, store, case.id, amount_tested=D("5000000000"),
                                  generated_at=datetime(2026, 12, 12, tzinfo=UTC))
    session.flush()
    from openpyxl import load_workbook

    assert session.query(CaseVersion).count() >= 1 and load_frozen
    return load_workbook(io.BytesIO(store.get(g.outputs["xlsx"]))), seen


def test_the_desk_sheets_come_first_in_its_layout_and_figures(session, case, tmp_path, monkeypatch):
    wb, expected = _build(session, case, monkeypatch, tmp_path)
    assert wb.sheetnames[:4] == ["IPO working", "IPO Summary", "Cover", "Key figures"]
    s, w = wb["IPO Summary"], wb["IPO working"]
    labels = {"A2": "Company", "A5": "Issue Size (In Crs)", "A7": "OFS (In Crs)", "A14": "Money Blocked for No. of Days",
              "A19": "Upper Band", "A20": "EPS Annualized For Fy 26", "A21": "P/E at Upper Band", "A43": "Full Book Size",
              "A52": "Investment Policy guidelines", "A71": "Limits", "F28": "Full Book Calculation"}
    assert {k: s[k].value for k in labels} == labels
    assert [s[f"A{r}"].value for r in range(47, 51)] == [25, 50, 75, 100]
    assert [w[f"{c}22"].value for c in "CDEFG"] == [50, 75, 100, 150, 200]
    assert w["A40"].value.strip() == "% Return(Annld.)" and w["A4"].value == "Cost of Borrowing through TREPS"

    def val(sheet, ref):
        return expected[(sheet, ref)]

    assert s["B5"].value == "=(B6+B7)-B8"
    assert val("IPO Summary", "B5") == D("852.09222")                           # 852.18322 OFS less 0.091 discount
    assert val("IPO Summary", "C5") == D("12174046")
    assert val("IPO Summary", "B14") == D(3)                                    # refund date less closing date
    assert round(val("IPO Summary", "B20"), 6) == D("8.882356")                 # FY26 PAT / pre-issue shares
    assert round(val("IPO Summary", "B21"), 4) == D("78.8079")
    assert round(val("IPO Summary", "B22"), 4) == D("74.8675")
    assert val("IPO Summary", "D22") == D("35.00")                              # stop loss 5% of the upper band
    assert val("IPO Summary", "B40") == D("57282100") and val("IPO Summary", "B41") == D("4009.747")
    assert val("IPO Summary", "B64") == D("8342600")                            # promoters less their OFS shares
    assert round(val("IPO Summary", "M67"), 6) == D("0.212528")                 # free float
    assert val("IPO Summary", "B46") == D("500") and val("IPO Summary", "B47") == D("20")   # 500 / 25 times
    assert val("IPO Summary", "K50") == D("5.71")                               # 20 cr / Rs 700 x FV Rs 2, lakh
    assert s["B10"].value.startswith("=DATEVALUE(Inputs!") and val("IPO Summary", "B10") == date(2026, 10, 15)
    assert s["B15"].value == "NSE/ BSE"
    assert s["C55"].value == ("Allotment of max Rs 20.00 cr will get us around max 2.86 Lakh shares FV 5.71 lakhs "
                              "(FV Equity Shares of Rs 2 each assuming oversubscription of 25 times)")
    assert s["B55"].value.startswith("1% post issue Capital: Rs 0.11 crs (Face Value) i.e 0.06 crs shares of FV Rs.2")
    assert s["B55"].value.endswith("(5,72,82,100)")
    assert w["B1"].value == "='IPO Summary'!B2" and val("IPO working", "B1") == "Tonbo Imaging India Limited"
    applied = D("5000000000") / 700                                             # shares applied at the upper band
    assert val("IPO working", "B3") == applied and val("IPO working", "C24") == applied / 50

    for name in ("IPO working", "IPO Summary"):                                  # every formula is reconciled
        for row in wb[name].iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    assert (name, c.coordinate) in expected, (name, c.coordinate, c.value)


def test_cost_of_funds_is_pending_until_the_reviewer_enters_both_rates(session, case, tmp_path, monkeypatch):
    wb, expected = _build(session, case, monkeypatch, tmp_path)
    w = wb["IPO working"]
    assert w["B4"].value is None and w["B5"].value is None and not w["B4"].protection.locked
    assert expected[("IPO working", "D12")] == "Pending" and w["D12"].value.startswith("=IF(COUNT($B$4:$B$5)<2,")
    assert expected[("IPO working", "C40")] == "Pending"
    ret = D("5000000000") / 700 / 50 * 300                                      # 50 times; Rs 300 premium (B27)
    assert expected[("IPO working", "C33")] == ret                             # the return before cost is known

    wb, expected = _build(session, case, monkeypatch, tmp_path / "rates",
                          {"funding.treps_rate": D("0.0650"), "funding.fd_rate_7d": D("0.0350")})
    b12 = D("5000000000") * D("0.95")
    d12 = b12 * D("0.03") * 4 / 365                                              # 4 days: listing less closing
    assert expected[("IPO working", "D12")] == d12
    d13 = D("5000000000") * D("0.05") * D("0.0650") * 2 / 365
    assert round(expected[("IPO working", "D17")], 6) == round(D("5000000000") + d12 + d13, 6)
    c40 = (ret - d12) / ((D("5000000000") + d12 + d13) * 2 / 365)
    assert round(expected[("IPO working", "C40")], 9) == round(c40, 9)


def test_a_missing_record_is_not_available_and_so_is_everything_built_on_it(session, case, tmp_path, monkeypatch):
    from app.models.extracted_field import ExtractedField

    session.query(ExtractedField).filter_by(field_name="anchor.total_shares").delete()
    session.flush()
    wb, expected = _build(session, case, monkeypatch, tmp_path)
    s = wb["IPO Summary"]
    for ref in ("B31", "B30", "B29", "C30", "D31", "K29"):
        assert s[ref].value == "Not available", ref
        assert ("IPO Summary", ref) not in expected
    assert expected[("IPO Summary", "B5")] == D("852.09222")                    # unaffected cells still computed
