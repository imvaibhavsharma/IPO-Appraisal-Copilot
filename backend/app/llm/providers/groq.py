"""
Groq provider (prototype phase): OpenAI-compatible endpoint https://api.groq.com/openai/v1, temperature 0.
Text: settings.llm_text_model with strict json_schema. Vision: settings.llm_vision_model with json_object,
at most 3 images per request.

Inputs:   LLMRequest (router has already refused anything not Public)
Outputs:  JSON + call log (model, tokens, cost)
Tests:    429 retried with backoff honouring retry-after; recorded responses replayed as fixtures (no network)
Design:   docs/design.md §4.4, §10.3; docs/decisions/0002-groq-llm-for-prototype.md
Status:   stub (see docs/file-ownership.md)
"""
