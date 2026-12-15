"""Typed, validated settings. Fail closed: missing or unsafe configuration stops startup.

Settings are read from process environment variables only (prefix ``PHIMAI_``). Local tooling
exports ``.env`` (see Makefile); containers receive variables from Compose.
"""

from __future__ import annotations

import re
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


class AuthMode(StrEnum):
    """``descope``: verify Descope session JWTs. ``test``: deterministic test identity (local/test
    environments only; refused anywhere else)."""

    DESCOPE = "descope"
    TEST = "test"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


_DB_SCHEMES = frozenset({"postgresql+psycopg"})
_REDIS_SCHEMES = frozenset({"redis", "rediss"})
_SECURE_DB_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})
_DESCOPE_PROJECT_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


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
    # Runtime role: non-owner, NOBYPASSRLS (P01). The app never connects as the schema owner.
    database_url: SecretStr
    # Schema owner, used only by Alembic and local role provisioning. Optional for app processes.
    migration_database_url: SecretStr | None = None
    # Outbox relay login (member of phimai_system only; migration 0004). Relay process only.
    relay_database_url: SecretStr | None = None
    redis_cache_url: SecretStr
    redis_broker_url: SecretStr
    provider_mode: ProviderMode = ProviderMode.MOCK
    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = ()
    log_level: LogLevel = LogLevel.INFO
    db_pool_size: int = Field(default=5, ge=1, le=50)
    dependency_check_timeout_seconds: float = Field(default=2.0, gt=0, le=10)
    # Private S3-compatible object storage (Cloudflare R2; ADR 0009). All four unset = not
    # configured: upload and download endpoints then fail closed (503).
    storage_endpoint_url: str | None = None
    storage_bucket: str | None = None
    storage_access_key_id: SecretStr | None = None
    storage_secret_access_key: SecretStr | None = None
    storage_region: str = "auto"
    # ClamAV daemon (clamd). Unset = uploads are never promoted (fail closed).
    clamav_host: str | None = None
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    auth_mode: AuthMode = AuthMode.DESCOPE
    # Not a secret. Empty means "not configured": protected routes then fail closed (503).
    descope_project_id: str | None = None
    # Admission control and relay tuning (P03). Proposed defaults, not measured values.
    queue_max_active_per_user: int = Field(default=20, ge=1, le=1000)
    queue_max_depth: int = Field(default=2000, ge=1, le=1_000_000)
    queue_retry_after_seconds: int = Field(default=30, ge=1, le=3600)
    relay_batch_size: int = Field(default=50, ge=1, le=500)
    relay_poll_interval_seconds: float = Field(default=0.5, gt=0, le=10)
    relay_reconcile_interval_seconds: float = Field(default=15.0, gt=0, le=600)
    relay_stale_dispatch_seconds: int = Field(default=600, ge=30, le=86_400)

    @field_validator(
        "descope_project_id",
        "storage_endpoint_url",
        "storage_bucket",
        "storage_access_key_id",
        "storage_secret_access_key",
        "clamav_host",
        mode="before",
    )
    @classmethod
    def _empty_string_is_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("descope_project_id")
    @classmethod
    def _validate_project_id(cls, value: str | None) -> str | None:
        if value is not None and not _DESCOPE_PROJECT_ID.fullmatch(value):
            raise ValueError("Descope project ID must be 8-64 letters or digits")
        return value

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

    @field_validator("storage_endpoint_url")
    @classmethod
    def _validate_storage_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        has_path = parts.path not in {"", "/"}
        if parts.scheme not in {"http", "https"} or not parts.hostname or has_path:
            raise ValueError("storage endpoint must be scheme://host[:port] without a path")
        if parts.username or parts.password or parts.query:
            raise ValueError("storage endpoint must not embed credentials or a query")
        return value.rstrip("/")

    @field_validator("storage_bucket")
    @classmethod
    def _validate_bucket(cls, value: str | None) -> str | None:
        if value is not None and not _BUCKET.fullmatch(value):
            raise ValueError("storage bucket must be 3-63 lowercase letters, digits or hyphens")
        return value

    @field_validator("database_url", "migration_database_url", "relay_database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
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

        if self.auth_mode is AuthMode.TEST and self.env not in {
            Environment.LOCAL,
            Environment.TEST,
        }:
            raise ValueError("test identity is only allowed in local/test environments")
        storage = (
            self.storage_endpoint_url,
            self.storage_bucket,
            self.storage_access_key_id,
            self.storage_secret_access_key,
        )
        if any(v is not None for v in storage) and not all(v is not None for v in storage):
            raise ValueError("storage needs endpoint, bucket, access key ID and secret together")
        if self.migration_database_url is not None:
            runtime_user = urlsplit(self.database_url.get_secret_value()).username
            owner_user = urlsplit(self.migration_database_url.get_secret_value()).username
            if runtime_user == owner_user:
                raise ValueError("runtime and migration database roles must differ")
        if self.relay_database_url is not None:
            relay_user = urlsplit(self.relay_database_url.get_secret_value()).username
            others = {urlsplit(self.database_url.get_secret_value()).username}
            if self.migration_database_url is not None:
                others.add(urlsplit(self.migration_database_url.get_secret_value()).username)
            if relay_user in others:
                raise ValueError("the relay database role must differ from runtime and migration")

        if self.env is Environment.PRODUCTION:
            if self.provider_mode is ProviderMode.MOCK:
                raise ValueError("mock providers are forbidden in production")
            if not self.cors_allowed_origins or any(
                not origin.startswith("https://") for origin in self.cors_allowed_origins
            ):
                raise ValueError("production CORS origins must be explicit https origins")
            if self.descope_project_id is None:
                raise ValueError("production requires a Descope project ID")
            if not self.storage_configured:
                raise ValueError("production requires private object storage")
            if not (self.storage_endpoint_url or "").startswith("https://"):
                raise ValueError("production storage endpoint must use https")
            if self.clamav_host is None:
                raise ValueError("production requires a ClamAV scanner")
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
    def storage_configured(self) -> bool:
        return self.storage_endpoint_url is not None and self.storage_bucket is not None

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
