"""
Single interface for every LLM call (text and vision). Nothing else imports a provider SDK.

- A request names its prompt (llm/prompts/<id>.<version>.md, the system message), a short task, the data blocks
  (document text and verified values, always passed inside <data> tags as data, never as instructions), images,
  the JSON schema the answer must follow, and the confidentiality of the most restricted input.
- call_llm: the router picks the provider and refuses Internal or Confidential inputs for groq and openai; the
  cache (keyed by the request, provider, model, prompt and code version) answers repeats; the reply is validated
  against the schema (a fixed subset: object, array, string, integer, number, boolean, enum, required,
  additionalProperties false), retried once when invalid, then refused with LLMError. Never repaired or guessed.
- The call log (provider, model, prompt, tokens, cost when priced, cached) comes back with the result; the caller
  writes it to the audit trail.

Inputs:   prompt ID + version, task, data blocks, images, schema, confidentiality
Outputs:  LLMResult: validated JSON + call log
Tests:    tests/test_llm.py: mock provider replays fixtures; invalid JSON retried once then refused; cache hit; the
          router refuses Confidential for groq; Groq 429 retried honouring retry-after
Design:   docs/design.md §4.4, §10.3; docs/decisions/0002-groq-llm-for-prototype.md
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

CODE_VERSION = "llm.1"
PROMPTS = Path(__file__).resolve().parent / "prompts"


class LLMError(RuntimeError):
    """The call failed or the answer is not valid JSON for its schema (after one retry)."""


@dataclass(frozen=True)
class LLMRequest:
    prompt_id: str
    prompt_version: str
    data_blocks: list[str]          # document text, always passed as data, never as instructions
    images: list[bytes]
    output_schema: dict
    confidentiality: str            # Public | Internal | Confidential (the most restricted input)
    task: str = ""                  # what to do with the data, in one or two sentences


@dataclass(frozen=True)
class ProviderReply:
    data: Any
    model: str
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True)
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    prompt_id: str
    prompt_version: str
    request_key: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: Decimal | None = None
    cached: bool = False
    attempts: int = 1

    def log(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "prompt": f"{self.prompt_id}.{self.prompt_version}",
                "request_key": self.request_key, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "cost_usd": None if self.cost_usd is None else str(self.cost_usd), "cached": self.cached,
                "attempts": self.attempts}


class LLMProvider(Protocol):
    name: str

    def model_for(self, req: LLMRequest) -> str: ...

    def complete_json(self, req: LLMRequest, system: str) -> ProviderReply: ...


class Cache(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...

    def put(self, key: str, value: dict[str, Any]) -> None: ...


def load_prompt(prompt_id: str, version: str) -> str:
    path = PROMPTS / f"{prompt_id}.{version}.md"
    if not path.exists():
        raise LLMError(f"no prompt {prompt_id}.{version}")
    text = path.read_text(encoding="utf-8")
    if "status: stub" in text.splitlines()[0]:
        raise LLMError(f"prompt {prompt_id}.{version} is a stub")
    return text


def request_key(req: LLMRequest) -> str:
    """The request's identity: prompt (and its text), task, data, images, schema. Not the provider or model."""
    body = {"prompt": f"{req.prompt_id}.{req.prompt_version}",
            "prompt_sha": hashlib.sha256(load_prompt(req.prompt_id, req.prompt_version).encode()).hexdigest(),
            "task": req.task, "data": req.data_blocks, "images": [hashlib.sha256(i).hexdigest() for i in req.images],
            "schema": req.output_schema}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def user_message(req: LLMRequest) -> str:
    blocks = "\n".join(f"<data>\n{b}\n</data>" for b in req.data_blocks)
    return f"{req.task}\n\n{blocks}" if req.task else blocks


# --- schema check (a fixed subset; never eval) --------------------------------------------------------------
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def validate(value: Any, schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    kind = schema.get("type")
    if kind in ("integer", "number"):
        ok = isinstance(value, int) and not isinstance(value, bool) if kind == "integer" else \
            isinstance(value, int | float) and not isinstance(value, bool)
        if not ok:
            return [f"{path}: not {kind}"]
    elif kind in _TYPES and not isinstance(value, _TYPES[kind]):
        return [f"{path}: not {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if kind == "object":
        props = schema.get("properties", {})
        errors += [f"{path}.{k}: required" for k in schema.get("required", []) if k not in value]
        if schema.get("additionalProperties") is False:
            errors += [f"{path}.{k}: not allowed" for k in value if k not in props]
        for k, sub in props.items():
            if k in value:
                errors += validate(value[k], sub, f"{path}.{k}")
    if kind == "array" and "items" in schema:
        for i, item in enumerate(value):
            errors += validate(item, schema["items"], f"{path}[{i}]")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
    return errors


# --- the call -----------------------------------------------------------------------------------------------
@dataclass
class _Pricing:
    per_mtok_in: Decimal | None = None
    per_mtok_out: Decimal | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _cost(reply: ProviderReply, pricing: _Pricing) -> Decimal | None:
    if pricing.per_mtok_in is None or pricing.per_mtok_out is None:
        return None
    return (Decimal(reply.tokens_in) * pricing.per_mtok_in + Decimal(reply.tokens_out) * pricing.per_mtok_out) \
        / Decimal(1_000_000)


def call_llm(req: LLMRequest, *, provider: LLMProvider | None = None, cache: Cache | None = None) -> LLMResult:
    """Route, check the cache, call the provider, validate (one retry), return the result with its call log."""
    from app.config import settings
    from app.llm import router

    provider = provider or router.provider_for(req)
    router.check_allowed(req, provider.name)                        # also when a provider is passed in
    system = load_prompt(req.prompt_id, req.prompt_version)
    key = request_key(req)
    model = provider.model_for(req)
    cache_key = hashlib.sha256(f"{key}|{provider.name}|{model}|{CODE_VERSION}".encode()).hexdigest()
    if cache is not None and (hit := cache.get(cache_key)) is not None:
        return LLMResult(hit["data"], provider.name, model, req.prompt_id, req.prompt_version, key,
                         hit.get("tokens_in", 0), hit.get("tokens_out", 0), None, cached=True, attempts=0)
    pricing = _Pricing(Decimal(settings.llm_price_in_per_mtok) if settings.llm_price_in_per_mtok else None,
                       Decimal(settings.llm_price_out_per_mtok) if settings.llm_price_out_per_mtok else None)
    problems: list[str] = []
    for attempt in (1, 2):
        reply = provider.complete_json(req, system)
        problems = ["$: not a JSON object"] if not isinstance(reply.data, dict) else \
            validate(reply.data, req.output_schema)
        if not problems:
            if cache is not None:
                cache.put(cache_key, {"data": reply.data, "tokens_in": reply.tokens_in,
                                      "tokens_out": reply.tokens_out, "model": reply.model})
            return LLMResult(reply.data, provider.name, reply.model, req.prompt_id, req.prompt_version, key,
                             reply.tokens_in, reply.tokens_out, _cost(reply, pricing), attempts=attempt)
    raise LLMError(f"{req.prompt_id}: answer does not follow the schema after a retry: {problems[:5]}")
