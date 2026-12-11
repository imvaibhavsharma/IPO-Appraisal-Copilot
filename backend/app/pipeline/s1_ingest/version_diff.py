"""
Version diff between two declared versions of a document (DRHP → RHP → addendum, revised price band ad).

Inputs:   old and new Document (same case and type, linked by "replaces"), their resolved field values
Outputs:  list of changed fields (field, old value + page, new value + page); later version wins
Tests:    Tonbo DRHP ~1.81 crore offer shares vs RHP 1,21,74,046 is listed as a change
Design:   docs/design.md §4.1, §9.1, §16.1, §16.2; idea-phase deck slide 9 (item 2)
Status:   stub (see docs/file-ownership.md)
"""
