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
    ],
)
def test_production_fails_closed(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(**{**PRODUCTION, **overrides})


def test_staging_may_use_mock_providers() -> None:
    assert make(env="staging").provider_mode is ProviderMode.MOCK
