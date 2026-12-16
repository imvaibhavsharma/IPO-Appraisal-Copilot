"""
Amazon Bedrock provider: Claude in the bank's own AWS account. An optional adapter for a deployment on AWS, not the
default (decision 0004: local -> azure_openai -> none). It may see Public documents only (llm/router.py).

- Configuration only in the prototype: no AWS account was available, so it is tested against a fake client and has
  never been called for real.
- Needs Anthropic's SDK (pip install -e ".[bedrock]"), imported only when a client is built. It calls the Messages API
  on Bedrock's bedrock-mantle endpoint.
- Settings: BEDROCK_REGION, BEDROCK_TEXT_MODEL (Bedrock's form: the anthropic. prefix, no date),
  BEDROCK_VISION_MODEL (empty: no vision cross-check), BEDROCK_TIMEOUT. Access to the model must be enabled in the AWS
  account.
- Region: ap-south-1 (Mumbai) offers Claude through the global endpoint type only, so AWS may process a request in
  another country. So the router gives Bedrock Public documents only (decided 17 Dec 2026). Widening it needs the
  bank's and AWS's confirmation that processing stays in India, then a change to router.ALLOWED.
- Credentials: the default AWS chain only (role, profile or environment). None is a setting of ours, logged or put in
  an error.
- No temperature: Claude Opus 5.5 refuses sampling settings (HTTP 400), so two fresh calls may differ. The same answer
  on a re-run comes from our cache (llm/cache.py).
- Text prompts marked strict in schemas/llm_io.py send their JSON schema, without maxItems (the API refuses that
  keyword); the adapter still checks the answer against the full schema. Vision sends no schema.
- HTTP 429 and 5xx are retried with backoff, at most 4 attempts, as in providers/openai_compat.py; the SDK's own
  retries are off. Other errors are refused with the status or the exception type only. A refusal by the model is
  refused with its category.

Inputs:   LLMRequest
Outputs:  ProviderReply
Tests:    tests/test_bedrock.py: a fake client; no network and no `anthropic` package
Design:   docs/design.md §10.3; docs/decisions/0004-llm-routing-inside-the-bank.md
Status:   done, configuration only (see docs/file-ownership.md)
"""

import base64
import json
import time
from collections.abc import Callable
from typing import Any

from app.llm.adapter import LLMError, LLMRequest, ProviderReply, user_message
from app.llm.providers.openai_compat import MAX_ATTEMPTS, MAX_IMAGES, MAX_WAIT
from app.schemas.llm_io import BY_PROMPT

MAX_TOKENS = 16000


def _sendable(schema: dict[str, Any]) -> dict[str, Any]:
    """A copy of the schema without maxItems, which the API refuses; the limit is said in the description instead."""
    out = {k: v for k, v in schema.items() if k != "maxItems"}
    if "maxItems" in schema:
        out["description"] = f"{schema.get('description', '')} At most {schema['maxItems']} items.".strip()
    if "properties" in schema:
        out["properties"] = {name: _sendable(sub) for name, sub in schema["properties"].items()}
    if "items" in schema:
        out["items"] = _sendable(schema["items"])
    return out


def _wait(error: Exception, attempt: int) -> float:
    headers = getattr(getattr(error, "response", None), "headers", {})
    try:
        return min(float(headers.get("retry-after", "")), MAX_WAIT)
    except ValueError:
        return min(2.0 ** attempt, MAX_WAIT)


class BedrockProvider:
    name = "bedrock"

    def __init__(self, *, region: str | None = None, text_model: str | None = None, vision_model: str | None = None,
                 client: Any = None, sleep: Callable[[float], None] = time.sleep, timeout: float | None = None):
        from app.config import settings

        self.text_model = text_model if text_model is not None else settings.bedrock_text_model
        self.vision_model = vision_model if vision_model is not None else settings.bedrock_vision_model
        self.client, self.sleep = client, sleep
        self._missing = ""                              # why there is no client; said at the call, not here
        if client is None:
            region = region if region is not None else settings.bedrock_region
            try:
                from anthropic import AnthropicBedrockMantle
            except ImportError:
                self._missing = 'the anthropic package is not installed (pip install -e ".[bedrock]")'
            else:
                if region:
                    self.client = AnthropicBedrockMantle(
                        aws_region=region, timeout=timeout if timeout is not None else settings.bedrock_timeout,
                        max_retries=0)
            if not region:
                self._missing = "BEDROCK_REGION is not set"

    def model_for(self, req: LLMRequest) -> str:
        model = self.vision_model if req.images else self.text_model
        if not model:
            raise LLMError(f"Bedrock model not set ({'BEDROCK_VISION_MODEL' if req.images else 'BEDROCK_TEXT_MODEL'} "
                           "in .env)")
        return model

    def _body(self, req: LLMRequest, system: str) -> dict[str, Any]:
        if len(req.images) > MAX_IMAGES:
            raise LLMError(f"at most {MAX_IMAGES} images per request")
        content: list[dict[str, Any]] = [{"type": "text", "text": user_message(req)}] + [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": base64.b64encode(i).decode()}} for i in req.images]
        body: dict[str, Any] = {"model": self.model_for(req), "max_tokens": MAX_TOKENS, "system": system,
                                "messages": [{"role": "user", "content": content}]}
        if BY_PROMPT[req.prompt_id][1] == "strict":
            body["output_config"] = {"format": {"type": "json_schema", "schema": _sendable(req.output_schema)}}
        return body

    def _send(self, body: dict[str, Any]) -> Any:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self.client.messages.create(**body)
            except Exception as e:                      # the SDK's classes cannot be named: it may not be installed
                status = getattr(e, "status_code", None)
                if status is None:
                    raise LLMError(f"Bedrock request failed: {type(e).__name__}") from None
                if status != 429 and status < 500:
                    raise LLMError(f"Bedrock HTTP {status}") from None
                if attempt == MAX_ATTEMPTS:
                    raise LLMError(f"Bedrock HTTP {status} after {MAX_ATTEMPTS} attempts") from None
                self.sleep(_wait(e, attempt))
        raise LLMError("unreachable")

    def complete_json(self, req: LLMRequest, system: str) -> ProviderReply:
        if self.client is None:
            raise LLMError(f"Bedrock: {self._missing}")
        body = self._body(req, system)
        response = self._send(body)
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None)
            raise LLMError("Bedrock refused the request" + (f" ({category})" if category else ""))
        try:
            data = json.loads(next((b.text for b in response.content if b.type == "text"), ""))
        except json.JSONDecodeError:
            data = None                                 # the adapter refuses it (and retries once)
        return ProviderReply(data, response.model or body["model"], response.usage.input_tokens,
                             response.usage.output_tokens)
