"""Method B (s4_extract/vision_reader.py): the model's transcription goes through method A's mapping; boxes come
from the text layer; refused calls and bad JSON read nothing."""

from datetime import date
from decimal import Decimal

from app.llm.adapter import LLMError, ProviderReply
from app.models.enums import ReportingBasis
from app.pipeline.s4_extract import vision_reader as vr
from app.pipeline.s4_extract.period_basis import BasisStatement

D = Decimal
C = ReportingBasis.CONSOLIDATED
STATEMENTS = [BasisStatement(date(2025, 3, 31), C, 329, "audited consolidated financial statements ... 2025"),
              BasisStatement(date(2026, 3, 31), C, 329, "audited consolidated financial statements ... 2026")]
READ = {"tables": [{
    "title": "Restated Consolidated Statement of Profit and Loss", "unit_note": "(₹ in million)",
    "columns": [["For the year ended", "March 31, 2026"], ["For the year ended", "March 31, 2025"]],
    "rows": [{"label": "Income", "cells": ["", ""]},
             {"label": "Revenue from operations", "cells": ["3,626.48", "4,690.80"]},
             {"label": "Other income", "cells": ["91.04"]},                          # ragged: never re-aligned
             {"label": "Restated profit for the year", "cells": ["508.80", "727.57"]}]}]}


def words(*lines, y0=100.0):
    out = []
    for n, line in enumerate(lines):
        x, y = 50.0, y0 + 14 * n
        for k, w in enumerate(line.split()):
            out.append((x, y, x + 6 * len(w), y + 10, w, n, 0, k))
            x += 6 * len(w) + 8
    return out


WORDS = words("Revenue from operations 3,626.48 4,690.80", "Restated profit for the year 508.80 727.57")


def test_the_transcription_maps_through_method_a_into_rupees_with_periods_and_boxes_from_the_text_layer():
    res = vr.read_page(READ, 331, WORDS, STATEMENTS)
    got = {(c.field_name, c.period.label): c for c in res.candidates}
    rev = got[("financial.revenue_from_operations", "FY26")]
    assert rev.value == D("3626480000") and rev.basis == C and rev.unit_as_printed == "₹ million"
    assert rev.raw_text == "3,626.48" and rev.page_index == 331
    x0, y0, x1, y1 = rev.bbox
    assert (y0, y1) == (100.0, 110.0) and x0 > 150                              # the figure, not the label
    assert got[("financial.revenue_from_operations", "FY25")].bbox[0] > x1       # the second figure of the line
    assert got[("financial.pat", "FY26")].value == D("508800000")
    assert not [c for c in res.candidates if c.raw_text == "91.04"]             # the ragged row gave nothing


def test_a_figure_not_on_the_label_line_or_reading_differently_has_no_box():
    other = words("Revenue from operations 3,626.84 4,690.80", "Restated profit for the year 508.80 727.57")
    res = vr.read_page(READ, 331, other, STATEMENTS)
    rev = next(c for c in res.candidates if c.field_name == "financial.revenue_from_operations"
               and c.period.label == "FY26")
    assert rev.bbox is None and "citation box not placed on the text layer" in rev.notes
    assert vr.locate(WORDS, "Revenue from operations", "4,690.80", 1) is None   # column 1 reads 3,626.48


def test_no_unit_note_on_a_currency_table_gives_issues_never_an_assumed_unit():
    bare = {"tables": [{**READ["tables"][0], "unit_note": ""}]}
    res = vr.read_page(bare, 331, WORDS, STATEMENTS)
    assert not res.candidates and any("no currency unit note" in i.reason for i in res.issues)


class Scripted:
    name = "scripted"

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def model_for(self, req):
        return "vision"

    def complete_json(self, req, system):
        self.requests.append(req)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ProviderReply(answer, "vision")


def _pdf():
    import pymupdf

    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 72), "Revenue from operations 3,626.48 4,690.80", fontname="helv")
    return doc.tobytes()


def test_one_request_per_page_with_only_the_image_and_a_failed_page_reads_nothing():
    pdf = _pdf()
    bad = {"tables": "not a list"}
    provider = Scripted(READ, bad, bad, LLMError("provider down"))
    pages = vr.read_document(pdf, [2, 0, 1], {0: WORDS}, STATEMENTS, confidentiality="Public",
                             only_by_page={}, provider=provider)
    assert [p.page_index for p in pages] == [0, 1, 2]
    assert pages[0].result.candidates and pages[0].note is None and pages[0].log["provider"] == "scripted"
    assert "after a retry" in pages[1].note and not pages[1].result.candidates           # invalid twice
    assert "provider down" in pages[2].note and not pages[2].result.candidates
    first = provider.requests[0]
    assert len(first.images) == 1 and first.images[0][:4] == b"\x89PNG" and first.confidentiality == "Public"
    assert "3,626.48" not in "".join(first.data_blocks)                       # never the text layer's figures
    assert vr.render(pdf, 0) == vr.render(pdf, 0)                             # same bytes: same cache key


def test_a_confidential_document_is_refused_for_groq_before_any_call():
    from app.llm.providers.groq import GroqProvider

    pages = vr.read_document(_pdf(), [0], {}, STATEMENTS, confidentiality="Confidential", only_by_page={},
                             provider=GroqProvider(api_key="test", vision_model="v", text_model="t"))
    assert pages[0].note and "Confidential" in pages[0].note and not pages[0].result.candidates


def test_a_blank_notes_cell_and_a_repeated_value_still_place_each_figure_in_its_own_column():
    read = {"tables": [{"title": "Restated Consolidated Statement of Profit and Loss", "unit_note": "(₹ in million)",
                        "columns": [["Notes"], ["For the year ended", "March 31, 2026"],
                                    ["For the year ended", "March 31, 2025"]],
                        "rows": [{"label": "Revenue from operations", "cells": ["", "4,690.80", "4,690.80"]},
                                 {"label": "Restated profit for the year", "cells": ["27", "508.80", "727.57"]}]}]}
    ws = words("Revenue from operations 4,690.80 4,690.80", "Restated profit for the year 27 508.80 727.57")
    got = {(c.field_name, c.period.label): c.bbox for c in vr.read_page(read, 331, ws, STATEMENTS).candidates}
    fy26, fy25 = got[("financial.revenue_from_operations", "FY26")], got[("financial.revenue_from_operations", "FY25")]
    assert fy26 and fy25 and fy26[0] < fy25[0]                              # two boxes, left then right
    assert got[("financial.pat", "FY26")][0] > ws[-3][0]                    # past the note number 27


def test_cash_and_bank_balances_need_the_closing_cash_here_too(monkeypatch):
    """Tonbo's balance sheet prints "Cash and Bank Balances" 71.40 while its cash flow statement ends on 287.74: the table
    reader leaves that line out, and the model's reading of the same page must not bring it back."""
    from app.pipeline import orchestrator
    from app.pipeline.s4_extract import table_reader

    def page(index, title, label, value):
        said = {"tables": [{"title": title, "unit_note": "(₹ in million)", "columns": [["As at March 31, 2026"]],
                            "rows": [{"label": label, "cells": [value]}]}]}
        return vr.PageRead(index, request=None, result=vr.read_page(said, index, [], STATEMENTS))

    def stored(closing):
        pages = [page(91, "Restated Consolidated Balance Sheet", "Cash and Bank Balances", "161.79"),
                 page(95, "Restated Consolidated Statement of Cash Flows", "Cash and cash equivalents at the end of the year",
                      closing)]
        kept = []
        monkeypatch.setattr(vr, "read_document", lambda *a, **k: pages)
        monkeypatch.setattr(table_reader, "store_candidates", lambda s, c, d, result, **k: kept.extend(result.candidates) or kept)
        doc = type("Doc", (), {"file_name": "rhp.pdf", "confidentiality": type("C", (), {"value": "Public"})})
        orchestrator._read_vision(None, None, None, doc, b"", [], [], {}, orchestrator.ExtractionSummary(),
                                  llm_provider="mock", record_llm=False)
        return [c.field_name for c in kept]

    assert "financial.cash_and_equivalents" not in stored("386.32")
    assert "financial.cash_and_equivalents" in stored("161.79")
