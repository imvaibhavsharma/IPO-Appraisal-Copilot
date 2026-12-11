from decimal import Decimal

from app.core.hashing import manifest_hash, sha256_bytes


def test_sha256_known_value():
    assert sha256_bytes(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_manifest_hash_is_key_order_independent():
    a = {"x": Decimal("1.50"), "y": [1, 2]}
    b = {"y": [1, 2], "x": Decimal("1.50")}
    assert manifest_hash(a) == manifest_hash(b)
