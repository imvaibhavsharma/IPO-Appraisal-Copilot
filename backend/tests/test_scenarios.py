"""Scenario tests (design §13.1) that no module's own tests cover. docs/evaluation-report.md §7 lists every scenario with
the test that covers it, or why there is none. Inputs are made up here: no PDFs, no bank files."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import LocalStorage
from app.models.enums import RuleStatus
from app.pipeline.s7_policy import confirmation
from app.pipeline.s7_policy.conclusion import ELIGIBLE_WITH_CONDITIONS, MANUAL_REVIEW, NOT_ELIGIBLE, conclude
from app.pipeline.s7_policy.loader import parse_rules
from tests.api_support import seed_case, users  # noqa: F401  (users: fixture)
from tests.test_exception_report import _generate, _rows
from tests.test_policy import ALL_CONFIRMED, CATALOGUE_TEXT, case_values, run

# R2 tests the post-issue market cap (₹3,809.26 to 4,009.75 crore in case_values) against ₹2,000 crore.
RAISED_R2 = """
rules:
  - {id: R2, threshold: {value: "45000000000"}}
"""


# --- a redacted clause blocks the automated conclusion -----------------------------------------------------------
def test_a_redacted_policy_clause_blocks_the_automated_conclusion():
    tests = list(run([*case_values(), *ALL_CONFIRMED]).values())
    assert conclude(tests, policy_confirmed=True).text == ELIGIBLE_WITH_CONDITIONS          # nothing else blocks it

    redacted = conclude(tests, policy_confirmed=True, redacted_clause=True)
    assert redacted.text == MANUAL_REVIEW and redacted.reasons == ("a policy clause is redacted",)


def test_a_redacted_clause_never_softens_a_failed_rule():
    tests = list(run([*case_values(), *ALL_CONFIRMED], parse_rules(CATALOGUE_TEXT, RAISED_R2)).values())
    assert conclude(tests, policy_confirmed=True, redacted_clause=True).text == NOT_ELIGIBLE


# --- a changed threshold changes the result and needs a new confirmation --------------------------------------------
def _confirm(session, case_id, rules):
    append_event(session, actor="user:reviewer", action=confirmation.ACTION, record_type="case", record_id=case_id,
                 case_id=case_id, reason="Checked with the bank",
                 after_value={"version_label": "v1", "fingerprint": confirmation.fingerprint(rules)})


def test_a_changed_threshold_changes_the_result_and_needs_a_new_confirmation(session):
    from app.models.case import Case
    from app.models.enums import IpoType

    old, new = parse_rules(CATALOGUE_TEXT), parse_rules(CATALOGUE_TEXT, RAISED_R2)
    before, after = run(case_values(), old), run(case_values(), new)
    assert before["R2"].status == RuleStatus.PASS and after["R2"].status == RuleStatus.FAIL
    assert after["R2"].threshold["value"] == "45000000000"                      # the result shows the threshold used
    assert {r for r in before if before[r].status != after[r].status} == {"R2"}

    assert confirmation.fingerprint(parse_rules(CATALOGUE_TEXT)) == confirmation.fingerprint(old)       # repeatable
    assert confirmation.fingerprint(new) != confirmation.fingerprint(old)

    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
                appraisal_as_of=datetime(2026, 10, 14, 4, 0, tzinfo=UTC))
    session.add(case)
    session.flush()
    _confirm(session, case.id, old)
    assert confirmation.is_confirmed(session, case.id, old) is True
    assert confirmation.is_confirmed(session, case.id, new) is False
    assert confirmation.confirmation(session, case.id, new)["applies"] is False     # still shown, as not applying

    _confirm(session, case.id, new)
    assert confirmation.is_confirmed(session, case.id, new) is True


# --- an old snapshot is listed in the Exception Report as stale -----------------------------------------------------
def snapshot_report(engine, tmp_path, users, monkeypatch, age: timedelta):  # noqa: F811
    """A case with one market snapshot of this age at the as-of time, run to its Exception Report: the exception's
    row, its Linked records rows, the snapshot's document ID and the documents resolution leaves out."""
    from app.models.snapshot import Snapshot
    from app.pipeline.s5_validate.snapshots import excluded_documents, flag_snapshots

    storage = LocalStorage(tmp_path / "storage")
    seeded = seed_case(engine, storage, users.analyst)
    cid, doc, at = seeded.case.id, seeded.docs["snapshot"], seeded.case.appraisal_as_of - age
    with Session(engine) as s:
        s.add(Snapshot(case_id=cid, document_id=doc.id, source_name="Example site", data_as_of=at, retrieved_at=at,
                       captured_by="test", approved_source=True))
        s.flush()
        (exc,) = flag_snapshots(s, cid, stale_hours=24)
        _, wb = _generate(s, storage, cid, monkeypatch)
        (row,) = [r for r in _rows(wb["Exceptions"]) if r["Exception ID"] == str(exc.record_id)]
        links = [r for r in _rows(wb["Linked records"]) if r["Exception"] == row["No."]]
        return row, links, str(doc.id), {str(d) for d in excluded_documents(s, cid)}


def test_a_stale_market_snapshot_is_listed_in_the_exception_report(engine, tmp_path, users, monkeypatch):  # noqa: F811
    row, links, document_id, excluded = snapshot_report(engine, tmp_path, users, monkeypatch, timedelta(days=3))
    assert (row["Type"], row["Severity"], row["Status"], row["Blocking"]) == ("Stale market data", "Medium", "Open",
                                                                              "No")
    assert "Example site snapshot is 3 day(s)" in row["Description"]
    assert [(x["Record type"], x["Record ID"]) for x in links] == [("document", document_id)]
    assert not excluded                                                         # stale data is used, and flagged


@pytest.mark.xfail(strict=True, reason="exception_report._Records.of does not follow a link to a document, so the row "
                   "says 'No source page: not about a page of a document' and the link 'record not found'")
def test_the_stale_snapshot_row_names_its_source_document(engine, tmp_path, users, monkeypatch):  # noqa: F811
    row, links, _, _ = snapshot_report(engine, tmp_path, users, monkeypatch, timedelta(days=3))
    assert row["Document"] == "snapshot.pdf" and links[0]["Document"] == "snapshot.pdf"
