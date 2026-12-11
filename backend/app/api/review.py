"""
Review endpoints: approve/reject IC Note sections, approve case (maker-checker).

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    approval bound to record versions; changed input withdraws approval
Design:   docs/design.md §4.10, §5.4
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
