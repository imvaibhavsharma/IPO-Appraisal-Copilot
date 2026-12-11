"""
Audit endpoints: event list per record, verify hash chain, export audit log CSV.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    export columns match problem statement; tampering detected
Design:   docs/design.md §5.5
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
