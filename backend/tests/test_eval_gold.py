"""scripts/eval_gold.py: coverage, accuracy and citation coverage per gold value."""

import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.models.enums import Availability, ReportingBasis, ValidationStatus

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("eval_gold", REPO / "scripts" / "eval_gold.py")
eval_gold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_gold)
NA, C = ReportingBasis.NOT_APPLICABLE, ReportingBasis.CONSOLIDATED
GOLD = {"fields": {
    "issue.lot_size": {"expected": "21", "source": {"doc": "price_band_ad_en", "pdf_page_index": 0,
                                                    "bbox": [466.5, 679.7, 479.3, 693.7]}},
    "issue.bid_open": {"expected": "2026-10-15", "source": {"doc": "rhp", "pdf_page_index": 1, "bbox": [1, 1, 5, 5]}},
    "issue.brlms": {"expected": ["A Limited", "B Limited"], "source": {"doc": "rhp", "pdf_page_index": 1,
                                                                       "bbox": [1, 1, 5, 5]}},
    "issue.registrar": {"expected": "KFin", "source": {"doc": "rhp", "pdf_page_index": 1, "bbox": [1, 1, 5, 5]}}},
    "financials": {"basis_by_period": {"FY25": "consolidated"}, "source": {"doc": "rhp", "pdf_page_index": 93},
                   "financial.pat": {"values": {"FY25": {"expected": "727570000", "bbox": [1, 1, 5, 5]}}}}}


def rec(field, value, doc, page, bbox, basis=NA, period=None, status=ValidationStatus.EXTRACTED):
    return SimpleNamespace(field_name=field, reporting_basis=basis, period_label=period, value=value,
                           availability=Availability.AVAILABLE, validation_status=status,
                           source_document_id=doc, page_index=page, bbox=bbox)


def test_scores_value_equality_by_type_and_citation_by_document_page_and_box():
    records = [rec("issue.lot_size", Decimal("21"), "ad", 0, [466.6, 679.7, 479.3, 693.7]),
               rec("issue.bid_open", date(2026, 10, 15), "rhp", 2, [1, 1, 5, 5]),            # wrong page
               rec("issue.brlms", ["B Limited", "A Limited"], "rhp", 1, [1, 1, 5, 5]),        # order ignored
               rec("financial.pat", Decimal("727570000.00"), "rhp", 93, [2, 2, 3, 3], C, "FY25"),
               rec("issue.registrar", None, None, None, None, status=ValidationStatus.CONFLICT)]
    rows = {r.gold.field: r for r in eval_gold.score(records, {"ad": "price_band_ad_en", "rhp": "rhp"}, GOLD)}
    assert rows["issue.lot_size"].cited and rows["financial.pat"].cited and rows["issue.brlms"].correct
    assert rows["issue.bid_open"].correct and not rows["issue.bid_open"].cited
    assert not rows["issue.registrar"].resolved                                    # a Conflict is not resolved
    line = eval_gold.summary(list(rows.values()))
    assert line == ("eval_gold: coverage 4/5 (80%), accuracy 4/5 (80%) (of resolved 4/4 (100%)), "
                    "citation 3/4 (75%)")
    assert "| issue.lot_size |" in eval_gold.markdown(list(rows.values()))
