"""
Groq provider (prototype phase): OpenAI-compatible endpoint https://api.groq.com/openai/v1, temperature 0.
Text: settings.llm_text_model with strict json_schema. Vision: settings.llm_vision_model with json_object,
at most 3 images per request.

- HTTP 429 and 5xx are retried with backoff: the retry-after header when given (seconds, capped at 60), else
  2, 4, 8 seconds; at most 4 attempts. Other errors are refused with the status only (never the key or the body).
- The API key is read from settings (the root .env) and sent only in the Authorization header; never logged.
- The router has already refused anything not Public; this module assumes that and checks nothing else.

Inputs:   LLMRequest (router has already refused anything not Public)
Outputs:  JSON + call log (model, tokens, cost)
Tests:    tests/test_llm.py: 429 retried with backoff honouring retry-after; recorded responses replayed as fixtures
          (no network)
Design:   docs/design.md §4.4, §10.3; docs/decisions/0002-groq-llm-for-prototype.md
Status:   done (see docs/file-ownership.md)
"""

import base64
import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.llm.adapter import LLMError, LLMRequest, ProviderReply, user_message

MAX_IMAGES = 3
MAX_ATTEMPTS = 4
MAX_WAIT = 60.0


class GroqProvider:
    name = "groq"

    def __init__(self, *, api_key: str | None = None, base_url: str | None = None, text_model: str | None = None,
                 vision_model: str | None = None, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 120.0):
        from app.config import settings

        self._key = api_key if api_key is not None else settings.groq_api_key.get_secret_value()
        self.base_url = (base_url or settings.groq_base_url).rstrip("/")
        self.text_model = text_model if text_model is not None else settings.llm_text_model
        self.vision_model = vision_model if vision_model is not None else settings.llm_vision_model
        self.client = client or httpx.Client(timeout=timeout)
        self.sleep = sleep

    def model_for(self, req: LLMRequest) -> str:
        model = self.vision_model if req.images else self.text_model
        if not model:
            raise LLMError("Groq model not set (LLM_TEXT_MODEL / LLM_VISION_MODEL in .env)")
        return model

    def _body(self, req: LLMRequest, system: str) -> dict[str, Any]:
        text = user_message(req)
        if req.images:
            if len(req.images) > MAX_IMAGES:
                raise LLMError(f"at most {MAX_IMAGES} images per request")
            content: Any = [{"type": "text", "text": text}] + [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(i).decode()}}
                for i in req.images]
            fmt: dict[str, Any] = {"type": "json_object"}
        else:
            content = text
            fmt = {"type": "json_schema", "json_schema": {"name": req.prompt_id, "schema": req.output_schema,
                                                          "strict": True}}
        return {"model": self.model_for(req), "temperature": 0, "response_format": fmt,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}

    @staticmethod
    def _wait(response: httpx.Response, attempt: int) -> float:
        try:
            return min(float(response.headers.get("retry-after", "")), MAX_WAIT)
        except ValueError:
            return min(2.0 ** attempt, MAX_WAIT)

    def complete_json(self, req: LLMRequest, system: str) -> ProviderReply:
        if not self._key:
            raise LLMError("GROQ_API_KEY is not set")
        body = self._body(req, system)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                r = self.client.post(f"{self.base_url}/chat/completions", json=body,
                                     headers={"Authorization": f"Bearer {self._key}"})
            except httpx.HTTPError as e:
                raise LLMError(f"Groq request failed: {type(e).__name__}") from None
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == MAX_ATTEMPTS:
                    raise LLMError(f"Groq HTTP {r.status_code} after {MAX_ATTEMPTS} attempts")
                self.sleep(self._wait(r, attempt))
                continue
            if r.status_code != 200:
                raise LLMError(f"Groq HTTP {r.status_code}")
            payload = r.json()
            try:
                data = json.loads(payload["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, json.JSONDecodeError):
                data = None                                   # the adapter refuses it (and retries once)
            usage = payload.get("usage") or {}
            return ProviderReply(data, payload.get("model", body["model"]), int(usage.get("prompt_tokens", 0)),
                                 int(usage.get("completion_tokens", 0)))
        raise LLMError("unreachable")
