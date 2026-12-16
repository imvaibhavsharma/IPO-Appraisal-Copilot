# 0004 · LLM routing: the model runs inside the bank, or not at all

**Status:** Accepted (16 Dec 2026) · **Design:** §10.3, §11, §14.1 · **Replaces:** Bedrock as the production default
(decision 0002's consequence)

**Context.** In the 14 Dec 2026 webinar the bank said that banks do not send data to external AI APIs, and that
AU Small Finance Bank works on Microsoft (Copilot). AWS credits are a perk for the hackathon finale, not the bank's
platform. So Bedrock, as a production default, does not fit the bank: the bank's IPO documents are filed as
Confidential, and the bank would not send them to an outside model.

**Decision.** Providers, in production order. All of them sit behind `llm/adapter.py`; `llm/router.py` decides in
code which documents each may see.

1. `local`: a self-hosted open-weight model behind an OpenAI-compatible endpoint (Ollama for a laptop, vLLM for a
   server), on the bank's own servers. Public, Internal and Confidential documents.
2. `azure_openai`: Azure OpenAI in the bank's own Azure tenant. Public, Internal and Confidential documents.
3. `none`: no model. The AI narrative sections print "Not available" and the vision cross-check is skipped. Every
   extracted, calculated and policy value is unchanged, because the LLM never computes or decides.

`groq` stays Public-only and is labelled prototype only. `openai` stays Public-only and optional. `bedrock` becomes an
optional adapter for a deployment on AWS, built only if time remains.

**Addendum (16 Dec 2026).** The Bedrock adapter was built (configuration only, no AWS account). In ap-south-1 AWS
serves Claude through its global endpoint only, so a request may be processed outside India. Bedrock is therefore
Public-only, like Groq, until the bank and AWS confirm processing stays in India.

**Consequence.** The system works with no model at all, so a bank can adopt it before any AI service is approved.
A small open-weight model is enough because the model only extracts and drafts prose with placeholders. Every model
and API used is listed in `docs/disclosure.md`.
