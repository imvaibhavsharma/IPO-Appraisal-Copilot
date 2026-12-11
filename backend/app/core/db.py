"""
SQLAlchemy engine and session factory.

Inputs:   settings.database_url
Outputs:  `engine`, `SessionLocal`, `get_session()`
Tests:    session opens and closes cleanly
Design:   docs/design.md §5
Status:   stub (see docs/file-ownership.md)
"""

def get_session() -> object:
    """Yield a SQLAlchemy session."""
    raise NotImplementedError
