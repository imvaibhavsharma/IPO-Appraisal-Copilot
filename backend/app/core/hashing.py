"""
SHA-256 helpers for document identity and case-version manifest hashes.

Inputs:   bytes or JSON-serialisable manifest
Outputs:  hex digest
Tests:    tests/test_hashing.py (implemented)
Design:   docs/design.md §4.1, §5.6
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import json
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def manifest_hash(manifest: Any) -> str:
    """Stable hash: keys sorted, no whitespace, Decimals/dates as strings."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), default=str)
    return sha256_bytes(canonical.encode("utf-8"))
