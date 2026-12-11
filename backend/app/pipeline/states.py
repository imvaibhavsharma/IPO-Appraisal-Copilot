"""
Case state machine: Draft → Ingesting → Extracting → Analysing → In review → Approved → Archived, plus named Failed states.

Inputs:   current state, event
Outputs:  next state or error
Tests:    illegal transitions rejected; Failed keeps completed work
Design:   docs/design.md §3 Case states
Status:   done (see docs/file-ownership.md)
"""

from enum import StrEnum


class CaseState(StrEnum):
    DRAFT = "Draft"
    INGESTING = "Ingesting"
    EXTRACTING = "Extracting"
    ANALYSING = "Analysing"
    IN_REVIEW = "In review"
    APPROVED = "Approved"
    ARCHIVED = "Archived"
    FAILED_OCR = "Failed: OCR"
    FAILED_EXTRACTION = "Failed: Extraction"
    FAILED_GENERATION = "Failed: Generation"
