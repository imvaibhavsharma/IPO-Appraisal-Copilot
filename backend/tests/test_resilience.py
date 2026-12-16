"""Failure and resilience tests (design §13.3) that no module's own tests cover. docs/evaluation-report.md §7 lists every
scenario with the test that covers it, or why there is none.

No test is possible yet for two of them:
- A worker killed mid-OCR: there is no queue worker (app/workers/ holds only contract headers). Runs are background
  tasks of the API; tests/test_api_jobs.py covers a failed run and its retry, and a run cut off by a restart.
- Bedrock throttling: there is no Bedrock provider (llm/providers/bedrock.py is only a contract header).
  tests/test_llm.py covers the retry on a 429 with the Groq provider; a timeout is tested here with the local one.
"""

from datetime import timedelta

import httpx

from tests.api_support import users  # noqa: F401  (fixture)
from tests.test_llm_routing import confidential_rhp  # noqa: F401  (fixture)
from tests.test_scenarios import snapshot_report


def test_a_snapshot_published_after_the_as_of_time_is_excluded_and_listed(engine, tmp_path, users, monkeypatch):  # noqa: F811
    row, links, document_id, excluded = snapshot_report(engine, tmp_path, users, monkeypatch, -timedelta(days=1))
    assert excluded == {document_id}
    assert (row["Type"], row["Severity"], row["Blocking"]) == ("Post-decision data", "Medium", "No")
    assert "excluded from analysis" in row["Description"]
    assert [(x["Record type"], x["Record ID"]) for x in links] == [("document", document_id)]


def test_an_llm_timeout_leaves_the_section_unwritten_and_says_why(session, confidential_rhp):  # noqa: F811
    """The run does not pause or fail: the section has no AI text, and its note gives the reason."""
    from app.llm.providers.local import LocalProvider
    from app.pipeline.s8_generate import narrative

    def times_out(request):
        raise httpx.ReadTimeout("timed out", request=request)

    store, frozen, docs = confidential_rhp
    local = LocalProvider(base_url="http://llm.example/v1", text_model="m",
                          client=httpx.Client(transport=httpx.MockTransport(times_out)))
    out = narrative.write_section(session, store, frozen, docs, "Key risks", "Example Ltd", provider=local)
    assert not out.printed and "ReadTimeout" in out.note
