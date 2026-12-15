"""Outbox relay process (P03): ``python -m phimai_worker.relay``.

Publishes committed outbox rows to the broker and reconciles stuck operations. Logs in with
``PHIMAI_RELAY_DATABASE_URL`` (a ``phimai_system`` member that can only call the relay functions),
never with the application role. Stops cleanly on SIGTERM/SIGINT after the current batch. Writes a
heartbeat file each loop; the container health check reads its age.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import tempfile
from pathlib import Path

from phimai.core.config import Settings, get_settings
from phimai.core.errors import ConfigurationError
from phimai.core.logging import configure_logging
from phimai.execution.publisher import CeleryTaskPublisher
from phimai.execution.relay import OutboxRelay, RelayConfig
from phimai.observability.redaction import redact
from phimai.persistence.database import create_system_db_engine

logger = logging.getLogger("phimai_worker.relay")

HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "phimai-relay.heartbeat"


def relay_config(settings: Settings) -> RelayConfig:
    return RelayConfig(
        batch_size=settings.relay_batch_size,
        poll_interval_seconds=settings.relay_poll_interval_seconds,
        reconcile_interval_seconds=settings.relay_reconcile_interval_seconds,
        stale_dispatch_seconds=settings.relay_stale_dispatch_seconds,
    )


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
    try:
        await relay.run(stop, on_tick=_heartbeat)
    finally:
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
