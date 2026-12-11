"""
Resolves each field from candidates via source hierarchy; raises Conflict beyond tolerance.

Inputs:   candidates + catalogue/source_hierarchy.yaml
Outputs:  Extracted Field Records + exceptions
Tests:    never silently picks; dependents Unsupported
Design:   docs/design.md §4.6, §9.1
Status:   stub (see docs/file-ownership.md)
"""
