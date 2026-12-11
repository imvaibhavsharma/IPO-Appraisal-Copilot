"""
Field endpoints: list resolved fields with candidates, switch reporting basis, correct a value.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    correction needs reason, creates new version, keeps candidates
Design:   docs/design.md §4.6, §4.10
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
