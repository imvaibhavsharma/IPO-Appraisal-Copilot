"""
Result cache keyed by checksum, page range, model ID, prompt version and code version.

Inputs:   cache key parts
Outputs:  cached result or miss
Tests:    same key → identical result; any part changes → miss
Design:   docs/design.md §10.4
Status:   stub (see docs/file-ownership.md)
"""
