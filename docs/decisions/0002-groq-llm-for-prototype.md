# 0002 · LLM provider for the prototype: Groq, Public documents only

**Status:** Accepted (12 Dec 2026) · **Design:** §4.4, §10.3, §11 · **Replaces for now:** Bedrock as default

**Context.** No Bedrock access and no OpenAI key during the prototype phase. AWS and ChatGPT may be provided in the
finale, or case by case.

**Decision.**
- Extraction is built around the table parser first, with the `mock` provider as the default, so the LLM is used as
  little as possible.
- A `groq` provider is added behind `llm/adapter.py`: OpenAI-compatible endpoint `https://api.groq.com/openai/v1`,
  temperature 0. Text model `openai/gpt-oss-120b` with strict `json_schema`; vision model `qwen/qwen3.8-27b` with
  `json_object`, at most 3 images per request. Model IDs are to be confirmed in the Groq console and are set through
  `LLM_TEXT_MODEL` and `LLM_VISION_MODEL`, never hard-coded.
- `llm/router.py` treats `groq` like `openai`: it accepts `confidentiality == "Public"` only and refuses anything else
  in code. Internal and Confidential documents (policy extract, exposure summary, even simulated) never reach it.
- HTTP 429 is retried with backoff that honours the `retry-after` header. Every call logs model, tokens and cost.
- Real responses are recorded as fixtures in `tests/fixtures/llm/`; `mock` stays the default for tests (no network).

**Consequence.** Bedrock stays in the design as the production default and returns when the sandbox is available,
with no change outside `llm/providers/`.
