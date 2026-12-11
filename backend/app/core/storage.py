"""
File storage abstraction: local folder in dev, S3 (KMS, versioning) in AWS.

Inputs:   bytes / keys
Outputs:  put, get, presigned_upload_url, presigned_download_url
Tests:    local and S3 backends pass the same contract tests
Design:   docs/design.md §4.1, §10.2
Status:   stub (see docs/file-ownership.md)
"""

def put(key: str, data: bytes) -> str:
    """Store bytes under key; return the storage path."""
    raise NotImplementedError

def get(key: str) -> bytes:
    """Return the bytes stored under key."""
    raise NotImplementedError
