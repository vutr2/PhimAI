"""Typed, validated settings. Fail closed: missing or unsafe configuration stops startup.

Settings are read from process environment variables only (prefix ``PHIMAI_``). Local tooling
exports ``.env`` (see Makefile); containers receive variables from Compose.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from phimai.core.errors import ConfigurationError


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class ProviderMode(StrEnum):
    """``mock``: deterministic local adapters. ``live``: real vendors (needs owner approval)."""

    MOCK = "mock"
    LIVE = "live"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


_DB_SCHEMES = frozenset({"postgresql+psycopg"})
_REDIS_SCHEMES = frozenset({"redis", "rediss"})
_SECURE_DB_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})


def _endpoint(url: str) -> tuple[str, int | None]:
    parts = urlsplit(url)
    return (parts.hostname or "", parts.port)


class Settings(BaseSettings):
    """Process configuration. Secrets are ``SecretStr`` so they never appear in repr/logs."""

    model_config = SettingsConfigDict(
        env_prefix="PHIMAI_",
        env_file=None,
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    env: Environment
    database_url: SecretStr
    redis_cache_url: SecretStr
    redis_broker_url: SecretStr
    provider_mode: ProviderMode = ProviderMode.MOCK
    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = ()
    log_level: LogLevel = LogLevel.INFO
    db_pool_size: int = Field(default=5, ge=1, le=50)
    dependency_check_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: Any) -> Any:
        if isinstance(value, str):
            return tuple(item.strip() for item in value.split(",") if item.strip())
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _validate_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for origin in value:
            if origin == "*" or "*" in origin:
                raise ValueError("wildcard CORS origins are not allowed")
            parts = urlsplit(origin)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.path:
                raise ValueError("CORS origins must be scheme://host[:port] without a path")
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        if urlsplit(value.get_secret_value()).scheme not in _DB_SCHEMES:
            raise ValueError("database URL must use the postgresql+psycopg driver")
        return value

    @field_validator("redis_cache_url", "redis_broker_url")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr) -> SecretStr:
        if urlsplit(value.get_secret_value()).scheme not in _REDIS_SCHEMES:
            raise ValueError("Redis URL must use redis:// or rediss://")
        return value

    @model_validator(mode="after")
    def _validate_environment_policy(self) -> Settings:
        cache = self.redis_cache_url.get_secret_value()
        broker = self.redis_broker_url.get_secret_value()
        if _endpoint(cache) == _endpoint(broker):
            # Eviction policy is per Redis instance: cache uses allkeys-lfu, broker noeviction.
            raise ValueError("Redis cache and broker must be separate instances (host:port)")

        if self.env is Environment.PRODUCTION:
            if self.provider_mode is ProviderMode.MOCK:
                raise ValueError("mock providers are forbidden in production")
            if not self.cors_allowed_origins or any(
                not origin.startswith("https://") for origin in self.cors_allowed_origins
            ):
                raise ValueError("production CORS origins must be explicit https origins")
            if self.log_level is LogLevel.DEBUG:
                raise ValueError("DEBUG logging is forbidden in production")
            for url in (cache, broker):
                if urlsplit(url).scheme != "rediss":
                    raise ValueError("production Redis connections must use TLS (rediss://)")
            query = parse_qs(urlsplit(self.database_url.get_secret_value()).query)
            if not _SECURE_DB_SSLMODES.intersection(query.get("sslmode", [])):
                raise ValueError("production database URL must set sslmode=require or stricter")
        return self

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def api_docs_enabled(self) -> bool:
        return self.env in {Environment.LOCAL, Environment.TEST}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process; raise ``ConfigurationError`` (fail closed) when invalid."""
    try:
        return Settings()  # values come from the environment
    except ValueError as exc:  # pydantic ValidationError subclasses ValueError
        raise ConfigurationError(f"invalid configuration: {_summarise(exc)}") from None


def _summarise(exc: ValueError) -> str:
    """Field locations and messages only. Input values (possibly secrets) are never included."""
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return "settings validation failed"
    items = []
    for err in errors(include_input=False, include_url=False):
        loc = ".".join(str(part) for part in err.get("loc", ())) or "settings"
        items.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "; ".join(sorted(items))
