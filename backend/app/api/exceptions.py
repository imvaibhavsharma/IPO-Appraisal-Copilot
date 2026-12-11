"""
Exception endpoints: list grouped by type/severity, resolve, accept as risk.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    blocking exception cannot be cleared without reason
Design:   docs/design.md §9.2
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
