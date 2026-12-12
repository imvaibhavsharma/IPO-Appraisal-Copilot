"""Storage contract (design §4.1, §10.2): the local and S3 backends pass the same tests. S3 runs against a small
in-memory fake of the boto3 client calls it uses, so no network and no extra test dependency."""

import io

import pytest

from app.core.storage import LocalStorage, S3Storage, StorageError, document_key


class FakeS3Client:
    def __init__(self):
        self.objects: dict[tuple[str, str], tuple[bytes, dict]] = {}

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[(Bucket, Key)] = (Body, kw)
        return {}

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise self.exceptions.NoSuchKey({}, "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)][0])}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise _ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"ContentLength": len(self.objects[(Bucket, Key)][0])}

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://s3.example/{Params['Bucket']}/{Params['Key']}?op={op}&expires={ExpiresIn}"

    class exceptions:  # noqa: N801  (mirrors boto3's client.exceptions)
        class NoSuchKey(Exception):
            pass


class _ClientError(Exception):
    def __init__(self, response, op):
        super().__init__(op)
        self.response = response


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path):
    if request.param == "local":
        return LocalStorage(tmp_path / "storage")
    client = FakeS3Client()
    s = S3Storage("bucket", client=client, kms_key_id="alias/test")
    s.fake = client
    return s


def test_put_then_get_round_trips(store):
    path = store.put("documents/ab/abc.pdf", b"%PDF-1.7 data")
    assert path
    assert store.get("documents/ab/abc.pdf") == b"%PDF-1.7 data"
    assert store.exists("documents/ab/abc.pdf")


def test_missing_key(store):
    assert not store.exists("documents/none.pdf")
    with pytest.raises(StorageError):
        store.get("documents/none.pdf")


def test_same_bytes_twice_is_idempotent(store):
    store.put("documents/x.pdf", b"same")
    store.put("documents/x.pdf", b"same")
    assert store.get("documents/x.pdf") == b"same"


def test_different_bytes_under_an_existing_key_is_refused(store):
    store.put("documents/x.pdf", b"original")
    with pytest.raises(StorageError):
        store.put("documents/x.pdf", b"changed")
    assert store.get("documents/x.pdf") == b"original"


@pytest.mark.parametrize("key", ["../escape.pdf", "/abs.pdf", "a/../../b.pdf", "a\\b.pdf", "", "a//b.pdf"])
def test_unsafe_keys_are_refused(store, key):
    with pytest.raises(StorageError):
        store.put(key, b"x")


def test_document_key_is_content_addressed():
    checksum = "a" * 64
    assert document_key(checksum, "application/pdf") == f"documents/aa/{checksum}.pdf"
    assert document_key(checksum, "text/csv") == f"documents/aa/{checksum}.csv"
    with pytest.raises(StorageError):
        document_key("not-a-checksum", "application/pdf")


def test_local_has_no_presigned_urls(tmp_path):
    s = LocalStorage(tmp_path)
    assert s.presigned_upload_url("uploads/x.pdf") is None
    assert s.presigned_download_url("documents/x.pdf") is None


def test_local_never_writes_outside_its_root(tmp_path):
    s = LocalStorage(tmp_path / "root")
    s.put("documents/a.pdf", b"x")
    assert (tmp_path / "root" / "documents" / "a.pdf").read_bytes() == b"x"
    assert not (tmp_path / "a.pdf").exists()


def test_s3_encrypts_with_kms_and_presigns():
    client = FakeS3Client()
    s = S3Storage("bucket", client=client, kms_key_id="alias/copilot")
    s.put("documents/a.pdf", b"x")
    _, kw = client.objects[("bucket", "documents/a.pdf")]
    assert kw["ServerSideEncryption"] == "aws:kms" and kw["SSEKMSKeyId"] == "alias/copilot"
    assert "op=put_object" in s.presigned_upload_url("uploads/a.pdf")
    assert "op=get_object" in s.presigned_download_url("documents/a.pdf", expires=60)
