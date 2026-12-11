"""
Single interface for every LLM call (text and vision). Nothing else imports a provider SDK.

Inputs:   prompt ID + version, data blocks, schema, document confidentiality
Outputs:  validated JSON + call log (model, prompt, tokens, cost)
Tests:    mock provider returns fixtures; timeouts, backoff, circuit breaker
Design:   docs/design.md §4.4, §10.3
Status:   stub (see docs/file-ownership.md)
"""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class LLMRequest:
    prompt_id: str
    prompt_version: str
    data_blocks: list[str]          # document text, always passed as data, never as instructions
    images: list[bytes]
    output_schema: dict
    confidentiality: str            # Public | Internal | Confidential


class LLMProvider(Protocol):
    name: str

    def complete_json(self, req: LLMRequest) -> dict[str, Any]: ...

def call_llm(req: LLMRequest) -> dict:
    """Route, check cache, call provider, validate, log."""
    raise NotImplementedError
