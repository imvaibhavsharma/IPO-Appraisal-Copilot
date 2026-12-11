"""
Routing by confidentiality: Internal/Confidential documents can never reach the ChatGPT API.

Inputs:   LLMRequest, settings
Outputs:  provider instance
Tests:    Confidential + openai → refused in code
Design:   docs/design.md §10.3
Status:   stub (see docs/file-ownership.md)
"""
