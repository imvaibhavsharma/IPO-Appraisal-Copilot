"""
OpenAI-compatible chat completions, shared by the providers that speak that protocol: Groq (prototype, Public only),
`local` (a self-hosted open-weight model behind Ollama or vLLM) and `azure_openai` (the bank's own Azure tenant).
Temperature 0. Text: strict json_schema. Vision: json_object, at most 3 images per request.

- HTTP 429 and 5xx are retried with backoff: the retry-after header when given (seconds, capped at 60), else
  2, 4, 8 seconds; at most 4 attempts. Other errors are refused with the status only (never the key or the body).
- A key, when the provider has one, is sent only in a header (Authorization; Azure: api-key); never logged.
- Which documents a provider may see is decided by llm/router.py before any call; nothing is checked here.

Inputs:   LLMRequest
Outputs:  ProviderReply (JSON, model, tokens)
Tests:    tests/test_llm.py (Groq), tests/test_llm_routing.py (local, Azure OpenAI): no network
Design:   docs/design.md §10.3; docs/decisions/0002-groq-llm-for-prototype.md, 0004-llm-routing-inside-the-bank.md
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


class OpenAICompatibleProvider:
    name = "openai_compatible"
    label = "OpenAI-compatible server"         # how errors name the provider
    key_env = ""                               # the setting a missing key names; empty: no key needed
    model_env = "LLM_TEXT_MODEL / LLM_VISION_MODEL"
    max_tokens: int | None = None              # a cap on the answer; None: the server's default

    def __init__(self, *, api_key: str, base_url: str, text_model: str, vision_model: str,
                 client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 timeout: float = 120.0):
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.text_model, self.vision_model = text_model, vision_model
        self.client = client or httpx.Client(timeout=timeout)
        self.sleep = sleep

    def model_for(self, req: LLMRequest) -> str:
        model = self.vision_model if req.images else self.text_model
        if not model:
            raise LLMError(f"{self.label} model not set ({self.model_env} in .env)")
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
        body = {"model": self.model_for(req), "temperature": 0, "response_format": fmt,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
        if self.max_tokens:
            body["max_tokens"] = self.max_tokens
        return body

    def _check(self) -> None:
        """Refuses before any call when a required setting is missing."""
        if self.key_env and not self._key:
            raise LLMError(f"{self.key_env} is not set")

    def _url(self, body: dict[str, Any]) -> str:
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    @staticmethod
    def _wait(response: httpx.Response, attempt: int) -> float:
        try:
            return min(float(response.headers.get("retry-after", "")), MAX_WAIT)
        except ValueError:
            return min(2.0 ** attempt, MAX_WAIT)

    def complete_json(self, req: LLMRequest, system: str) -> ProviderReply:
        self._check()
        body = self._body(req, system)
        url, headers = self._url(body), self._headers()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                r = self.client.post(url, json=body, headers=headers)
            except httpx.HTTPError as e:
                raise LLMError(f"{self.label} request failed: {type(e).__name__}") from None
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == MAX_ATTEMPTS:
                    raise LLMError(f"{self.label} HTTP {r.status_code} after {MAX_ATTEMPTS} attempts")
                self.sleep(self._wait(r, attempt))
                continue
            if r.status_code != 200:
                raise LLMError(f"{self.label} HTTP {r.status_code}")
            payload = r.json()
            try:
                data = json.loads(payload["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, json.JSONDecodeError):
                data = None                                   # the adapter refuses it (and retries once)
            usage = payload.get("usage") or {}
            return ProviderReply(data, payload.get("model", body["model"]), int(usage.get("prompt_tokens", 0)),
                                 int(usage.get("completion_tokens", 0)))
        raise LLMError("unreachable")
