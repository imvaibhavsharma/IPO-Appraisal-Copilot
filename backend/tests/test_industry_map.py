"""Issuer industry (RHP wording) to the bank's industry category (s4_extract/industry_map.py, catalogue/industry_map.yaml)."""

import uuid
from types import SimpleNamespace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from app.pipeline.s4_extract import exposure
from app.pipeline.s4_extract.industry_map import AMBIGUOUS, MAPPED, UNMAPPED, load_map, map_industry

REPO = Path(__file__).resolve().parents[2]
SIM = REPO / "data" / "simulated"
CATEGORIES = ["Defence and Aerospace", "Electronics and Electrical Equipment", "Banking and Financial Services",
              "Information Technology Services", "Pharmaceuticals"]
AS_OF = datetime(2026, 10, 14, 3, 30, tzinfo=UTC)


def test_the_catalogue_table_is_simulated_versioned_and_names_only_the_banks_categories():
    table = load_map()
    assert table.simulated and table.version.startswith("SIM-")
    assert table.rows and {r.category for r in table.rows} <= set(CATEGORIES)


def test_defence_electronics_matches_two_categories_so_it_is_ambiguous_never_picked():
    out = map_industry("defence electronics", load_map(), CATEGORIES)
    assert out.status == AMBIGUOUS and out.category is None
    assert [(m.phrase, m.category) for m in out.matches] == [("defence", "Defence and Aerospace"),
                                                             ("electronics", "Electronics and Electrical Equipment")]
    assert "R6 stays Manual review" in out.reason and "Defence and Aerospace" in out.reason


def test_one_category_is_mapped_whole_words_singular_or_plural_and_no_match_is_unmapped():
    table = load_map()
    out = map_industry("pharmaceutical formulations", table, CATEGORIES)
    assert (out.status, out.category, out.matches[0].phrase) == (MAPPED, "Pharmaceuticals", "pharmaceutical")
    assert map_industry("speciality chemicals", table, CATEGORIES).status == UNMAPPED
    assert map_industry("aerospace components", table, CATEGORIES).category == "Defence and Aerospace"
    assert map_industry("indefensible", table, CATEGORIES).status == UNMAPPED                # whole words only
    missing = map_industry("pharmaceutical formulations", table, ["Defence and Aerospace"])
    assert missing.status == UNMAPPED and "not an industry row of the bank's exposure summary" in missing.reason


def _summary():
    return exposure.read_exposure((SIM / "exposure_summary.csv").read_bytes(), "exposure_summary.csv")


def test_bank_fields_read_the_mapped_category_and_store_it_cited_to_its_row():
    found = exposure.bank_fields(_summary(), None, issuer="Tonbo Imaging India Limited",
                                 industry="aerospace components", group=None, as_of=AS_OF, industry_map=load_map())
    (cat,) = [c for c in found.candidates if c.field_name == "bank.industry_category"]
    assert cat.value == "Defence and Aerospace" and cat.cells[0].raw == "Defence and Aerospace"
    assert "'aerospace components'" in cat.raw_text and "'aerospace'" in cat.raw_text and "SIM-" in cat.raw_text
    util = next(c for c in found.candidates if c.field_name == "bank.industry_utilisation")
    assert util.value == Decimal("180000000") and found.industry_mapping.status == MAPPED


def test_ambiguous_industry_gives_no_industry_fields_and_a_reviewer_pick_is_used_as_is():
    amb = exposure.bank_fields(_summary(), None, issuer="Tonbo Imaging India Limited",
                               industry="defence electronics", group=None, as_of=AS_OF, industry_map=load_map())
    assert amb.industry_mapping.status == AMBIGUOUS
    assert not [c for c in amb.candidates if c.field_name.startswith("bank.industry")]
    assert any("ambiguous" in i for i in amb.issues)
    picked = exposure.bank_fields(_summary(), None, issuer="Tonbo Imaging India Limited",
                                  industry="defence electronics", group=None, as_of=AS_OF, industry_map=load_map(),
                                  industry_category="Defence and Aerospace")
    assert picked.industry_mapping is None                                       # the reviewer's pick, not mapped
    assert not [c for c in picked.candidates if c.field_name == "bank.industry_category"]
    assert next(c for c in picked.candidates if c.field_name == "bank.industry_utilisation").value == \
        Decimal("180000000")


def test_an_ambiguous_mapping_raises_one_policy_uncertainty_resolved_once_the_category_is_known(session):
    from app.models.case import Case
    from app.models.enums import ExceptionStatus, ExceptionType, IpoType
    from app.models.exception import ExceptionRecord
    from app.pipeline.s4_extract.industry_map import record_outcome

    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test")
    session.add(case)
    session.flush()
    out = map_industry("defence electronics", load_map(), CATEGORIES)
    for _ in range(2):
        record_outcome(session, case.id, out, industry_record=None)
    (exc,) = session.query(ExceptionRecord).all()
    assert exc.type == ExceptionType.POLICY_UNCERTAINTY and exc.status == ExceptionStatus.OPEN and exc.blocking
    assert "defence electronics" in exc.description and "R6" in exc.description
    record_outcome(session, case.id, None, industry_record=None, category="Defence and Aerospace")
    last = max(session.query(ExceptionRecord).filter_by(record_id=exc.record_id), key=lambda e: e.version)
    assert last.status == ExceptionStatus.RESOLVED and "Defence and Aerospace" in last.rationale


def test_an_equivalent_ambiguity_resolves_the_open_exception_with_its_note_and_is_audited(session):
    from app.models.audit_event import AuditEvent
    from app.models.case import Case
    from app.models.enums import ExceptionStatus, IpoType
    from app.models.exception import ExceptionRecord
    from app.pipeline.s4_extract.industry_map import EQUIVALENT, record_outcome

    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test")
    session.add(case)
    session.flush()
    out = map_industry("defence electronics", load_map(), CATEGORIES)
    record_outcome(session, case.id, out, industry_record=None)                 # raised while ambiguous
    out.status, out.reason = EQUIVALENT, "neither has an existing holding: same outcome"
    record_outcome(session, case.id, out, industry_record=None)
    versions = session.query(ExceptionRecord).all()
    last = max(versions, key=lambda e: e.version)
    assert last.status == ExceptionStatus.RESOLVED and last.rationale == out.reason
    assert last.resolution["action"] == "equivalent"
    record_outcome(session, case.id, out, industry_record=None)                 # nothing new is raised
    assert len(session.query(ExceptionRecord).all()) == len(versions)
    field = SimpleNamespace(record_id=uuid.uuid4(), version=1)                   # linked to the industry record
    record_outcome(session, case.id, out, industry_record=field)
    session.flush()
    events = session.query(AuditEvent).filter_by(action="industry.equivalent").all()
    assert len(events) == 3 and events[-1].record_id == field.record_id
