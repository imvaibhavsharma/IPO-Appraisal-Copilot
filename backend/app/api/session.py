"""
Session endpoint: GET /me returns the demo user named by X-Demo-User (role and clearance), so the UI can show
what the API will allow.

Inputs:   X-Demo-User header
Outputs:  { "user": { user_id, name, role, clearance } }
Tests:    tests/test_api_read.py
Design:   docs/api-contract.md (Session), docs/design.md §10.1
Status:   done (see docs/file-ownership.md)
"""

from fastapi import APIRouter

from app.api import serializers
from app.api.deps import CurrentUser

router = APIRouter()


@router.get("/me")
def me(user: CurrentUser) -> dict:
    return {"user": serializers.user(user)}
