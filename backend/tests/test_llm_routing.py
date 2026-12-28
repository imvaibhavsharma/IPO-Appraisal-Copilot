"""LLM routing inside the bank (decision 0004): which documents each provider may see, the self-hosted `local`
provider (OpenAI-compatible: Ollama, vLLM), and LLM_PROVIDER=none. No network in tests."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest

from app.llm import router
from app.llm.adapter import LLMError, LLMRequest, ProviderReply, call_llm

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["sentences"], "properties": {
    "sentences": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                             "required": ["text", "pages"],
                                             "properties": {"text": {"type": "string"},
                                                            "pages": {"type": "array", "items": {"type": "integer"}}}}}}}
GOOD = {"sentences": [{"text": "Revenue was {{P1}}.", "pages": []}]}


def req(conf):
    return LLMRequest("narrative_section", "v1", ["RHP text"], [], SCHEMA, conf, task="Write Key risks.")


def test_inside_the_bank_providers_see_every_level_groq_and_openai_public_only():
    for name in ("local", "azure_openai"):
        for conf in ("Public", "Internal", "Confidential"):
            router.check_allowed(req(conf), name)
    for name in ("groq", "openai"):
        router.check_allowed(req("Public"), name)
        for conf in ("Internal", "Confidential", ""):
            with pytest.raises(router.ConfidentialityRefused):
                router.check_allowed(req(conf), name)
    assert router.allowed_levels("groq") == {"Public"} and router.allowed_levels("none") == set()
    assert router.allowed_levels("local") == {"Public", "Internal", "Confidential"}
    assert "groq" in router.PROTOTYPE_ONLY


def test_none_means_no_model_is_called():
    with pytest.raises(router.LLMDisabled, match="LLM_PROVIDER=none"):
        router.provider_for(req("Public"), "none")
    with pytest.raises(router.LLMDisabled):
        router.get_provider("none")


def _local(handler, **kw):
    from app.llm.providers.local import LocalProvider

    kw = {"base_url": "http://localhost:11434/v1", "text_model": "qwen-small", "vision_model": "", **kw}
    return LocalProvider(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None, **kw)


def test_local_provider_takes_confidential_requests_and_needs_no_key():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"model": "qwen-small", "usage": {"prompt_tokens": 50, "completion_tokens": 9},
                                         "choices": [{"message": {"content": json.dumps(GOOD)}}]})

    local = _local(handler)
    result = call_llm(req("Confidential"), provider=local)
    assert result.data == GOOD and result.provider == "local" and (result.tokens_in, result.tokens_out) == (50, 9)
    assert str(seen[0].url) == "http://localhost:11434/v1/chat/completions"
    assert "authorization" not in seen[0].headers                            # no key on a local server
    body = json.loads(seen[0].content)
    assert body["temperature"] == 0 and body["model"] == "qwen-small"
    assert body["max_tokens"] == 1024        # a small model can run on without end (seen on the bank run, 16 Dec)
    assert body["response_format"]["type"] == "json_schema"


def test_local_provider_sends_a_key_when_one_is_set_and_errors_name_the_server_not_the_key():
    local = _local(lambda r: httpx.Response(401, text="bad key"), api_key="secret-key")
    with pytest.raises(LLMError) as e:
        call_llm(req("Confidential"), provider=local)
    assert "local" in str(e.value) and "secret-key" not in str(e.value)
    with pytest.raises(LLMError, match="LOCAL_LLM_TEXT_MODEL"):
        _local(lambda r: httpx.Response(200), text_model="").model_for(req("Public"))


def test_get_provider_builds_the_local_provider_from_settings(monkeypatch):
    from app.config import settings
    from app.llm.providers.local import LocalProvider

    monkeypatch.setattr(settings, "local_llm_base_url", "http://llm.bank.internal:8000/v1")
    monkeypatch.setattr(settings, "local_llm_text_model", "bank-model")
    p = router.get_provider("local")
    assert isinstance(p, LocalProvider) and p.base_url == "http://llm.bank.internal:8000/v1"
    assert p.model_for(req("Public")) == "bank-model"


# --- the narrative sees what its model may see ---------------------------------------------------------------
@pytest.fixture
def confidential_rhp(session, tmp_path):
    """A case whose RHP is filed as Confidential (as in the bank's data package), with a bank exposure file."""
    import pymupdf

    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import (Availability, Confidence, Confidentiality, DocumentType, IpoType, PeriodType,
                                  ReportingBasis, ValidationStatus)
    from app.models.extracted_field import ExtractedField
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s2_parse.text_layer import parse_document
    from app.pipeline.s8_generate.freeze import freeze, load_frozen

    store = LocalStorage(tmp_path)
    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
                appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(case)
    session.flush()
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Internal Risk Factors\n1. Our business depends on government budget "
                                         "cycles and tender timing.", fontname="helv")
    pdf.new_page().insert_text((72, 72), "OUR STRENGTHS\nWe are a leading maker of thermal cameras.\n"
                                         "OUR STRATEGIES\nGrow exports.", fontname="helv")
    rhp = ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP,
                                                             Confidentiality.CONFIDENTIAL),
                 uploaded_by="test", case_id=case.id).document
    pages = parse_document(session, store, rhp)
    pages[0].section, pages[1].section = "Risk factors", "Our business"
    bank = ingest(session, store, b"as_on_date,category,name,limit_inr,utilisation_inr,clause,notes\n",
                  DocumentMeta("exposure_summary.csv", DocumentType.EXPOSURE_SUMMARY, Confidentiality.CONFIDENTIAL),
                  uploaded_by="test", case_id=case.id).document
    for key, value, source in (("financial.revenue_from_operations", "3626480000", rhp),     # from the RHP
                               ("financial.pat", "508800000", bank)):                       # wrongly from a bank file
        f = ExtractedField(case_id=case.id, field_name=key, unit="INR", reporting_basis=ReportingBasis.CONSOLIDATED,
                           availability=Availability.AVAILABLE, validation_status=ValidationStatus.EXTRACTED,
                           confidence=Confidence.MEDIUM, created_by="test", page_index=0, page_label="1",
                           source_document_id=source.id, period_type=PeriodType.FULL_YEAR,
                           period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), period_months=12,
                           period_label="FY26")
        f.value = Decimal(value)
        session.add(f)
    session.flush()
    return store, load_frozen(session, freeze(session, case.id)), [rhp, bank]


class Named:
    """A provider double with the name the router routes on."""

    def __init__(self, name):
        self.name, self.requests = name, []

    def model_for(self, r):
        return "m"

    def complete_json(self, r, system):
        self.requests.append(r)
        return ProviderReply({"sentences": [{"text": "Revenue depends on government budget cycles.",
                                             "pages": [0]}]}, "m")


def test_a_confidential_rhp_is_written_by_the_local_model_and_never_sent_to_groq(session, confidential_rhp):
    from app.pipeline.s8_generate import narrative

    store, frozen, docs = confidential_rhp
    groq = Named("groq")
    out = narrative.write_section(session, store, frozen, docs, "Key risks", "Example Ltd", provider=groq)
    assert not groq.requests and not out.printed
    assert "groq" in out.note and "Public" in out.note                        # why: the model may not see the RHP

    local = Named("local")
    out = narrative.write_section(session, store, frozen, docs, "Key risks", "Example Ltd", provider=local)
    (sent,) = local.requests
    assert sent.confidentiality == "Confidential"                             # labelled by its most restricted input
    assert "government budget cycles" in "".join(sent.data_blocks)
    assert not any("exposure_summary" in b for b in sent.data_blocks)         # bank files never go to the narrative
    assert out.printed


def test_bank_files_never_give_narrative_placeholders_whatever_the_model_may_see(session, confidential_rhp):
    from app.pipeline.s8_generate import narrative

    _, frozen, docs = confidential_rhp
    labels = " | ".join(p.label for p in narrative.placeholders(frozen, docs, levels={"Public", "Internal",
                                                                                      "Confidential"}).values())
    assert "Revenue" in labels and "Profit" not in labels and "PAT" not in labels
    assert narrative.placeholders(frozen, docs) == {}                         # default: Public documents only


@pytest.mark.parametrize("fresh, offered", [
    ("issue.fresh_issue_shares", True),                     # Not applicable by rule: a pure offer for sale
    ("bank.group_exposure", False)])                        # the bank's own figures stay out, even an absent one
def test_a_calculation_with_an_input_that_does_not_apply_is_still_the_issuers(fresh, offered):
    from types import SimpleNamespace as NS

    from app.models.enums import Availability, Confidentiality, DocumentType, PriceBasis, ReportingBasis
    from app.pipeline.s8_generate import narrative

    rhp = NS(id="rhp", doc_type=DocumentType.RHP, confidentiality=Confidentiality.PUBLIC)
    base = dict(reporting_basis=ReportingBasis.NOT_APPLICABLE, period_end=None, period_label=None, version=1)
    ofs = NS(record_id="1", field_name="issue.ofs_shares", value=Decimal(100), unit="shares", source_document_id="rhp",
             availability=Availability.AVAILABLE, **base)
    none = NS(record_id="2", field_name=fresh, value=None, unit=None, source_document_id=None,
              availability=Availability.NOT_APPLICABLE, **base)
    portion = NS(record_id="3", metric="nib_portion_shares", result=Decimal(15), unit="shares", price_basis=PriceBasis.NONE,
                 inputs=[{"kind": "field", "record_id": "1"}, {"kind": "field", "record_id": "2"}], **base)
    got = narrative.placeholders(NS(fields=[ofs, none], metrics=[portion]), [rhp])
    assert any("portion" in p.label for p in got.values()) is offered


def test_the_banks_limits_never_reach_a_model_and_days_are_whole():
    """The holding limit is a public share count times the bank's own percentage: its input is public, the limit is not."""
    from types import SimpleNamespace as NS

    from app.models.enums import Availability, Confidentiality, DocumentType, PriceBasis, ReportingBasis
    from app.pipeline.s8_generate import narrative

    rhp = NS(id="rhp", doc_type=DocumentType.RHP, confidentiality=Confidentiality.PUBLIC)
    base = dict(reporting_basis=ReportingBasis.NOT_APPLICABLE, period_end=None, period_label=None, version=1)
    ofs = NS(record_id="1", field_name="issue.ofs_shares", value=Decimal(100), unit="shares", source_document_id="rhp",
             availability=Availability.AVAILABLE, **base)
    field, holding = {"kind": "field", "record_id": "1"}, {"kind": "metric", "record_id": "3"}
    rows = [("2", "payable_days", "16.45332352690372644325061823", "days", field),
            ("3", "max_holding_shares", "10", "shares", field), ("4", "max_holding_fv_amount", "20", "INR", holding),
            ("5", "statutory_cap_issuer_fv", "30", "INR", field), ("6", "stop_loss_per_share", "5", "INR_per_share", field)]
    metrics = [NS(record_id=n, metric=key, result=Decimal(value), unit=unit, price_basis=PriceBasis.NONE, inputs=[rests_on],
                  **base) for n, key, value, unit, rests_on in rows]
    got = narrative.placeholders(NS(fields=[ofs], metrics=metrics), [rhp])
    assert [p.display for p in got.values() if p.ref["record_type"] == "metric"] == ["16 days"]


def test_with_no_model_the_narrative_says_so_and_calls_nothing(session, confidential_rhp, monkeypatch):
    from app.config import settings
    from app.pipeline.s8_generate import narrative

    monkeypatch.setattr(settings, "llm_provider", "none")
    store, frozen, docs = confidential_rhp
    out = narrative.write_section(session, store, frozen, docs, "Strengths", "Example Ltd")
    assert not out.printed and "LLM_PROVIDER=none" in out.note


def test_a_full_run_with_no_model_completes_and_says_why_each_narrative_is_missing(session, tmp_path, monkeypatch):
    """LLM_PROVIDER=none: extraction, rules and both files still run; the reviewer writes the narratives."""
    import pymupdf

    from app.config import settings
    from app.core.storage import LocalStorage
    from app.models.case import Case
    from app.models.enums import Confidentiality, DocumentType, IpoType
    from app.pipeline import orchestrator
    from app.pipeline.s1_ingest.service import DocumentMeta, ingest
    from app.pipeline.s4_extract import vision_reader
    from app.pipeline.s8_generate import excel_recalc, ic_note

    monkeypatch.setattr(settings, "llm_provider", "none")
    monkeypatch.setattr(ic_note, "to_pdf", lambda docx, timeout=180: None)
    monkeypatch.setattr(excel_recalc, "recalculate", lambda xlsx, timeout=180: None)

    def no_model(*a, **k):
        raise AssertionError("no model may be called with LLM_PROVIDER=none")
    monkeypatch.setattr(vision_reader, "read_document", no_model)

    store = LocalStorage(tmp_path)
    case = Case(issuer_name="Example Ltd", ipo_type=IpoType.MAINBOARD, created_by="test",
                appraisal_as_of=datetime(2026, 10, 14, 3, 30, tzinfo=UTC))
    session.add(case)
    session.flush()
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "RED HERRING PROSPECTUS\nExample Ltd\nPrice Band: Rs 665 to Rs 700 per "
                                         "Equity Share", fontname="helv")
    pdf.new_page().insert_text((72, 72), "RISK FACTORS\n1. Our business depends on government budget cycles.",
                               fontname="helv")
    ingest(session, store, pdf.tobytes(), DocumentMeta("rhp.pdf", DocumentType.RHP, Confidentiality.CONFIDENTIAL),
           uploaded_by="test", case_id=case.id)
    session.flush()

    extraction = orchestrator.run_extraction(session, store, case.id)
    session.flush()
    out = orchestrator.run_generate(session, store, case.id, generated_at=datetime(2026, 12, 12, tzinfo=UTC))
    session.flush()
    assert extraction.documents == 1 and {"xlsx", "docx"} <= set(out.outputs) and out.tests
    missing = [n for n in out.notes if "AI narrative not available" in n]
    assert missing and all("LLM_PROVIDER=none" in n for n in missing)


def test_the_vision_cross_check_is_skipped_with_no_model(session, monkeypatch):
    from app.config import settings
    from app.pipeline import orchestrator
    from app.pipeline.s4_extract import vision_reader

    monkeypatch.setattr(settings, "llm_provider", "none")
    monkeypatch.setattr(vision_reader, "read_document", lambda *a, **k: (_ for _ in ()).throw(AssertionError()))

    class Doc:
        file_name = "rhp.pdf"

    out = orchestrator.ExtractionSummary()
    orchestrator._read_vision(session, None, None, Doc(), b"", [], [], {3: ("balance_sheet",)}, out,
                              llm_provider=None, record_llm=False)
    assert out.vision_notes == ["rhp.pdf: vision cross-check skipped: no model (LLM_PROVIDER=none)"]


def _azure(handler, **kw):
    from app.llm.providers.azure_openai import AzureOpenAIProvider

    kw = {"endpoint": "https://bank-ai.openai.azure.com/", "api_key": "azure-secret", "api_version": "2024-10-21",
          "text_deployment": "ipo-text", "vision_deployment": "", **kw}
    return AzureOpenAIProvider(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None,
                               **kw)


def test_azure_openai_calls_the_banks_own_deployment_with_its_key_header(monkeypatch):
    seen = []

    def handler(r):
        seen.append(r)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"sentences": []}'}}],
                                         "model": "gpt-4o", "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    result = call_llm(req("Confidential"), provider=_azure(handler))     # inside the bank's tenant: allowed
    (r,) = seen
    assert str(r.url) == ("https://bank-ai.openai.azure.com/openai/deployments/ipo-text/chat/completions"
                          "?api-version=2024-10-21")
    assert r.headers["api-key"] == "azure-secret" and "authorization" not in r.headers
    body = json.loads(r.content)
    assert body["temperature"] == 0 and body["response_format"]["type"] == "json_schema"
    assert result.provider == "azure_openai" and result.data == {"sentences": []}


def test_azure_openai_refuses_without_its_settings_and_never_shows_the_key():
    with pytest.raises(LLMError, match="AZURE_OPENAI_ENDPOINT"):
        call_llm(req("Public"), provider=_azure(lambda r: httpx.Response(200), endpoint=""))
    with pytest.raises(LLMError, match="AZURE_OPENAI_API_KEY"):
        call_llm(req("Public"), provider=_azure(lambda r: httpx.Response(200), api_key=""))
    with pytest.raises(LLMError, match="AZURE_OPENAI_TEXT_DEPLOYMENT"):
        call_llm(req("Public"), provider=_azure(lambda r: httpx.Response(200), text_deployment=""))
    with pytest.raises(LLMError) as e:
        call_llm(req("Public"), provider=_azure(lambda r: httpx.Response(401, text="bad")))
    assert "Azure OpenAI HTTP 401" in str(e.value) and "azure-secret" not in str(e.value)


def test_get_provider_builds_azure_openai_from_settings(monkeypatch):
    from app.config import settings
    from app.llm import router

    monkeypatch.setattr(settings, "azure_openai_endpoint", "https://bank-ai.openai.azure.com")
    monkeypatch.setattr(settings, "azure_openai_text_deployment", "ipo-text")
    p = router.get_provider("azure_openai")
    assert p.name == "azure_openai" and p.model_for(req("Public")) == "ipo-text"
    assert router.allowed_levels("azure_openai") == {"Public", "Internal", "Confidential"}
