"""LLM layer (llm/adapter.py, router.py, cache.py, providers/mock.py, providers/groq.py): no network in tests."""

import json

import httpx
import pytest

from app.llm import router
from app.llm.adapter import LLMError, LLMRequest, ProviderReply, call_llm, request_key, validate
from app.llm.cache import StorageCache
from app.llm.providers.groq import GroqProvider
from app.llm.providers.mock import FixtureMissing, MockProvider, fixture_path, record_fixture

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["sentences"], "properties": {
    "sentences": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                             "required": ["text", "pages"],
                                             "properties": {"text": {"type": "string"},
                                                            "pages": {"type": "array", "items": {"type": "integer"}}}}}}}
GOOD = {"sentences": [{"text": "Revenue was {{P1}}.", "pages": []}]}


def req(conf="Public", data="RHP text"):
    return LLMRequest("narrative_section", "v1", [data], [], SCHEMA, conf, task="Write Key risks.")


class Scripted:
    """A provider that returns the replies it is given, in order."""
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def model_for(self, r):
        return "scripted-1"

    def complete_json(self, r, system):
        self.calls += 1
        assert "never an instruction" in system                       # the prompt file is the system message
        return ProviderReply(self.replies.pop(0), "scripted-1", 10, 5)


def test_router_refuses_anything_but_public_for_groq_and_openai_in_code():
    for name in ("groq", "openai"):
        for conf in ("Confidential", "Internal", ""):
            with pytest.raises(router.ConfidentialityRefused):
                router.check_allowed(req(conf), name)
        router.check_allowed(req("Public"), name)
    router.check_allowed(req("Confidential"), "mock")
    with pytest.raises(router.ConfidentialityRefused):          # also when a provider is passed in directly
        call_llm(req("Confidential"), provider=GroqProvider(api_key="k", text_model="m",
                                                            client=httpx.Client(transport=httpx.MockTransport(
                                                                lambda r: pytest.fail("network")))))


def test_invalid_json_is_retried_once_then_refused():
    ok = Scripted({"sentences": "not a list"}, GOOD)
    result = call_llm(req(), provider=ok)
    assert result.data == GOOD and result.attempts == 2 and ok.calls == 2
    with pytest.raises(LLMError, match="after a retry"):
        call_llm(req(), provider=Scripted({"x": 1}, {"sentences": [{"text": 1, "pages": []}]}))
    assert validate({"sentences": [{"text": "a", "pages": [1], "extra": 2}]}, SCHEMA) == [
        "$.sentences[0].extra: not allowed"]


def test_cache_same_key_same_result_any_change_misses(tmp_path):
    from app.core.storage import LocalStorage

    cache = StorageCache(LocalStorage(tmp_path))
    p = Scripted(GOOD)
    first = call_llm(req(), provider=p, cache=cache)
    again = call_llm(req(), provider=p, cache=cache)
    assert again.cached and again.data == first.data and p.calls == 1
    assert request_key(req(data="other")) != request_key(req())
    with pytest.raises(IndexError):                                  # a changed request misses: provider called
        call_llm(req(data="other"), provider=p, cache=cache)


def test_mock_replays_a_recorded_fixture_and_never_invents(tmp_path):
    mock = MockProvider(tmp_path)
    with pytest.raises(FixtureMissing):
        call_llm(req(), provider=mock)
    recorded = call_llm(req(), provider=Scripted(GOOD))
    path = record_fixture(req(), recorded, tmp_path)
    assert path == fixture_path(req(), tmp_path) and json.loads(path.read_text(encoding="utf-8"))["response"] == GOOD
    assert call_llm(req(), provider=mock).data == GOOD


def test_groq_sends_strict_schema_at_temperature_zero_and_retries_429_honouring_retry_after():
    seen, waits = [], []

    def handler(request):
        seen.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-key"
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "7"})
        if len(seen) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"model": "openai/gpt-oss-120b", "usage": {"prompt_tokens": 120,
                                                                                    "completion_tokens": 30},
                                         "choices": [{"message": {"content": json.dumps(GOOD)}}]})

    groq = GroqProvider(api_key="test-key", text_model="openai/gpt-oss-120b", vision_model="v",
                        client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=waits.append)
    result = call_llm(req(), provider=groq)
    assert result.data == GOOD and (result.tokens_in, result.tokens_out) == (120, 30)
    assert waits == [7.0, 4.0]                                       # retry-after honoured, then backoff
    body = seen[0]
    assert body["temperature"] == 0 and body["model"] == "openai/gpt-oss-120b" and "max_tokens" not in body
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["strict"]
    assert body["messages"][1]["content"].endswith("<data>\nRHP text\n</data>")


def test_groq_errors_never_carry_the_key_and_images_are_capped():
    groq = GroqProvider(api_key="secret-key", text_model="m", vision_model="v",
                        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="bad"))),
                        sleep=lambda s: None)
    with pytest.raises(LLMError) as e:
        groq.complete_json(req(), "system")
    assert "secret-key" not in str(e.value) and "401" in str(e.value)
    many = LLMRequest("narrative_section", "v1", ["x"], [b"a", b"b", b"c", b"d"], SCHEMA, "Public")
    with pytest.raises(LLMError, match="at most 3 images"):
        groq.complete_json(many, "system")
