from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from phimai.core.config import Environment, ProviderMode, Settings, get_settings
from phimai.core.errors import ConfigurationError

LOCAL: dict[str, Any] = {
    "env": "local",
    "database_url": "postgresql+psycopg://u:dbpass-123@127.0.0.1:5432/phimai",
    "redis_cache_url": "redis://:cachepass-123@127.0.0.1:6379/0",
    "redis_broker_url": "redis://:brokerpass-123@127.0.0.1:6380/0",
}

PRODUCTION: dict[str, Any] = {
    "env": "production",
    "database_url": "postgresql+psycopg://u:p@db.internal:5432/phimai?sslmode=verify-full",
    "redis_cache_url": "rediss://:p@cache.internal:6379/0",
    "redis_broker_url": "rediss://:p@broker.internal:6380/0",
    "provider_mode": "live",
    "cors_allowed_origins": "https://studio.example.vn",
    "descope_project_id": "P2ProdProject000000",
    "storage_endpoint_url": "https://acct.r2.cloudflarestorage.com",
    "storage_bucket": "phimai-prod",
    "storage_access_key_id": "key-id",
    "storage_secret_access_key": "key-secret",
    "clamav_host": "clamav.internal",
    "embedding_backend": "local",
    "embedder_url": "http://embedder.internal:8080",
    "embedding_model": "bge-m3@9a0624b8",
    "embedding_dimensions": 1024,
    "rerank_backend": "local",
    "rerank_model": "bge-reranker-v2-m3@953dc6f6",
    "cache_hmac_key": "c" * 64,
    "payment_mode": "disabled",
}


def make(**overrides: Any) -> Settings:
    return Settings(**{**LOCAL, **overrides})


def test_valid_local_settings() -> None:
    settings = make(cors_allowed_origins="http://localhost:3000, http://127.0.0.1:3000")
    assert settings.env is Environment.LOCAL
    assert settings.provider_mode is ProviderMode.MOCK
    assert settings.cors_allowed_origins == ("http://localhost:3000", "http://127.0.0.1:3000")
    assert settings.api_docs_enabled


def test_secrets_never_in_repr() -> None:
    text = repr(make()) + str(make().model_dump())
    for secret in ("dbpass-123", "cachepass-123", "brokerpass-123"):
        assert secret not in text


@pytest.mark.parametrize("missing", ["env", "database_url", "redis_cache_url", "redis_broker_url"])
def test_missing_required_setting_fails_closed(missing: str) -> None:
    values = {k: v for k, v in LOCAL.items() if k != missing}
    with pytest.raises(ValidationError):
        Settings(**values)


def test_get_settings_raises_configuration_error_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("ENV", "DATABASE_URL", "REDIS_CACHE_URL", "REDIS_BROKER_URL"):
        monkeypatch.delenv(f"PHIMAI_{key}", raising=False)
    monkeypatch.setenv("PHIMAI_ENV", "local")
    monkeypatch.setenv("PHIMAI_DATABASE_URL", "mysql://u:leaky-secret@h/db")
    get_settings.cache_clear()
    try:
        with pytest.raises(ConfigurationError) as info:
            get_settings()
    finally:
        get_settings.cache_clear()
    assert "leaky-secret" not in str(info.value)
    assert "database_url" in str(info.value)


def test_cache_and_broker_must_be_separate_instances() -> None:
    with pytest.raises(ValidationError, match="separate instances"):
        make(redis_broker_url="redis://:x@127.0.0.1:6379/1")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "postgresql://u:p@h/db"),
        ("redis_cache_url", "http://cache:6379"),
        ("cors_allowed_origins", "*"),
        ("cors_allowed_origins", "https://a.example/path"),
        ("db_pool_size", 0),
    ],
)
def test_invalid_values_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        make(**{field: value})


def test_valid_production_settings() -> None:
    settings = Settings(**PRODUCTION)
    assert settings.is_production
    assert not settings.api_docs_enabled


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"provider_mode": "mock"}, "mock providers are forbidden"),
        ({"cors_allowed_origins": "http://studio.example.vn"}, "https origins"),
        ({"cors_allowed_origins": ""}, "https origins"),
        ({"log_level": "DEBUG"}, "DEBUG"),
        ({"redis_cache_url": "redis://:p@cache.internal:6379/0"}, "TLS"),
        ({"database_url": "postgresql+psycopg://u:p@db.internal/phimai"}, "sslmode"),
        ({"database_url": "postgresql+psycopg://u:p@db.internal/phimai?sslmode=prefer"}, "sslmode"),
        ({"descope_project_id": None}, "Descope project ID"),
        ({"descope_project_id": ""}, "Descope project ID"),
        ({"auth_mode": "test"}, "test identity"),
        ({"storage_bucket": None}, "storage needs"),
        ({"storage_endpoint_url": "http://acct.r2.cloudflarestorage.com"}, "https"),
        ({"clamav_host": None}, "ClamAV"),
    ],
)
def test_production_fails_closed(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(**{**PRODUCTION, **overrides})


def test_staging_may_use_mock_providers() -> None:
    assert make(env="staging").provider_mode is ProviderMode.MOCK


def test_auth_defaults_fail_closed() -> None:
    settings = make()
    assert settings.auth_mode.value == "descope"
    assert settings.descope_project_id is None  # protected routes answer 503 until configured


@pytest.mark.parametrize("value", ["short", "has-dash-0000000", "P" * 65, "P2 space 000000"])
def test_invalid_descope_project_id_rejected(value: str) -> None:
    with pytest.raises(ValidationError, match="project ID"):
        make(descope_project_id=value)


def test_runtime_and_migration_roles_must_differ() -> None:
    with pytest.raises(ValidationError, match="must differ"):
        make(migration_database_url="postgresql+psycopg://u:other@127.0.0.1:5432/phimai")
    settings = make(migration_database_url="postgresql+psycopg://owner:o@127.0.0.1:5432/phimai")
    assert "owner:o" not in repr(settings)


STORAGE = {
    "storage_endpoint_url": "http://127.0.0.1:9000/",
    "storage_bucket": "phimai-dev",
    "storage_access_key_id": "id",
    "storage_secret_access_key": "secret",
}


def test_storage_all_or_nothing() -> None:
    assert not make().storage_configured
    assert not make(**{k: "" for k in STORAGE}).storage_configured
    configured = make(**STORAGE)
    assert configured.storage_configured
    assert configured.storage_endpoint_url == "http://127.0.0.1:9000"
    with pytest.raises(ValidationError, match="storage needs"):
        make(**{**STORAGE, "storage_secret_access_key": ""})


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://host",
        "https://host/bucket",
        "https://user:pw@host",
        "https://host?x=1",
        "host-only",
    ],
)
def test_storage_endpoint_shape(endpoint: str) -> None:
    with pytest.raises(ValidationError, match="storage endpoint"):
        make(**{**STORAGE, "storage_endpoint_url": endpoint})


@pytest.mark.parametrize("bucket", ["A", "Bad_Name", "-lead", "x" * 64])
def test_storage_bucket_name(bucket: str) -> None:
    with pytest.raises(ValidationError):
        make(**{**STORAGE, "storage_bucket": bucket})


def test_storage_secret_not_in_repr() -> None:
    settings = make(**{**STORAGE, "storage_secret_access_key": "r2-secret-xyz"})
    assert "r2-secret-xyz" not in repr(settings) + str(settings.model_dump())


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"embedding_backend": "mock", "rerank_backend": "mock"}, "mock embeddings"),
        ({"rerank_backend": "mock"}, "embedder's backend"),
        ({"cache_hmac_key": None}, "cache HMAC key"),
    ],
)
def test_production_requires_real_embeddings_and_cache_key(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(**{**PRODUCTION, **overrides})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"embedding_backend": "local"}, "embedder_url"),
        ({"embedding_backend": "local", "embedder_url": "ftp://embedder"}, "embedder_url"),
        ({"embedding_backend": "local", "embedder_url": "http://embedder/path"}, "embedder_url"),
        ({"cache_hmac_key": "short"}, "at least 32"),
    ],
)
def test_embedder_and_cache_settings_fail_closed(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make(**overrides)


REAL_MODELS: dict[str, Any] = {
    "embedding_backend": "local",
    "embedder_url": "http://embedder:8080",
    "embedding_model": "bge-m3@9a0624b8",
    "embedding_dimensions": 1024,
    "rerank_backend": "local",
    "rerank_model": "bge-reranker-v2-m3@953dc6f6",
}


def test_rerank_is_always_on_and_matches_the_embedder() -> None:
    default = make()
    assert (default.embedding_backend, default.rerank_backend) == ("mock", "mock")
    assert default.rerank_model == "mock-rerank-v1"
    real = make(**REAL_MODELS)
    assert (real.embedding_backend, real.rerank_backend) == ("local", "local")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"rerank_backend": "none"}, "rerank_backend"),  # there is no way to turn rerank off
        ({"rerank_backend": "mock"}, "embedder's backend"),  # real vectors, scrambled ranking
        ({"embedding_backend": "mock"}, "embedder's backend"),
        ({"rerank_model": "mock-rerank-v1"}, "real rerank_model"),
        ({"embedding_model": "mock-embed-v1"}, "real embedding_model"),
    ],
)
def test_rerank_misconfiguration_fails_closed(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make(**{**REAL_MODELS, **overrides})


HOSTED = "postgresql+psycopg://{user}.abcdefghijklmnopqrst:pw@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"


@pytest.mark.parametrize("field", ["database_url", "migration_database_url", "relay_database_url"])
def test_a_hosted_database_needs_tls_even_in_development(field: str) -> None:
    user = {"database_url": "phimai_runtime", "migration_database_url": "postgres"}.get(
        field, "phimai_relay"
    )
    with pytest.raises(ValidationError, match="non-local database URL must set sslmode"):
        make(**{field: HOSTED.format(user=user)})
    ok = make(**{field: HOSTED.format(user=user) + "?sslmode=verify-full"})
    assert ok.env == "local"
