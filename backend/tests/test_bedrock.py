"""Amazon Bedrock provider (llm/providers/bedrock.py) against a fake client: no network, no AWS account, and no
`anthropic` package needed."""

import base64
import json
import sys
from types import SimpleNamespace as NS

import pytest

from app.llm import router
from app.llm.adapter import LLMError, LLMRequest, call_llm
from app.llm.providers.bedrock import BedrockProvider
from app.schemas.llm_io import NARRATIVE_SECTION, VISION_READ_TABLE

MODEL = "anthropic.claude-opus-5-5"
GOOD = {"sentences": [{"text": "Revenue was {{P1}}.", "pages": [12]}]}


class ApiError(Exception):
    """Shaped like the SDK's APIStatusError: a status, the response, and a message that quotes the request."""

    def __init__(self, status, headers=None):
        super().__init__(f"HTTP {status}: <data> RHP text </data> AKIAFAKE")
        self.status_code, self.response = status, NS(headers=headers or {})


def answer(text, stop_reason="end_turn", category=None):
    return NS(content=[NS(type="thinking", thinking=""), NS(type="text", text=text)], stop_reason=stop_reason,
              stop_details=NS(category=category) if stop_reason == "refusal" else None, model=MODEL,
              usage=NS(input_tokens=120, output_tokens=30))


class FakeClient:
    """messages.create gives the next reply; an exception is raised."""

    def __init__(self, *replies):
        self.replies, self.sent, self.messages = list(replies), [], self

    def create(self, **kwargs):
        self.sent.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def provider(*replies, **kw):
    waits = []
    p = BedrockProvider(client=FakeClient(*replies), sleep=waits.append,
                        **{"text_model": MODEL, "vision_model": MODEL, **kw})
    return p, p.client.sent, waits


def narrative(conf="Public"):
    return LLMRequest("narrative_section", "v1", ["RHP text"], [], NARRATIVE_SECTION, conf, task="Write Key risks.")


def vision(images):
    return LLMRequest("vision_read_table", "v1", [], images, VISION_READ_TABLE, "Public", task="Read the table.")


@pytest.mark.parametrize("conf", ["Internal", "Confidential"])
def test_bank_documents_never_reach_bedrock_because_processing_may_leave_india(conf):
    """ap-south-1 serves Claude only through the global endpoint (decision 0004, 17 Dec 2026): Public only."""
    p, sent, _ = provider(answer(json.dumps(GOOD)))
    with pytest.raises(router.ConfidentialityRefused):
        call_llm(narrative(conf), provider=p)
    assert sent == []                                                                  # refused before any call


def test_a_public_narrative_is_sent_with_its_schema_and_no_temperature():
    p, sent, waits = provider(answer(json.dumps(GOOD)))
    result = call_llm(narrative(), provider=p)
    assert result.data == GOOD and (result.provider, result.model) == ("bedrock", MODEL)
    assert (result.tokens_in, result.tokens_out) == (120, 30) and waits == []

    (kw,) = sent
    assert kw["model"] == MODEL and kw["max_tokens"] == 16000
    assert kw["system"].strip() and "RHP text" not in kw["system"]                    # document text is data only
    assert kw["messages"] == [{"role": "user", "content": [
        {"type": "text", "text": "Write Key risks.\n\n<data>\nRHP text\n</data>"}]}]
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert not {"temperature", "top_p", "top_k"} & set(kw)                             # Claude Opus 5.5 refuses them


def test_the_schema_is_sent_without_max_items_and_the_adapter_still_checks_it():
    """The API answers 400 to maxItems in a structured-output schema."""
    sentence = NARRATIVE_SECTION["properties"]["sentences"]["items"]
    too_many = json.dumps({"sentences": [{"text": "x", "pages": []}] * 9})
    p, sent, _ = provider(answer(too_many), answer(too_many))
    with pytest.raises(LLMError, match="more than 8 items"):
        call_llm(narrative(), provider=p)
    assert sent[0]["output_config"]["format"]["schema"] == {
        "type": "object", "additionalProperties": False, "required": ["sentences"],
        "properties": {"sentences": {"type": "array", "items": sentence, "description": "At most 8 items."}}}
    assert NARRATIVE_SECTION["properties"]["sentences"]["maxItems"] == 8               # the shared schema is untouched


def test_a_vision_request_sends_its_images_and_no_output_config():
    images = [b"\x89PNG one", b"\x89PNG two"]
    p, sent, _ = provider(answer('{"tables": []}'), vision_model="anthropic.vision")
    assert call_llm(vision(images), provider=p).data == {"tables": []}
    (kw,) = sent
    assert kw["model"] == "anthropic.vision" and "output_config" not in kw
    assert [b["source"] for b in kw["messages"][0]["content"] if b["type"] == "image"] == [
        {"type": "base64", "media_type": "image/png", "data": base64.b64encode(i).decode()} for i in images]

    p, sent, _ = provider()
    with pytest.raises(LLMError, match="at most 3 images"):
        call_llm(vision([b"x"] * 4), provider=p)
    assert sent == []


@pytest.mark.parametrize("bad", [answer("Here is the JSON you asked for"), answer('{"sentences": [', "max_tokens"),
                                 NS(**{**vars(answer("")), "content": []})], ids=["prose", "cut off", "no text"])
def test_an_answer_that_is_not_json_is_retried_once_then_refused(bad):
    p, sent, _ = provider(bad, bad)
    with pytest.raises(LLMError, match="does not follow the schema"):
        call_llm(narrative(), provider=p)
    assert len(sent) == 2


def test_a_refusal_names_its_category_and_is_not_retried():
    p, sent, _ = provider(answer("", "refusal", "cyber"))
    with pytest.raises(LLMError, match=r"Bedrock refused the request \(cyber\)"):
        call_llm(narrative(), provider=p)
    assert len(sent) == 1
    with pytest.raises(LLMError, match="Bedrock refused the request$"):                # no category given
        call_llm(narrative(), provider=provider(answer("", "refusal"))[0])


def test_throttling_is_retried_with_backoff_then_refused():
    p, sent, waits = provider(ApiError(429, {"retry-after": "7"}), ApiError(529), ApiError(429), answer(json.dumps(GOOD)))
    assert call_llm(narrative(), provider=p).data == GOOD
    assert waits == [7.0, 4.0, 8.0] and len(sent) == 4                                 # retry-after, then backoff

    p, sent, waits = provider(*[ApiError(429)] * 5)
    with pytest.raises(LLMError) as e:
        call_llm(narrative(), provider=p)
    assert str(e.value) == "Bedrock HTTP 429 after 4 attempts" and len(sent) == 4 and len(waits) == 3


@pytest.mark.parametrize("error, message", [(ApiError(403), "Bedrock HTTP 403"),
                                            (TimeoutError("RHP text"), "Bedrock request failed: TimeoutError")])
def test_other_errors_are_not_retried_and_never_quote_the_request(error, message):
    p, sent, waits = provider(error)
    with pytest.raises(LLMError) as e:
        call_llm(narrative(), provider=p)
    assert str(e.value) == message and len(sent) == 1 and waits == []
    assert e.value.__suppress_context__                                                # nor does the traceback


def test_an_empty_model_names_its_setting():
    with pytest.raises(LLMError, match="BEDROCK_TEXT_MODEL"):
        call_llm(narrative(), provider=provider(text_model="")[0])
    with pytest.raises(LLMError, match="BEDROCK_VISION_MODEL"):                        # no vision cross-check
        call_llm(vision([b"x"]), provider=provider(vision_model="")[0])


# --- built from settings ------------------------------------------------------------------------------------
def test_the_router_builds_it_from_settings(monkeypatch):
    from app.config import settings

    built = []
    monkeypatch.setitem(sys.modules, "anthropic", NS(AnthropicBedrockMantle=lambda **kw: built.append(kw) or FakeClient()))
    monkeypatch.setattr(settings, "bedrock_region", "ap-south-1")
    monkeypatch.setattr(settings, "bedrock_text_model", MODEL)
    monkeypatch.setattr(settings, "bedrock_vision_model", "")
    monkeypatch.setattr(settings, "bedrock_timeout", 90.0)
    p = router.get_provider("bedrock")
    assert p.name == "bedrock" and p.model_for(narrative()) == MODEL
    # no credentials are passed (the AWS chain finds them), and the SDK's own retries are off: ours are the only ones
    assert built == [{"aws_region": "ap-south-1", "timeout": 90.0, "max_retries": 0}]
    assert router.allowed_levels("bedrock") == {"Public"} and "bedrock" in router.PUBLIC_ONLY


def test_without_the_package_or_a_region_a_call_is_refused_not_the_run(monkeypatch):
    """Like the other providers, a missing setting shows at the call, which the pipeline reports and goes on."""
    monkeypatch.setitem(sys.modules, "anthropic", None)                                # import anthropic fails
    with pytest.raises(LLMError, match="anthropic"):
        call_llm(narrative(), provider=BedrockProvider(region="ap-south-1", text_model=MODEL))
    with pytest.raises(LLMError, match="BEDROCK_REGION"):
        call_llm(narrative(), provider=BedrockProvider(region="", text_model=MODEL))
