"""
Azure OpenAI provider: a model deployed in the bank's own Azure tenant (decision 0004: AU Small Finance Bank works
on Microsoft). Second in the production order after a self-hosted model; like it, it may see Public, Internal and
Confidential documents (llm/router.py), because the data stays inside the bank's tenant.

- Settings: AZURE_OPENAI_ENDPOINT (https://<resource>.openai.azure.com), AZURE_OPENAI_API_KEY,
  AZURE_OPENAI_API_VERSION (default 2024-10-21, which has structured outputs), AZURE_OPENAI_TEXT_DEPLOYMENT,
  AZURE_OPENAI_VISION_DEPLOYMENT (empty: no vision cross-check), AZURE_OPENAI_TIMEOUT.
- Calls <endpoint>/openai/deployments/<deployment>/chat/completions?api-version=<version> with the key in the
  api-key header. Same body and retries as the other OpenAI-compatible providers (providers/openai_compat.py).
- Configuration only in the prototype: no Azure tenant is available, so it is tested against a mocked HTTP
  transport, never a real deployment.

Inputs:   LLMRequest
Outputs:  ProviderReply
Tests:    tests/test_llm_routing.py: URL, api-key header, missing settings refused, the key never in an error
Design:   docs/design.md §10.3; docs/decisions/0004-llm-routing-inside-the-bank.md
Status:   done, configuration only (see docs/file-ownership.md)
"""

import time
from collections.abc import Callable
from typing import Any

import httpx

from app.llm.adapter import LLMError
from app.llm.providers.openai_compat import OpenAICompatibleProvider


class AzureOpenAIProvider(OpenAICompatibleProvider):
    name = "azure_openai"
    label = "Azure OpenAI"
    key_env = "AZURE_OPENAI_API_KEY"
    model_env = "AZURE_OPENAI_TEXT_DEPLOYMENT / AZURE_OPENAI_VISION_DEPLOYMENT"

    def __init__(self, *, endpoint: str | None = None, api_key: str | None = None, api_version: str | None = None,
                 text_deployment: str | None = None, vision_deployment: str | None = None,
                 client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 timeout: float | None = None):
        from app.config import settings

        super().__init__(
            api_key=api_key if api_key is not None else settings.azure_openai_api_key.get_secret_value(),
            base_url=endpoint if endpoint is not None else settings.azure_openai_endpoint,
            text_model=text_deployment if text_deployment is not None else settings.azure_openai_text_deployment,
            vision_model=(vision_deployment if vision_deployment is not None
                          else settings.azure_openai_vision_deployment),
            client=client, sleep=sleep, timeout=timeout if timeout is not None else settings.azure_openai_timeout)
        self.api_version = api_version or settings.azure_openai_api_version

    def _check(self) -> None:
        if not self.base_url:
            raise LLMError("AZURE_OPENAI_ENDPOINT is not set")
        super()._check()

    def _url(self, body: dict[str, Any]) -> str:
        return f"{self.base_url}/openai/deployments/{body['model']}/chat/completions?api-version={self.api_version}"

    def _headers(self) -> dict[str, str]:
        return {"api-key": self._key}
