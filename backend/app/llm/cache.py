"""
Result cache keyed by checksum, page range, model ID, prompt version and code version.

The adapter builds the key from the request (prompt and its text, task, data blocks, which carry the document
text and pages, images, schema), the provider, the model and the code version, so any change is a miss. Entries
are stored write-once under llm-cache/<key>.json in the case storage; nothing is ever overwritten.

Inputs:   cache key parts
Outputs:  cached result or miss
Tests:    tests/test_llm.py: same key → identical result; any part changes → miss
Design:   docs/design.md §10.4
Status:   done (see docs/file-ownership.md)
"""

import json
from typing import Any

from app.core.storage import Storage


class StorageCache:
    def __init__(self, storage: Storage, prefix: str = "llm-cache"):
        self.storage, self.prefix = storage, prefix

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        k = self._key(key)
        return json.loads(self.storage.get(k)) if self.storage.exists(k) else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        k = self._key(key)
        if not self.storage.exists(k):
            self.storage.put(k, json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8"))
