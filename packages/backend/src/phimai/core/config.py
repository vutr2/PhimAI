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
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


class EmbeddingBackend(StrEnum):
    """``mock``: deterministic, meaningless vectors. ``local``: self-hosted BGE-M3 (ADR 0012)."""

    MOCK = "mock"
    LOCAL = "local"


class RerankBackend(StrEnum):
    """Rerank is always on (owner decision 2026-12-16, ADR 0012). ``mock``: deterministic word
    overlap, paired with mock embeddings. ``local``: self-hosted bge-reranker-v2-m3."""

    MOCK = "mock"
    LOCAL = "local"


class PaymentMode(StrEnum):
    """``mock``: local signed mock payments (never in production). ``disabled``: no top-ups
    (orders answer 503); the only production mode until P11. ``sepay``: the SePay gateway, not
    implemented until P11 (merchant approval and verified official documentation)."""

    MOCK = "mock"
    DISABLED = "disabled"
    SEPAY = "sepay"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


_DB_SCHEMES = frozenset({"postgresql+psycopg"})
_REDIS_SCHEMES = frozenset({"redis", "rediss"})
_SECURE_DB_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})
# Hosts that never leave this machine: loopback, and the compose service name of the local DB.
_LOCAL_DB_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "postgres"})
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
    # Memory indexing (P04). Mock by default; self-hosted BGE-M3 when enabled (ADR 0012).
    embedding_model: str = Field(default="mock-embed-v1", min_length=1, max_length=100)
    embedding_dimensions: int = Field(default=256, ge=8, le=4096)
    chunk_target_tokens: int = Field(default=600, ge=50, le=4000)
    chunk_max_tokens: int = Field(default=800, ge=50, le=8000)
    chunk_overlap_tokens: int = Field(default=80, ge=0, le=1000)
    # Self-hosted embedder and reranker (P05, ADR 0012); internal network only.
    embedding_backend: EmbeddingBackend = EmbeddingBackend.MOCK
    rerank_backend: RerankBackend = RerankBackend.MOCK
    embedder_url: str | None = None
    rerank_model: str = Field(default="mock-rerank-v1", min_length=1, max_length=100)
    embedder_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    # Retrieval (P05). Proposed defaults (handouts §7, §11), not measured values.
    cache_hmac_key: SecretStr | None = None
    retrieval_token_budget: int = Field(default=4000, ge=200, le=32_000)
    retrieval_candidates: int = Field(default=30, ge=5, le=100)
    retrieval_cache_ttl_seconds: int = Field(default=900, ge=10, le=86_400)
    # Billing (P06, ADR 0013). Caps and prices are owner decisions (2026-12-20).
    payment_mode: PaymentMode = PaymentMode.MOCK
    payment_mock_secret: SecretStr | None = None  # signs mock IPN callbacks (HMAC-SHA256)
    order_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    quote_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    user_daily_credit_cap: int = Field(default=7000, ge=0, le=10_000_000)
    # Provider cost, in USD micros, all users together. 0 refuses every paid provider call.
    company_daily_cost_cap_micros: int = Field(default=0, ge=0, le=10**13)
    billing_timezone: str = Field(default="Asia/Ho_Chi_Minh", min_length=1, max_length=64)
    payment_reconcile_after_seconds: int = Field(default=120, ge=30, le=86_400)

    @field_validator(
        "descope_project_id",
        "storage_endpoint_url",
        "storage_bucket",
        "storage_access_key_id",
        "storage_secret_access_key",
        "clamav_host",
        "embedder_url",
        "cache_hmac_key",
        "payment_mock_secret",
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
        # A database reached over a network (a hosted Supabase project in development included)
        # always needs TLS, in every environment (ADR 0003).
        for db_url in (self.database_url, self.migration_database_url, self.relay_database_url):
            if db_url is None:
                continue
            parts = urlsplit(db_url.get_secret_value())
            if parts.hostname not in _LOCAL_DB_HOSTS and not _SECURE_DB_SSLMODES.intersection(
                parse_qs(parts.query).get("sslmode", [])
            ):
                raise ValueError("a non-local database URL must set sslmode=require or stricter")
        if not 0 <= self.chunk_overlap_tokens < self.chunk_target_tokens <= self.chunk_max_tokens:
            raise ValueError("chunk tokens need 0 <= overlap < target <= max")
        uses_embedder = (
            self.embedding_backend is EmbeddingBackend.LOCAL
            or self.rerank_backend is RerankBackend.LOCAL
        )
        if uses_embedder:
            parts = urlsplit(self.embedder_url or "")
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.path
                not in {
                    "",
                    "/",
                }
            ):
                raise ValueError("a local embedder needs embedder_url as scheme://host[:port]")
        # Rerank is mandatory and must match the embedder: a mock reranker would scramble real
        # rankings, and a real one over mock candidates measures nothing.
        if (self.embedding_backend is EmbeddingBackend.LOCAL) != (
            self.rerank_backend is RerankBackend.LOCAL
        ):
            raise ValueError("the reranker must use the embedder's backend (mock or local)")
        if self.embedding_backend is EmbeddingBackend.LOCAL and self.embedding_model.startswith(
            "mock-"
        ):
            raise ValueError("local embeddings need a real embedding_model")
        if self.rerank_backend is RerankBackend.LOCAL and self.rerank_model.startswith("mock-"):
            raise ValueError("the local reranker needs a real rerank_model")
        if self.cache_hmac_key is not None and len(self.cache_hmac_key.get_secret_value()) < 32:
            raise ValueError("cache HMAC key must be at least 32 characters")
        if (
            self.payment_mock_secret is not None
            and len(self.payment_mock_secret.get_secret_value()) < 32
        ):
            raise ValueError("payment mock secret must be at least 32 characters")
        try:
            ZoneInfo(self.billing_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("billing_timezone must be an IANA time zone") from None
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
            if self.embedding_backend is EmbeddingBackend.MOCK:
                raise ValueError("mock embeddings are forbidden in production")
            if self.rerank_backend is RerankBackend.MOCK:
                raise ValueError("mock rerank is forbidden in production")
            if self.payment_mode is PaymentMode.MOCK:
                raise ValueError("mock payments are forbidden in production")
            if self.cache_hmac_key is None:
                raise ValueError("production requires a cache HMAC key")
            if self.log_level is LogLevel.DEBUG:
                raise ValueError("DEBUG logging is forbidden in production")
            for url in (cache, broker):
                if urlsplit(url).scheme != "rediss":
                    raise ValueError("production Redis connections must use TLS (rediss://)")
            query = parse_qs(urlsplit(self.database_url.get_secret_value()).query)
            if not _SECURE_DB_SSLMODES.intersection(query.get("sslmode", [])):
                raise ValueError("production database URL must set sslmode=require or stricter")
        if self.payment_mode is PaymentMode.SEPAY:
            raise ValueError("SePay payments are not implemented yet (P11, merchant approval)")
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
