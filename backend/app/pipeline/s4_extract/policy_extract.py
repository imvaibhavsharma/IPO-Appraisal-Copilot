"""
Reads the scanned Investment Policy extract (bank-level, Confidential): policy version, effective date
and the clause reference for each rule R1–R7 and each limit.

Inputs:   OCR'd policy pages (s2_parse/ocr.py)
Outputs:  proposed policy version + effective date and clause refs, all Pending until a human confirms.
          Never edits thresholds in catalogue/policy_rules.yaml; differences are raised for a rule change
          under maker-checker.
Tests:    unconfirmed version keeps the overall conclusion at Manual review; a redacted clause blocks it
Design:   docs/design.md §4.1 (policy version confirmed by a human), §8, §8.2, §10.3 (Bedrock only)
Status:   stub (see docs/file-ownership.md)
"""
