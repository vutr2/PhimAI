"""Broker Redis readiness probe (the broker itself is driven by Celery in the worker)."""

from __future__ import annotations

from redis.asyncio import Redis

from phimai.core.config import Settings

_SOCKET_TIMEOUT_SECONDS = 2.0


def create_broker_probe_client(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_broker_url.get_secret_value(),
        socket_timeout=_SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=_SOCKET_TIMEOUT_SECONDS,
    )


class BrokerCheck:
    name = "redis_broker"

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def check(self) -> None:
        await self._client.ping()
