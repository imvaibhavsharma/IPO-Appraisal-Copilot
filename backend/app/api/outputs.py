"""
Output endpoints: generate from frozen case version, download Excel/IC Note/reports.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    output stamped with manifest hash; Draft watermark when critical exceptions open
Design:   docs/design.md §4.9
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
