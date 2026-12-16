"""Scoped, typed, fail-safe cache over the cache Redis (handouts §11, skills S07).

- Keys are an HMAC-SHA256 of a canonical JSON of (namespace, scope, payload) under a server
  secret, with a key version for rotation. They cannot be guessed or forged from user input,
  and identical inputs from different scopes (users, projects, index versions) never collide.
- Values are typed Pydantic models stored as JSON; no pickle. Oversized or undecodable entries
  are deleted and treated as misses (cache poisoning is a miss, never a result).
- The cache never decides authority: callers authorize first, and re-check what they read.
- Redis errors make the cache a no-op (counted, logged): requests still succeed, uncached.
- ``lock``/``unlock`` give single-flight: a random token, an expiry, and compare-and-delete
  release, so a holder whose lock expired cannot release someone else's.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger("phimai.caching")

T = TypeVar("T", bound=BaseModel)
_NAMESPACE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_UNLOCK = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) "
    "else return 0 end"
)


class CacheKeyFactory:
    def __init__(self, secret: str, key_version: str = "k1") -> None:
        if len(secret) < 32:
            raise ValueError("cache HMAC secret must be at least 32 characters")
        self._secret = secret.encode("utf-8")
        self._version = key_version

    def key(self, namespace: str, scope: Mapping[str, str], payload: Mapping[str, Any]) -> str:
        if not _NAMESPACE.fullmatch(namespace):
            raise ValueError("invalid cache namespace")
        if not scope or any(not str(v) for v in scope.values()):
            raise ValueError("cache keys need a non-empty scope")
        canonical = json.dumps(
            {"ns": namespace, "scope": dict(scope), "payload": dict(payload)},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )
        digest = hmac.new(self._secret, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"phimai:{namespace}:{self._version}:{digest}"


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    rejected: int = 0  # oversized or undecodable entries, deleted
    errors: int = 0  # Redis unavailable or failing


@dataclass
class SecureCache:
    client: Redis | None
    keys: CacheKeyFactory
    max_value_bytes: int = 256_000
    stats: CacheStats = field(default_factory=CacheStats)

    async def get(self, key: str, model: type[T]) -> T | None:
        if self.client is None:
            self.stats.misses += 1
            return None
        try:
            raw = await self.client.get(key)
        except (RedisError, OSError, TimeoutError) as exc:
            self._error("get", exc)
            return None
        if raw is None:
            self.stats.misses += 1
            return None
        if len(raw) > self.max_value_bytes:
            await self.reject(key)
            return None
        try:
            value = model.model_validate_json(raw)
        except ValidationError:
            await self.reject(key)
            return None
        self.stats.hits += 1
        return value

    async def set(self, key: str, value: BaseModel, ttl_seconds: int) -> None:
        if self.client is None:
            return
        data = value.model_dump_json().encode("utf-8")
        if len(data) > self.max_value_bytes:
            logger.warning(
                "cache value too large, not stored", extra={"fields": {"bytes": len(data)}}
            )
            return
        try:
            await self.client.set(key, data, ex=ttl_seconds)
        except (RedisError, OSError, TimeoutError) as exc:
            self._error("set", exc)

    async def lock(self, key: str, ttl_ms: int) -> str | None:
        """Single-flight lease. Returns a token when acquired, None when held elsewhere or down."""
        if self.client is None:
            return None
        token = secrets.token_hex(16)
        try:
            acquired = await self.client.set(f"{key}:lock", token, nx=True, px=ttl_ms)
        except (RedisError, OSError, TimeoutError) as exc:
            self._error("lock", exc)
            return None
        return token if acquired else None

    async def unlock(self, key: str, token: str) -> None:
        if self.client is None:
            return
        try:
            await self.client.eval(_UNLOCK, 1, f"{key}:lock", token)
        except (RedisError, OSError, TimeoutError) as exc:
            self._error("unlock", exc)

    async def reject(self, key: str) -> None:
        """Count and delete an entry that failed validation: a rejected entry is never kept."""
        self.stats.rejected += 1
        if self.client is not None:
            try:
                await self.client.delete(key)
            except (RedisError, OSError, TimeoutError) as exc:
                self._error("delete", exc)

    def _error(self, action: str, exc: BaseException) -> None:
        self.stats.errors += 1
        logger.warning(
            "cache unavailable, continuing uncached",
            extra={"fields": {"action": action, "error": type(exc).__name__}},
        )
