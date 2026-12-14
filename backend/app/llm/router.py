"""
Routing by confidentiality: Internal/Confidential documents can never reach the Groq or ChatGPT API.

- provider_for: the provider named by settings.llm_provider (mock by default; tests always use mock).
- check_allowed: groq and openai accept a request only when its confidentiality is exactly "Public"; anything
  else (Internal, Confidential, unknown or empty) is refused in code, before any network call. The adapter checks
  again when a provider is passed in directly.

Inputs:   LLMRequest, settings
Outputs:  provider instance
Tests:    tests/test_llm.py: Confidential + groq or openai → refused in code; Public → allowed
Design:   docs/design.md §10.3; docs/decisions/0002-groq-llm-for-prototype.md
Status:   done (see docs/file-ownership.md)
"""

from app.llm.adapter import LLMError, LLMProvider, LLMRequest

PUBLIC_ONLY = frozenset({"groq", "openai"})


class ConfidentialityRefused(LLMError):
    """An Internal or Confidential input was about to go to a provider that accepts Public documents only."""


def check_allowed(req: LLMRequest, provider_name: str) -> None:
    if provider_name in PUBLIC_ONLY and req.confidentiality != "Public":
        raise ConfidentialityRefused(f"{provider_name} accepts Public documents only; this request is "
                                     f"{req.confidentiality or 'unlabelled'}")


def provider_for(req: LLMRequest, name: str | None = None) -> LLMProvider:
    from app.config import settings

    name = name or settings.llm_provider
    check_allowed(req, name)
    return get_provider(name)


def get_provider(name: str) -> LLMProvider:
    """The provider by name; every call through the adapter is still checked with check_allowed."""
    if name == "mock":
        from app.llm.providers.mock import MockProvider
        return MockProvider()
    if name == "groq":
        from app.llm.providers.groq import GroqProvider
        return GroqProvider()
    raise LLMError(f"LLM provider {name!r} is not available in the prototype")
