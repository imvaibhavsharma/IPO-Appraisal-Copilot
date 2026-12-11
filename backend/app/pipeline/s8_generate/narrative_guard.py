"""
LLM writes with placeholders; code fills numbers; post-check rejects unverified numbers and uncited claims.

Inputs:   narrative draft, verified IDs
Outputs:  safe narrative or NarrativeGuardError
Tests:    '34.2%' not in verified data → blocked
Design:   docs/design.md §4.9
Status:   stub (see docs/file-ownership.md)
"""
