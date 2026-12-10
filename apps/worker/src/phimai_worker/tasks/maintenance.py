"""Maintenance pool tasks. P00 ships only a heartbeat used to prove routing end to end."""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger("phimai_worker.maintenance")

HEARTBEAT_TASK = "phimai.maintenance.heartbeat"


@shared_task(name=HEARTBEAT_TASK)
def heartbeat(nonce: str) -> dict[str, str]:
    """Log receipt of a heartbeat; ``nonce`` lets e2e tests find their own message in logs."""
    if not nonce.isalnum() or len(nonce) > 64:
        raise ValueError("nonce must be alphanumeric and at most 64 characters")
    logger.info("heartbeat received", extra={"fields": {"nonce": nonce}})
    return {"status": "ok", "nonce": nonce}
