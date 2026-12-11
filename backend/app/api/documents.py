"""
Document endpoints: presigned upload URL, register upload, list documents, page image.

Inputs:   HTTP requests, DB session
Outputs:  JSON responses
Tests:    same checksum is linked, not reprocessed; replaces-link creates version diff
Design:   docs/design.md §4.1
Status:   stub (see docs/file-ownership.md)
"""

from fastapi import APIRouter

router = APIRouter()
