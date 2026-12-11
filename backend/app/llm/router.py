"""
Routing by confidentiality: Internal/Confidential documents can never reach the Groq or ChatGPT API.

Inputs:   LLMRequest, settings
Outputs:  provider instance
Tests:    Confidential + groq or openai → refused in code
Design:   docs/design.md §10.3
Status:   stub (see docs/file-ownership.md)
"""
