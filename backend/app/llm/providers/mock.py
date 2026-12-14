"""
Deterministic mock provider returning fixtures from tests/fixtures/llm/. Default in local dev.

- A fixture is one JSON file per prompt ID and request: tests/fixtures/llm/<prompt_id>/<request key>.json with the
  recorded response, the model that gave it, tokens and when it was recorded. Recorded from real Groq calls with
  record_fixture (scripts/record_llm_fixtures.py); hand-written ones say so in "model".
- No fixture for a request: FixtureMissing (an LLMError), never an invented answer. No network, ever.

Inputs:   LLMRequest
Outputs:  fixture JSON
Tests:    used by all unit tests; no network
Design:   docs/design.md §11
Status:   done (see docs/file-ownership.md)
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.llm.adapter import LLMError, LLMRequest, LLMResult, ProviderReply, request_key

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "llm"


class FixtureMissing(LLMError):
    pass


def fixture_path(req: LLMRequest, root: Path = FIXTURES) -> Path:
    return root / req.prompt_id / f"{request_key(req)[:24]}.json"


class MockProvider:
    name = "mock"

    def __init__(self, root: Path | None = None):
        self.root = root or FIXTURES

    def model_for(self, req: LLMRequest) -> str:
        return "mock"

    def complete_json(self, req: LLMRequest, system: str) -> ProviderReply:
        path = fixture_path(req, self.root)
        if not path.exists():
            raise FixtureMissing(f"no recorded response for {req.prompt_id} ({path.name})")
        body = json.loads(path.read_text(encoding="utf-8"))
        return ProviderReply(body["response"], f"mock:{body.get('model', '?')}", body.get("tokens_in", 0),
                             body.get("tokens_out", 0))


def record_fixture(req: LLMRequest, result: LLMResult, root: Path | None = None) -> Path:
    """Write a real response as the fixture the mock replays for the same request."""
    path = fixture_path(req, root or FIXTURES)
    path.parent.mkdir(parents=True, exist_ok=True)
    body: dict[str, Any] = {"prompt": f"{req.prompt_id}.{req.prompt_version}", "model": result.model,
                            "provider": result.provider, "tokens_in": result.tokens_in,
                            "tokens_out": result.tokens_out, "recorded_at": datetime.now(UTC).isoformat(),
                            "response": result.data}
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
