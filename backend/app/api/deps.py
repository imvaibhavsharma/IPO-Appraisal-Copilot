"""
Request dependencies: DB session, current user, role checks enforced on every request.

Inputs:   request headers (JWT), DB session
Outputs:  `get_db`, `current_user`, `require_role(...)`
Tests:    maker cannot approve own case; Confidential access is logged
Design:   docs/design.md §10.1
Status:   stub (see docs/file-ownership.md)
"""

def require_role(*roles: str) -> object:
    """Return a FastAPI dependency that rejects users without one of `roles`."""
    raise NotImplementedError
