"""Cache Redis client factory and readiness probe."""

from __future__ import annotations

from redis.asyncio import Redis

from phimai.core.config import Settings

_SOCKET_TIMEOUT_SECONDS = 2.0


def create_cache_client(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_cache_url.get_secret_value(),
        socket_timeout=_SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=_SOCKET_TIMEOUT_SECONDS,
        decode_responses=False,
    )


class CacheCheck:
    name = "redis_cache"

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def check(self) -> None:
        await self._client.ping()
