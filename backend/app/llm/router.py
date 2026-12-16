"""
Routing by confidentiality (decision 0004): the model goes to the data, never the data to an outside model.

- ALLOWED: the documents each provider may see. `local` (a self-hosted open-weight model) and `azure_openai` (Azure
  OpenAI in the bank's own tenant) run inside the bank: Public, Internal and Confidential. `groq` (prototype only)
  and `openai` are external APIs: Public only. `none`: no model at all. `bedrock` is an optional adapter, Public
  only: in ap-south-1 AWS serves Claude through its global endpoint, so a request may be processed outside India
  (decision 0004). `mock` replays recorded answers.
- check_allowed refuses a request whose confidentiality the provider may not see, in code, before any network call.
  The adapter checks again when a provider is passed in directly. A provider not listed (a test double) is not
  restricted.
- provider_for: the provider named by settings.llm_provider (mock by default; tests always use mock). `none`
  raises LLMDisabled: callers say the AI output is not available and go on.
- allowed_levels: what a provider may see, so a caller can choose its inputs (the narrative's RHP and values).

Inputs:   LLMRequest, settings
Outputs:  provider instance
Tests:    tests/test_llm.py, tests/test_llm_routing.py: Confidential + groq or openai → refused in code; local and
          azure_openai → allowed; none → no model
Design:   docs/design.md §10.3; docs/decisions/0002-groq-llm-for-prototype.md, 0004-llm-routing-inside-the-bank.md
Status:   done (see docs/file-ownership.md)
"""

from app.llm.adapter import LLMError, LLMProvider, LLMRequest

ALL_LEVELS = frozenset({"Public", "Internal", "Confidential"})
ALLOWED: dict[str, frozenset[str]] = {
    "local": ALL_LEVELS,                     # self-hosted open-weight model, inside the bank
    "azure_openai": ALL_LEVELS,              # Azure OpenAI in the bank's own tenant
    "bedrock": frozenset({"Public"}),        # optional adapter; global endpoint: processing may leave India
    "mock": ALL_LEVELS,                      # recorded answers, no network
    "groq": frozenset({"Public"}),           # external API: prototype only
    "openai": frozenset({"Public"}),         # external API: optional
    "none": frozenset(),                     # no model
}
PUBLIC_ONLY = frozenset(n for n, levels in ALLOWED.items() if levels == {"Public"})
PROTOTYPE_ONLY = frozenset({"groq"})


class ConfidentialityRefused(LLMError):
    """An Internal or Confidential input was about to go to a provider that accepts Public documents only."""


class LLMDisabled(LLMError):
    """No model is configured (LLM_PROVIDER=none): the AI output is not available, nothing else changes."""


def allowed_levels(provider_name: str) -> frozenset[str]:
    return ALLOWED.get(provider_name, ALL_LEVELS)


def check_allowed(req: LLMRequest, provider_name: str) -> None:
    levels = ALLOWED.get(provider_name)
    if levels is not None and req.confidentiality not in levels:
        raise ConfidentialityRefused(f"{provider_name} accepts {', '.join(sorted(levels)) or 'no'} documents only; "
                                     f"this request is {req.confidentiality or 'unlabelled'}")


def provider_for(req: LLMRequest, name: str | None = None) -> LLMProvider:
    from app.config import settings

    name = name or settings.llm_provider
    if name == "none":
        raise LLMDisabled("no model: LLM_PROVIDER=none")
    check_allowed(req, name)
    return get_provider(name)


def get_provider(name: str) -> LLMProvider:
    """The provider by name; every call through the adapter is still checked with check_allowed."""
    if name == "none":
        raise LLMDisabled("no model: LLM_PROVIDER=none")
    if name == "mock":
        from app.llm.providers.mock import MockProvider
        return MockProvider()
    if name == "local":
        from app.llm.providers.local import LocalProvider
        return LocalProvider()
    if name == "azure_openai":
        from app.llm.providers.azure_openai import AzureOpenAIProvider
        return AzureOpenAIProvider()
    if name == "bedrock":
        from app.llm.providers.bedrock import BedrockProvider
        return BedrockProvider()
    if name == "groq":
        from app.llm.providers.groq import GroqProvider
        return GroqProvider()
    raise LLMError(f"LLM provider {name!r} is not available in the prototype")
