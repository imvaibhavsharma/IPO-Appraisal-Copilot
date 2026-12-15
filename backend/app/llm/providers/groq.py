"""
Groq provider, prototype only: OpenAI-compatible endpoint https://api.groq.com/openai/v1, temperature 0.
Text: settings.llm_text_model with strict json_schema. Vision: settings.llm_vision_model with json_object,
at most 3 images per request (providers/openai_compat.py).

- Public documents only, refused in code by llm/router.py before any call (decisions 0002 and 0004): the bank does
  not send its data to external AI APIs, so Groq never sees an Internal or Confidential document.
- The API key is read from settings (the root .env) and sent only in the Authorization header; never logged.
- HTTP 429 and 5xx are retried with backoff honouring retry-after (openai_compat.py).

Inputs:   LLMRequest (router has already refused anything not Public)
Outputs:  JSON + call log (model, tokens, cost)
Tests:    tests/test_llm.py: 429 retried with backoff honouring retry-after; recorded responses replayed as fixtures
          (no network)
Design:   docs/design.md §4.4, §10.3; docs/decisions/0002-groq-llm-for-prototype.md
Status:   done (see docs/file-ownership.md)
"""

import time
from collections.abc import Callable

import httpx

from app.llm.providers.openai_compat import MAX_ATTEMPTS, MAX_IMAGES, MAX_WAIT, OpenAICompatibleProvider

__all__ = ["GroqProvider", "MAX_ATTEMPTS", "MAX_IMAGES", "MAX_WAIT"]


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"
    label = "Groq"
    key_env = "GROQ_API_KEY"
    model_env = "LLM_TEXT_MODEL / LLM_VISION_MODEL"

    def __init__(self, *, api_key: str | None = None, base_url: str | None = None, text_model: str | None = None,
                 vision_model: str | None = None, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 120.0):
        from app.config import settings

        super().__init__(api_key=api_key if api_key is not None else settings.groq_api_key.get_secret_value(),
                         base_url=base_url or settings.groq_base_url,
                         text_model=text_model if text_model is not None else settings.llm_text_model,
                         vision_model=vision_model if vision_model is not None else settings.llm_vision_model,
                         client=client, sleep=sleep, timeout=timeout)
