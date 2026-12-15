"""Market snapshots against the appraisal as-of time (s5_validate/snapshots.py, design §3, §9.2, §16.5): data
published after it is Post-decision and excluded from analysis; data older than the configured age is Stale; a
snapshot with no data timestamp is judged on its retrieval time and says so; an unapproved source is excluded."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

AS_OF = datetime(2026, 10, 14, 4, 0, tzinfo=UTC)


@pytest.fixture
def case(session, tmp_path):
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.models.snapshot import Snapshot
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest

    store = LocalStorage(tmp_path)
    c = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test", appraisal_as_of=AS_OF)
    session.add(c)
    session.flush()

    def snap(name, data_as_of, retrieved_at, approved=True):
        doc = ingest(session, store, f"{name} page".encode() + b" " * 64,
                     DocumentMeta(f"{name}.txt", DocumentType.APPROVED_SNAPSHOT, Confidentiality.PUBLIC,
                                  source_owner=name),
                     uploaded_by="test", case_id=c.id).document
        s = Snapshot(case_id=c.id, document_id=doc.id, source_name=name, data_as_of=data_as_of,
                     retrieved_at=retrieved_at, captured_by="test", approved_source=approved)
        session.add(s)
        session.flush()
        return s

    c.snaps = {
        "fresh": snap("fresh", AS_OF - timedelta(hours=2), AS_OF - timedelta(hours=1)),
        "after": snap("after", AS_OF + timedelta(days=1), AS_OF + timedelta(days=1)),
        "old": snap("old", AS_OF - timedelta(days=3), AS_OF - timedelta(days=3)),
        "undated_old": snap("undated_old", None, AS_OF - timedelta(days=2)),
        "undated_later": snap("undated_later", None, AS_OF + timedelta(days=60)),
        "unapproved": snap("unapproved", AS_OF - timedelta(hours=2), AS_OF - timedelta(hours=1), approved=False),
    }
    return c


def test_each_snapshot_is_flagged_against_the_as_of_time(session, case):
    from app.models.audit_event import AuditEvent
    from app.models.enums import ExceptionType, Severity
    from app.pipeline.s5_validate.snapshots import flag_snapshots

    raised = flag_snapshots(session, case.id, stale_hours=24)
    s = case.snaps
    assert (s["fresh"].stale, s["fresh"].post_decision) == (False, False)
    assert (s["after"].stale, s["after"].post_decision) == (False, True)
    assert (s["old"].stale, s["old"].post_decision) == (True, False)
    assert s["undated_old"].stale and not s["undated_old"].post_decision
    assert s["undated_later"].stale and not s["undated_later"].post_decision   # may hold later data: says so
    by_doc = {e.linked_records[0]["record_id"]: e for e in raised}
    post = by_doc[str(s["after"].document_id)]
    assert post.type == ExceptionType.POST_DECISION_DATA and post.severity == Severity.MEDIUM and not post.blocking
    assert "excluded from analysis" in post.description
    stale = by_doc[str(s["undated_old"].document_id)]
    assert stale.type == ExceptionType.STALE_MARKET_DATA and "retrieval time (no data timestamp)" in stale.description
    assert "captured after the appraisal as-of" in by_doc[str(s["undated_later"].document_id)].description
    assert str(s["fresh"].document_id) not in by_doc and str(s["unapproved"].document_id) not in by_doc
    flagged = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "snapshot.flagged")))
    assert len(flagged) == 4                                       # only snapshots whose flags changed
    assert flag_snapshots(session, case.id, stale_hours=24) == []  # raised once: nothing new on a re-run


def test_post_decision_and_unapproved_snapshots_are_excluded_from_resolution(session, case):
    from app.pipeline.s5_validate.snapshots import excluded_documents

    out = excluded_documents(session, case.id)
    assert set(out) == {case.snaps["after"].document_id, case.snaps["unapproved"].document_id}
    assert "after the appraisal as-of" in out[case.snaps["after"].document_id]
    assert "not an approved source" in out[case.snaps["unapproved"].document_id]


def test_the_resolver_leaves_out_a_reading_from_an_excluded_snapshot(session, case):
    from decimal import Decimal

    from app.models.enums import ExtractionMethod, ReportingBasis
    from app.models.field_candidate import FieldCandidate
    from app.pipeline.s5_validate.resolver import resolutions

    for name, value in (("after", "120"), ("fresh", "100")):
        session.add(FieldCandidate(case_id=case.id, field_name="valuation.gmp_per_share", value=Decimal(value),
                                   raw_text=value, reporting_basis=ReportingBasis.NOT_APPLICABLE, base_unit="INR_per_share",
                                   dedupe_key=f"test-{name}",
                                   method=ExtractionMethod.PARSER, source_document_id=case.snaps[name].document_id,
                                   page_index=0, page_label="1", created_by="test"))
    session.flush()
    (r,) = [x for x in resolutions(session, case.id) if x.field_name == "valuation.gmp_per_share"]
    assert [c.value for c in r.live] == [Decimal("100")]
    assert [(kind, c.value) for c, kind, _ in r.left_out] == [("excluded_snapshot", Decimal("120"))]
