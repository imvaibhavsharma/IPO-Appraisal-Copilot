"""
Case endpoints: create case, set appraisal as-of time, read state, list versions.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    create -> state Draft; as-of time required before extraction
Design:   docs/design.md §3, §5.6
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
