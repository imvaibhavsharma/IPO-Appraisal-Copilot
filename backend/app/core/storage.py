"""
File storage abstraction: local folder in dev, S3 (KMS, versioning) in AWS. Both backends behave the same:
keys are relative paths ("documents/ab/<sha256>.pdf"), writes are write-once (the same bytes again is a no-op,
different bytes under an existing key are refused), and a key can never escape the store.

Documents are stored under their SHA-256 (document_key), so identity is the content, never the file name.
Presigned URLs exist only on S3 (design §4.1: a 30 MB RHP goes straight to S3); the local backend returns None
and the API takes the upload itself.

Inputs:   bytes / keys
Outputs:  put, get, exists, presigned_upload_url, presigned_download_url; get_storage() from settings
Tests:    tests/test_storage.py: local and S3 backends pass the same contract tests
Design:   docs/design.md §4.1, §10.2
Status:   done (see docs/file-ownership.md)
"""

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.config import settings

_SAFE_KEY = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_CHECKSUM = re.compile(r"^[0-9a-f]{64}$")
_EXTENSIONS = {"application/pdf": "pdf", "text/csv": "csv", "text/plain": "txt", "text/markdown": "md",
               "image/png": "png", "image/jpeg": "jpg",
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
               "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx"}


class StorageError(RuntimeError):
    pass


def check_key(key: str) -> str:
    if not key or not _SAFE_KEY.match(key) or any(part in (".", "..") for part in key.split("/")):
        raise StorageError(f"unsafe storage key {key!r}")
    return key


def document_key(checksum: str, mime_type: str) -> str:
    """Content-addressed key for a document: documents/<first two hex>/<sha256>.<ext>."""
    if not _CHECKSUM.match(checksum):
        raise StorageError(f"not a SHA-256 hex checksum: {checksum!r}")
    return f"documents/{checksum[:2]}/{checksum}.{_EXTENSIONS.get(mime_type, 'bin')}"


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def presigned_upload_url(self, key: str, expires: int = 900) -> str | None: ...
    def presigned_download_url(self, key: str, expires: int = 300) -> str | None: ...


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / check_key(key)).resolve()
        if self.root not in path.parents:
            raise StorageError(f"key {key!r} resolves outside the store")
        return path

    def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        if path.exists():
            if path.read_bytes() != data:
                raise StorageError(f"{key} already holds different bytes; storage is write-once")
            return str(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, path)            # atomic: a crash never leaves a half-written document
        return str(path)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"no object at {key}")
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def presigned_upload_url(self, key: str, expires: int = 900) -> str | None:
        check_key(key)
        return None                      # local dev: the API receives the upload

    def presigned_download_url(self, key: str, expires: int = 300) -> str | None:
        check_key(key)
        return None


class S3Storage:
    """S3 with server-side KMS encryption; bucket versioning and object lock are set on the bucket (infra)."""

    def __init__(self, bucket: str, *, client: Any = None, kms_key_id: str = ""):
        if not bucket:
            raise StorageError("S3 storage needs S3_BUCKET")
        if client is None:
            import boto3
            client = boto3.client("s3", region_name=settings.aws_region)
        self.bucket, self.client, self.kms_key_id = bucket, client, kms_key_id

    def _encryption(self) -> dict[str, str]:
        if not self.kms_key_id:
            return {"ServerSideEncryption": "aws:kms"}
        return {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": self.kms_key_id}

    def put(self, key: str, data: bytes) -> str:
        check_key(key)
        if self.exists(key):
            if self.get(key) != data:
                raise StorageError(f"{key} already holds different bytes; storage is write-once")
        else:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, **self._encryption())
        return f"s3://{self.bucket}/{key}"

    def get(self, key: str) -> bytes:
        check_key(key)
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.client.exceptions.NoSuchKey as e:
            raise StorageError(f"no object at {key}") from e

    def exists(self, key: str) -> bool:
        check_key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as e:  # botocore ClientError; 404 means absent, anything else is a real failure
            if str(getattr(e, "response", {}).get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def presigned_upload_url(self, key: str, expires: int = 900) -> str | None:
        params = {"Bucket": self.bucket, "Key": check_key(key), **self._encryption()}
        return self.client.generate_presigned_url("put_object", Params=params, ExpiresIn=expires)

    def presigned_download_url(self, key: str, expires: int = 300) -> str | None:
        params = {"Bucket": self.bucket, "Key": check_key(key)}
        return self.client.generate_presigned_url("get_object", Params=params, ExpiresIn=expires)


@lru_cache
def get_storage() -> Storage:
    if settings.storage_backend == "s3":
        return S3Storage(settings.s3_bucket, kms_key_id=settings.s3_kms_key_id)
    if settings.storage_backend == "local":
        return LocalStorage(settings.storage_root)
    raise StorageError(f"unknown STORAGE_BACKEND {settings.storage_backend!r} (local | s3)")


def put(key: str, data: bytes) -> str:
    """Store bytes under key; return the storage path."""
    return get_storage().put(key, data)


def get(key: str) -> bytes:
    """Return the bytes stored under key."""
    return get_storage().get(key)
