"""S3/R2 adapter signing, checked offline (presigning needs no network)."""

from __future__ import annotations

from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

import pytest
from pydantic import SecretStr

from phimai.core.config import Environment, Settings
from phimai.storage.ports import new_object_key
from phimai.storage.s3 import S3ObjectStore

SETTINGS = Settings(
    env=Environment.TEST,
    database_url=SecretStr("postgresql+psycopg://t:t@127.0.0.1:5432/t"),
    redis_cache_url=SecretStr("redis://127.0.0.1:6379/0"),
    redis_broker_url=SecretStr("redis://127.0.0.1:6380/0"),
    storage_endpoint_url="https://acct.r2.cloudflarestorage.com",
    storage_bucket="phimai-dev",
    storage_access_key_id=SecretStr("AKIDEXAMPLE"),
    storage_secret_access_key=SecretStr("not-a-real-secret"),
)


@pytest.fixture
def store() -> S3ObjectStore:
    return S3ObjectStore.from_settings(SETTINGS)


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_upload_url_signs_size_and_type(store: S3ObjectStore) -> None:
    key = new_object_key("quarantine", uuid4(), uuid4())
    signed = store.presign_upload(key, content_type="text/plain", size_bytes=123, ttl_seconds=600)
    query = _query(signed.url)
    assert signed.method == "PUT"
    assert urlsplit(signed.url).path == f"/phimai-dev/{key}"
    assert query["X-Amz-Expires"] == "600"
    assert set(query["X-Amz-SignedHeaders"].split(";")) >= {"content-length", "content-type"}
    assert signed.headers == {"Content-Type": "text/plain"}
    assert "not-a-real-secret" not in signed.url


def test_download_url_forces_attachment(store: S3ObjectStore) -> None:
    key = new_object_key("assets", uuid4(), uuid4())
    signed = store.presign_download(
        key, filename='Kịch "bản"\r\nX-Evil: 1.txt', content_type="text/plain", ttl_seconds=300
    )
    query = _query(signed.url)
    assert query["X-Amz-Expires"] == "300"
    disposition = query["response-content-disposition"]
    assert disposition.startswith("attachment;")
    assert "\r" not in disposition
    assert "\n" not in disposition
    assert unquote(disposition.split("filename*=UTF-8''")[1]).startswith("Kịch")
    assert query["response-cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        "assets/x/y/z",
        f"public/{uuid4()}/{uuid4()}/{'0' * 32}",
        f"assets/{uuid4()}/{uuid4()}/{'0' * 32}/../../x",
    ],
)
def test_keys_outside_layout_refused(store: S3ObjectStore, key: str) -> None:
    with pytest.raises(ValueError, match="layout"):
        store.presign_upload(key, content_type="text/plain", size_bytes=1, ttl_seconds=60)
    with pytest.raises(ValueError, match="layout"):
        store.delete(key)
