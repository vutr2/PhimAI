"""Outbox relay: publishes committed outbox rows to the broker and reconciles stuck work.

Runs as a separate process logged in as a ``phimai_system`` member (no table privileges, only
the SECURITY DEFINER relay functions). At-least-once: a crash between publishing and marking the
row published republishes it after the claim lease; consumers deduplicate by operation claim.

Reconciliation (handouts §13):
- running operations whose lease expired (dead or stuck worker) are re-queued or dead-lettered;
- queued operations whose dispatch was published long ago but never claimed (message lost,
  broker rebuilt) are dispatched again;
- dead-letter counts are logged for monitoring.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from phimai.core.errors import ConfigurationError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import Backoff
from phimai.execution.publisher import TaskPublisher
from phimai.persistence import operations as repo
from phimai.persistence.database import DatabaseEngine

logger = logging.getLogger("phimai.execution.relay")


@dataclass(frozen=True, slots=True)
class RelayConfig:
    batch_size: int = 50
    claim_lease_seconds: int = 30
    max_dispatch_attempts: int = 8
    reap_batch_size: int = 200
    stale_dispatch_seconds: int = 600
    poll_interval_seconds: float = 0.5
    reconcile_interval_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    reaped: int
    redispatched: int
    failed_operations: int
    dead_events: int


class OutboxRelay:
    def __init__(
        self,
        engine: DatabaseEngine,
        publisher: TaskPublisher,
        config: RelayConfig | None = None,
        backoff: Backoff | None = None,
    ) -> None:
        self._engine = engine
        self._publisher = publisher
        self._config = config or RelayConfig()
        self._backoff = backoff or Backoff(base_seconds=2.0, cap_seconds=300.0)

    async def dispatch_once(self) -> int:
        """Publish one fair batch of due outbox rows; returns how many were published."""
        config = self._config
        async with self._engine.begin() as conn:
            batch = await repo.claim_dispatches(conn, config.batch_size, config.claim_lease_seconds)
        published = 0
        for item in batch:
            try:
                envelope = TaskEnvelope.model_validate(item.envelope)
                await asyncio.to_thread(self._publisher.publish, envelope)
            except (ValidationError, ConfigurationError):
                # Cannot become valid by retrying: dead-letter at once.
                await self._failed(item.event_id, item.attempt, "invalid_dispatch", final=True)
            except Exception as exc:  # noqa: BLE001 - broker errors are retried with backoff
                logger.warning(
                    "publish failed",
                    extra={"fields": {"event_id": item.event_id, "error": type(exc).__name__}},
                )
                await self._failed(item.event_id, item.attempt, "publish_failed", final=False)
            else:
                async with self._engine.begin() as conn:
                    if await repo.mark_dispatched(conn, item.event_id, item.attempt):
                        published += 1
        return published

    async def _failed(self, event_id: int, attempt: int, code: str, *, final: bool) -> None:
        maximum = attempt if final else self._config.max_dispatch_attempts
        async with self._engine.begin() as conn:
            outcome = await repo.mark_dispatch_failed(
                conn, event_id, attempt, code, int(self._backoff.delay(attempt)) + 1, maximum
            )
        if outcome == "dead":
            logger.error("dispatch dead-lettered", extra={"fields": {"event_id": event_id}})

    async def reconcile_once(self) -> ReconcileResult:
        config = self._config
        async with self._engine.begin() as conn:
            reaped = await repo.reap_expired(conn, config.reap_batch_size)
        async with self._engine.begin() as conn:
            redispatched = await repo.redispatch_stale(
                conn, config.stale_dispatch_seconds, config.reap_batch_size
            )
        async with self._engine.connect() as conn:
            failed, dead = await repo.dead_letter_counts(conn)
        result = ReconcileResult(reaped, redispatched, failed, dead)
        if reaped or redispatched:
            logger.warning(
                "reconciled stuck operations",
                extra={"fields": {"reaped": reaped, "redispatched": redispatched}},
            )
        return result

    async def run(
        self,
        stop: asyncio.Event,
        *,
        on_tick: Callable[[], None] | None = None,
    ) -> None:
        """Loop until ``stop`` is set; finishes the current batch before returning."""
        config = self._config
        loop = asyncio.get_running_loop()
        next_reconcile = loop.time()
        while not stop.is_set():
            try:
                published = await self.dispatch_once()
                if loop.time() >= next_reconcile:
                    await self.reconcile_once()
                    next_reconcile = loop.time() + config.reconcile_interval_seconds
            except Exception:  # keep relaying; the database or broker may recover
                logger.exception("relay iteration failed")
                published = 0
            if on_tick is not None:
                on_tick()
            if published < config.batch_size:  # caught up: wait, but wake at once on stop
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=config.poll_interval_seconds)
