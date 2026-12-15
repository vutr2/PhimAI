"""The S3/R2 adapter against the owner's private dev bucket (ADR 0009).

Skipped, with the reason shown, until PHIMAI_STORAGE_* are set in .env. Writes only under
``quarantine/<random>/<random>/`` and deletes what it wrote. Free-tier operations only.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
import pytest

from phimai.core.config import Settings
from phimai.storage.ports import new_object_key
from phimai.storage.s3 import S3ObjectStore

pytestmark = pytest.mark.integration


@pytest.fixture
def store(settings: Settings) -> S3ObjectStore:
    if not settings.storage_configured:
        pytest.skip("R2 dev bucket not configured (PHIMAI_STORAGE_* empty in .env)")
    return S3ObjectStore.from_settings(settings)


@pytest.fixture
def key(store: S3ObjectStore) -> Iterator[str]:
    object_key = new_object_key("quarantine", uuid4(), uuid4())
    yield object_key
    store.delete(object_key)


def test_presigned_put_head_read_download(store: S3ObjectStore, key: str) -> None:
    data = "Cảnh 1. ".encode() + secrets.token_bytes(64)
    put = store.presign_upload(key, content_type="text/plain", size_bytes=len(data), ttl_seconds=60)
    assert put.method == "PUT"
    response = httpx.put(put.url, content=data, headers=put.headers, timeout=20)
    assert response.status_code == 200, response.text[:200]

    info = store.head(key)
    assert info is not None
    assert info.size_bytes == len(data)
    assert info.content_type == "text/plain"
    assert store.read(key, max_bytes=len(data)) == data

    get = store.presign_download(
        key, filename="Kịch bản.txt", content_type="text/plain", ttl_seconds=60
    )
    downloaded = httpx.get(get.url, timeout=20)
    assert downloaded.status_code == 200
    assert downloaded.content == data
    assert downloaded.headers["content-disposition"].startswith("attachment")


def test_upload_must_match_signed_size_and_type(store: S3ObjectStore, key: str) -> None:
    put = store.presign_upload(key, content_type="text/plain", size_bytes=10, ttl_seconds=60)
    bigger = httpx.put(
        put.url,
        content=b"x" * 11,
        headers={"Content-Type": "text/plain"},
        timeout=20,
    )
    assert bigger.status_code in {400, 403}
    other_type = httpx.put(
        put.url,
        content=b"x" * 10,
        headers={"Content-Type": "text/html", "Content-Length": "10"},
        timeout=20,
    )
    assert other_type.status_code == 403
    assert store.head(key) is None


def test_bucket_is_private(store: S3ObjectStore, key: str) -> None:
    store.write(key, b"private", content_type="text/plain")
    signed = store.presign_download(
        key, filename="a.txt", content_type="text/plain", ttl_seconds=60
    )
    parts = urlsplit(signed.url)
    unsigned = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    assert httpx.get(unsigned, timeout=20).status_code in {400, 401, 403}


def test_read_is_bounded(store: S3ObjectStore, key: str) -> None:
    from phimai.storage.ports import ObjectTooLargeError

    store.write(key, b"x" * 100, content_type="text/plain")
    with pytest.raises(ObjectTooLargeError):
        store.read(key, max_bytes=99)


def test_missing_object(store: S3ObjectStore, key: str) -> None:
    assert store.head(key) is None
    store.delete(key)  # deleting a missing key is not an error
