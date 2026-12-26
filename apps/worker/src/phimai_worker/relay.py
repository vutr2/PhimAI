"""Outbox relay process (P03): ``python -m phimai_worker.relay``.

Publishes committed outbox rows to the broker and reconciles stuck operations. It also queues
payment reconciliation for open orders (P06) and the expiry of gift credits (ADR 0015): SQL
functions that create durable operations,
which the worker runs in each owner's RLS scope. Logs in with
``PHIMAI_RELAY_DATABASE_URL`` (a ``phimai_system`` member that can only call the relay functions),
never with the application role. Stops cleanly on SIGTERM/SIGINT after the current batch. Writes a
heartbeat file each loop; the container health check reads its age.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
import tempfile
from pathlib import Path

from phimai.core.config import PaymentMode, Settings, get_settings
from phimai.core.errors import ConfigurationError
from phimai.core.logging import configure_logging
from phimai.execution.publisher import CeleryTaskPublisher
from phimai.execution.relay import OutboxRelay, RelayConfig
from phimai.observability.redaction import redact
from phimai.persistence import billing as billing_repo
from phimai.persistence.database import DatabaseEngine, create_system_db_engine

logger = logging.getLogger("phimai_worker.relay")

HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "phimai-relay.heartbeat"


def relay_config(settings: Settings) -> RelayConfig:
    return RelayConfig(
        batch_size=settings.relay_batch_size,
        poll_interval_seconds=settings.relay_poll_interval_seconds,
        reconcile_interval_seconds=settings.relay_reconcile_interval_seconds,
        stale_dispatch_seconds=settings.relay_stale_dispatch_seconds,
    )


PAYMENT_CHECK_BATCH = 100


PROMO_EXPIRY_BATCH = 100
PROMO_EXPIRY_RECHECK_SECONDS = 3600  # a held part can expire only after its hold closes


async def schedule_payment_checks(
    engine: DatabaseEngine, settings: Settings, stop: asyncio.Event
) -> None:
    """Until ``stop`` is set, queue a reconcile operation for every due open order (when
    payments are enabled) and an expiry operation for every user with expired gift credits."""
    while not stop.is_set():
        if settings.payment_mode is not PaymentMode.DISABLED:
            try:
                async with engine.begin() as conn:
                    queued = await billing_repo.schedule_payment_reconciliation(
                        conn,
                        after_seconds=settings.payment_reconcile_after_seconds,
                        limit=PAYMENT_CHECK_BATCH,
                    )
                if queued:
                    logger.info("payment checks queued", extra={"fields": {"queued": queued}})
            except Exception:  # keep relaying; the database may recover
                logger.exception("payment check scheduling failed")
        try:
            async with engine.begin() as conn:
                expiring = await billing_repo.schedule_promo_expiry(
                    conn, after_seconds=PROMO_EXPIRY_RECHECK_SECONDS, limit=PROMO_EXPIRY_BATCH
                )
            if expiring:
                logger.info("gift expiry queued", extra={"fields": {"queued": expiring}})
        except Exception:  # keep relaying; the database may recover
            logger.exception("gift expiry scheduling failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), settings.relay_reconcile_interval_seconds)


def _heartbeat() -> None:
    HEARTBEAT_FILE.touch()


async def _run(settings: Settings) -> None:
    if settings.relay_database_url is None:
        raise ConfigurationError("PHIMAI_RELAY_DATABASE_URL is required for the outbox relay")
    engine = create_system_db_engine(settings.relay_database_url)
    publisher = CeleryTaskPublisher(settings)
    relay = OutboxRelay(engine, publisher, relay_config(settings))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    logger.info("outbox relay started")
    payments = asyncio.create_task(schedule_payment_checks(engine, settings, stop))
    try:
        await relay.run(stop, on_tick=_heartbeat)
    finally:
        stop.set()
        await payments
        publisher.close()
        await engine.dispose()
        logger.info("outbox relay stopped")


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level.value, redact)
    asyncio.run(_run(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
