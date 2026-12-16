# K9 brief: Bedrock adapter (optional LLM provider)

**For:** Kushagra · **From:** Vaibhav · **Written:** 17 Dec 2026 · **Due:** 18 Dec, 6 pm (the freeze is the morning of 19 Dec)
**Size:** about 2–3 hours · **Needs:** the repo only. No AWS account, no PDFs, no Docker.

## 1. What and why

Add an Amazon Bedrock provider so the app *can* run Claude inside a bank's AWS account. It is an **optional
adapter, not the default**. The bank told us it does not send data to external AI APIs and works on Microsoft, so
the production order is `local` (self-hosted model) → `azure_openai` → `none`
([decision 0004](../decisions/0004-llm-routing-inside-the-bank.md), design §10.3). Bedrock is there for a deployment
on AWS, such as the hackathon finale's sandbox.

We have no Bedrock access, so this is **built and tested against a fake client, never called for real**. Say so
in the file's header, like `providers/azure_openai.py` does.

## 2. Before you start

```bash
git checkout main && git pull           # main at ee72205 or later
git checkout -b feat/bedrock-adapter
make test                               # all pass (the skip count depends on what is installed)
```

Read these first (about 15 minutes):

- `backend/app/llm/adapter.py`: the `LLMProvider` protocol (`name`, `model_for(req)`, `complete_json(req, system)`),
  `ProviderReply`, `user_message(req)`, and how `call_llm` validates the answer and retries once.
- `backend/app/llm/providers/azure_openai.py`: the closest example (configuration only, tested with a fake).
- `backend/app/llm/router.py`: `ALLOWED` already lists `bedrock` for every level; `get_provider` does not build it yet.
- `backend/app/schemas/llm_io.py`: `BY_PROMPT` says which prompt is sent `strict` and which `json_object`.
- `backend/tests/test_llm_routing.py`: how the local and Azure providers are tested without a network.

## 3. Files you may touch

| File | Change |
| --- | --- |
| `backend/app/llm/providers/bedrock.py` | **New.** The provider. |
| `backend/tests/test_bedrock.py` | **New.** Its tests. |
| `backend/app/llm/router.py` | Add a `bedrock` branch to `get_provider` only. Nothing else. |
| `backend/app/config.py` | Add the Bedrock settings below, next to the Azure ones. |
| `backend/pyproject.toml` | Add an optional extra `bedrock = ["anthropic[bedrock]>=…"]`. Not a core dependency. |
| `.env.example` | The Bedrock settings, empty. |
| `docs/file-ownership.md` | Row 78: owner Kushagra, status done, new description. |
| `docs/design.md` | §14.1 "Not built in the prototype": take out the Bedrock line. §10.3 table: add "configuration only" to `bedrock`, as for `azure_openai`. |

**Do not touch** `docs/disclosure.md`, `docs/technical-note.md`, `docs/roadmap.md` or `infra/aws-plan.md`. I have
uncommitted edits in them and will add Bedrock there myself. Don't touch any other `app/` file either. If you think
one needs changing, ask me first.

## 4. How the provider must work

Use Anthropic's official Python SDK client for Bedrock, not raw boto3 calls:

```python
from anthropic import AnthropicBedrockMantle          # pip install "anthropic[bedrock]"
client = AnthropicBedrockMantle(aws_region="ap-south-1")
```

- **Import it lazily**, inside `__init__` and only when no `client` is passed in. The tests pass a fake client, so
  the test suite must pass **without** the `anthropic` package installed.
- **Auth:** the default AWS credentials chain only (role, profile or environment). No key setting of ours, and never
  a key in `.env.example`, a log or an error message.
- **Settings** (in `config.py`):
  - `bedrock_region: str = "ap-south-1"`. Mumbai is listed for Claude in Amazon Bedrock.
  - `bedrock_text_model: str = "anthropic.claude-opus-5-5"`.
  - `bedrock_vision_model: str = ""`. Empty means no vision cross-check, the same rule as the other providers.
  - `bedrock_timeout: float = 120.0`.
- **Model ID:** use the Bedrock form with the `anthropic.` prefix and no date suffix. Model access must be enabled
  in the AWS account: put that in the header, not in code.
- **One call per request:** `client.messages.create(model=..., max_tokens=16000, system=system, messages=[...])`.
  - User content is `user_message(req)` as a text block.
  - Each image in `req.images` is an `{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ...}}`
    block. Allow at most 3 images, as `openai_compat.MAX_IMAGES` does.
- **JSON output:**
  - If `llm_io.BY_PROMPT[req.prompt_id]` is `strict`, send
    `output_config={"format": {"type": "json_schema", "schema": req.output_schema}}`.
  - If it is `json_object` (vision), send **no** `output_config`, because that schema is not closed. Parse the text
    as JSON; the adapter's validation is the check.
  - Read the answer with `next(b.text for b in response.content if b.type == "text")` and `json.loads` it. If it
    doesn't parse, return `ProviderReply(None, ...)`; the adapter retries once, then refuses. Never repair it.
- **No sampling parameters.** Claude Opus 5.5 rejects `temperature`, `top_p` and `top_k` with a 400. So unlike Groq,
  do **not** send `temperature=0`. Reproducibility comes from our cache (`llm/cache.py`), and the header must say so.
- **Refusal:** if `response.stop_reason == "refusal"`, raise `LLMError("Bedrock refused the request (<category>)")`.
  Take the category from `response.stop_details` when present. The section then stays "Not available" with the reason.
- **Errors:**
  - Turn SDK exceptions (throttling, timeouts, access denied) into `LLMError` with the status or exception type only.
    Never put the request body or credentials in the message.
  - Retry throttling (429) and 5xx at most 4 times with backoff, as `openai_compat.complete_json` does. Inject `sleep`
    so the tests don't wait.
- **Tokens:** return `ProviderReply(data, response.model or model, response.usage.input_tokens, response.usage.output_tokens)`.
- **Router:** in `get_provider`, add `if name == "bedrock": return BedrockProvider()`. `ALLOWED["bedrock"]` stays
  every level: the data stays in the bank's own AWS account.

## 5. Tests (write them first; no network, no `anthropic` package)

Build a tiny fake client with `messages.create(**kwargs)` that records the kwargs and returns an object with `content`,
`stop_reason`, `stop_details`, `model` and `usage`. Then cover:

1. A Confidential narrative request goes through `call_llm` to Bedrock and is allowed. The kwargs carry the model ID,
   the system prompt, the `<data>` blocks, and `output_config` with the request's schema. There is **no**
   `temperature`.
2. A vision request with 2 images sends 2 base64 image blocks and **no** `output_config`. A request with 4 images is
   refused.
3. A non-JSON answer twice raises `LLMError` (the adapter's retry). A `refusal` stop reason raises `LLMError` naming
   the category.
4. A throttling error three times, then success: the result comes back after 3 sleeps. Five throttles in a row:
   `LLMError` without the request text in it.
5. An empty `bedrock_text_model` raises `LLMError` naming `BEDROCK_TEXT_MODEL`.
6. `router.get_provider("bedrock")` builds the provider from settings (pass a fake client through a monkeypatched
   factory, or test `model_for` only). `router.allowed_levels("bedrock")` is all three levels.

Then run `make test` and `make lint`. Both must be green, with the full suite, not just your file.

## 6. Done means

- [ ] `providers/bedrock.py` has the contract header used in this repo: what it does, Inputs, Outputs, Tests,
      Design, Status "done, configuration only". It also states that no AWS account was available, so it has never
      been called for real.
- [ ] The tests above pass, the full suite and ruff are green, and the suite passes without `anthropic` installed.
- [ ] `file-ownership.md` row 78 and design §10.3 and §14.1 are updated as in §3.
- [ ] No secret, account ID, ARN or bank data anywhere in the diff.
- [ ] Open a pull request to `main` and tell me. I'll review and merge it. Don't merge it yourself.

## 7. If you get stuck

- **Not sure about an SDK detail** (a field name, an exception class)? Check Anthropic's page
  "Claude in Amazon Bedrock" (platform.claude.com, build-with-claude) or the `anthropic` SDK source. Don't guess.
  If it stays unclear, keep the fake-client tests and write the open point in the header.
- **Anything that would change** the router's rules, the adapter or the prompts: stop and message me first.
