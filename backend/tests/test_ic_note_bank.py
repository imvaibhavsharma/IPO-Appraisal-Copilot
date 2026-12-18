"""The IC Note in the DCM desk's layout (s8_generate/ic_note_bank.py): the desk's formats, one basis per financial
column, the same figures as the IPO Summary sheet, and every missing value listed as Not available, never a guess."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from docx import Document as Docx

from app.models.enums import Availability, PeriodType, ReportingBasis, ValidationStatus

D = Decimal
C, S, NA_BASIS = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE, ReportingBasis.NOT_APPLICABLE


def rec(name, value, basis=NA_BASIS, end=None, ptype=None):
    return SimpleNamespace(field_name=name, value=value, reporting_basis=basis, period_end=end, period_type=ptype,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           record_id=uuid.uuid4(), source_document_id=None, page_label=None, page_index=None,
                           unit=None)


def ctx(fields=(), metrics=(), v=None, tests=()):
    from app.pipeline.s8_generate.ic_note_bank import Ctx

    frozen = SimpleNamespace(fields=list(fields), metrics=list(metrics), tests=list(tests))
    return Ctx(frozen, {}, v or {}, "Example Issuer Limited", {}, {"to": "Investment Committee",
                                                                    "from": "Treasury Front Office"},
               datetime(2026, 10, 17, 9, 0), "Eligible subject to conditions")


def test_the_desks_formats():
    from app.pipeline.s8_generate.ic_note_bank import amt, amt_signed, long_date, pct2, plain, short_date

    assert long_date(date(2026, 10, 17)) == "17th October 2026" and long_date(datetime(2026, 10, 1, 9)) == \
        "1st October 2026"
    assert [long_date(date(2026, 1, d)).split()[0] for d in (2, 3, 11, 12, 13, 21, 22, 23)] == \
        ["2nd", "3rd", "11th", "12th", "13th", "21st", "22nd", "23rd"]
    assert short_date(date(2026, 9, 30)) == "30th Sep 2026"
    assert amt(D("1234.5")) == "1,234.50" and amt(None) == "Not available"
    assert amt_signed(D("-17.733")) == "(17.73)" and pct2(D("-0.36206"), signed=True) == "(36.21%)"
    assert pct2(D("0.212527")) == "21.25%" and plain(D("5.00")) == "5"


def test_each_financial_column_is_one_basis_and_a_year_only_on_the_other_basis_says_so():
    from app.pipeline.s8_generate.ic_note_bank import _fin_columns

    rev = "financial.revenue_from_operations"
    fields = [rec(rev, D("360000000"), C, date(2026, 6, 30), PeriodType.STUB),
              rec(rev, D("3600000000"), C, date(2026, 3, 31), PeriodType.FULL_YEAR),
              rec(rev, D("4600000000"), C, date(2025, 3, 31), PeriodType.FULL_YEAR),
              rec(rev, D("4200000000"), S, date(2025, 3, 31), PeriodType.FULL_YEAR),
              rec(rev, D("4200000000"), S, date(2024, 3, 31), PeriodType.FULL_YEAR)]
    cols = _fin_columns(ctx(fields))
    assert [h for _, _, h in cols] == ["June 30, 2026", "2026", "2025", "2024 (Standalone)"]
    assert [b for _, b, _ in cols] == [C, C, C, S]                                # never mixed within a column


def test_the_limits_table_quotes_the_summary_sheet_and_lists_what_is_missing():
    from app.pipeline.s8_generate.ic_note_bank import Out, limits

    v = {"B72": "20% of Paid-up capital & Reserves (100 crs)", "C72": D("20"), "D72": D("5"), "E72": D("15"),
         "F72": D("3"), "B74": "10% of Networth (90 crs)", "C74": D("9"), "E74": D("9"), "F74": D("3"),
         "B75": "15% of Networth (90 crs)", "C75": D("13.5"), "D75": None, "E75": None, "F75": D("3"),
         "B77": "Not available", "C77": None, "D77": D("0"), "E77": None}
    doc, out = Docx(), Out()
    limits(doc, ctx(v=v), {}, out)
    t = doc.tables[0]
    assert [c.text for c in t.rows[1].cells] == ["Regulatory Limit: Direct Capital Market Exposure Limit:",
                                                 "20% of Paid-up capital & Reserves (100 crs)", "20.00", "5.00",
                                                 "15.00", "3.00"]
    assert t.rows[3].cells[3].text == "" and t.rows[6].cells[5].text == "NA"     # the desk's blank and NA cells
    gaps = [p.text for p in doc.paragraphs if p.text.endswith("[Not available]")]
    assert "Total main-board limit: current exposure: Not available  [Not available]" in gaps
    assert "SME IPO limit: Not available  [Not available]" in gaps
    assert "Calculated" in out.tags


def test_the_strengths_are_the_rhps_headings_cited_and_no_narrative_is_not_a_gap():
    from app.pipeline.s8_generate.ic_note_bank import Out, strengths

    items = [{"text": "Leading provider with proprietary technology", "page_index": 257},
             {"text": "Sound financials with healthy performance", "page_index": 261}]
    doc, out = Docx(), Out()
    strengths(doc, ctx([rec("issuer.strengths", items)]), {}, out, None)
    texts = [p.text for p in doc.paragraphs]
    assert texts[:2] == ["Leading provider with proprietary technology  [Extracted]",
                         "Sound financials with healthy performance  [Extracted]"]
    assert "PDF pages 258-262" in texts[2] and texts[3].startswith("AI elaboration not generated")
    assert not any(t.endswith("[Not available]") for t in texts) and {"Extracted", "AI narrative"} <= out.tags
    doc, out = Docx(), Out()
    strengths(doc, ctx(), {}, out, None)                                          # no headings read: a gap
    assert any(p.text.endswith("[Not available]") for p in doc.paragraphs)


def test_values_are_the_summary_sheets_own_figures():
    from app.pipeline.s8_generate import bank_sheets

    fields = [rec("issue.price_band_upper", D("700")), rec("issue.price_band_lower", D("665")),
              rec("issue.ofs_shares", D("1000000")), rec("issue.fresh_issue_amount", D("0"))]
    v = bank_sheets.values(SimpleNamespace(fields=fields, metrics=[], tests=[]))[bank_sheets.SUMMARY]
    assert v["A5"] == "Issue Size (In Crs)" and v["B19"] == D("700") and v["C7"] == D("1000000")
    assert v["B7"] == D("1000000") * D("700") / D("10000000")                    # =(C7*B$19/10000000)
    assert v["C6"] is None and v["C5"] is None                                   # no fresh issue shares metric


def test_the_policy_guidelines_are_worded_from_the_rules_own_thresholds():
    from app.pipeline.s8_generate.ic_note_bank import guideline

    def t(rule, threshold, desc="the rule"):
        return SimpleNamespace(rule_id=rule, threshold=threshold, rule_description=desc)

    assert guideline(t("R1", {"operator": "rating_at_least", "rating": "BBB-", "outlook_in": ["Stable"]})) == \
        "Minimum “BBB-” with stable outlook"
    assert guideline(t("R2", {"operator": "gte", "value": "20000000000", "unit": "INR"})) == "Minimum Rs. 2,000 crs"
    assert guideline(t("R6", {"operator": "lte", "value": "500000000", "unit": "INR"})) == "Maximum Rs. 50 crs"
    assert guideline(t("R4", {"operator": "gte", "value": "0.10"})) == "Minimum 10% post issue capital"
    assert guideline(t("R3", {"operator": "all_gt", "value": "0"}, "Profitable in each of the last 3 years")) == \
        "Profitable in each of the last 3 years"
