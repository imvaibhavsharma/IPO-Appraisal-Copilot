"""
Local provider: a self-hosted open-weight model behind an OpenAI-compatible endpoint, on the bank's own servers
(Ollama on a laptop, vLLM on a server). The production default (decision 0004): the model goes to the data, never
the data to an outside model, so it may see Public, Internal and Confidential documents (llm/router.py).

- Settings: LOCAL_LLM_BASE_URL (default http://localhost:11434/v1, Ollama), LOCAL_LLM_TEXT_MODEL,
  LOCAL_LLM_VISION_MODEL (empty: no vision cross-check), LOCAL_LLM_API_KEY (optional; vLLM can require one),
  LOCAL_LLM_TIMEOUT (seconds; a small model on a CPU is slow), LOCAL_LLM_MAX_TOKENS (a cap on each answer: a small
  model can repeat itself without end; on the bank run of 17 Dec phi4-mini ran ~2,800 tokens into a timeout).
- Same protocol and retries as Groq (providers/openai_compat.py): temperature 0, strict json_schema for text.

Inputs:   LLMRequest
Outputs:  ProviderReply
Tests:    tests/test_llm_routing.py: Confidential request accepted; no key sent when none is set; errors carry the
          status, never the key (no network)
Design:   docs/design.md §10.3; docs/decisions/0004-llm-routing-inside-the-bank.md
Status:   done (see docs/file-ownership.md)
"""

import time
from collections.abc import Callable

import httpx

from app.llm.providers.openai_compat import OpenAICompatibleProvider


class LocalProvider(OpenAICompatibleProvider):
    name = "local"
    label = "local model server"
    key_env = ""                                          # optional
    model_env = "LOCAL_LLM_TEXT_MODEL / LOCAL_LLM_VISION_MODEL"

    def __init__(self, *, api_key: str | None = None, base_url: str | None = None, text_model: str | None = None,
                 vision_model: str | None = None, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep, timeout: float | None = None):
        from app.config import settings

        super().__init__(
            api_key=api_key if api_key is not None else settings.local_llm_api_key.get_secret_value(),
            base_url=base_url or settings.local_llm_base_url,
            text_model=text_model if text_model is not None else settings.local_llm_text_model,
            vision_model=vision_model if vision_model is not None else settings.local_llm_vision_model,
            client=client, sleep=sleep, timeout=timeout if timeout is not None else settings.local_llm_timeout)
        self.max_tokens = settings.local_llm_max_tokens
