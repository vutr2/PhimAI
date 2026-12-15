"""Upload processing (memory_ingestion queue) and project purge (maintenance queue).

Tasks receive only a ``TaskEnvelope`` (ids, no file bytes, no URLs). The service re-checks every
state transition in PostgreSQL through RLS as the runtime role, so duplicates and stale messages
are harmless. Each run gets its own event loop and an unpooled engine.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from celery import Task, shared_task

from phimai.core.config import Settings, get_settings
from phimai.core.errors import ConfigurationError
from phimai.execution.contracts import TaskEnvelope
from phimai.persistence.database import create_task_db_engine
from phimai.projects.service import (
    PROCESS_UPLOAD_TASK,
    PURGE_PROJECT_TASK,
    ProcessOutcome,
    ScanRetryNeededError,
    UploadProcessor,
)
from phimai.security.clamav import ClamdScanner
from phimai.storage.s3 import S3ObjectStore

logger = logging.getLogger("phimai_worker.projects")

SCAN_RETRY_LIMIT = 6
SCAN_RETRY_MAX_COUNTDOWN = 600


def _envelope(raw: Any, task_type: str) -> TaskEnvelope:
    envelope = TaskEnvelope.model_validate(raw)
    if envelope.task_type != task_type or envelope.project_id is None:
        raise ValueError("envelope does not match task")
    return envelope


def _processor(settings: Settings) -> tuple[UploadProcessor, Any]:
    if not settings.storage_configured or settings.clamav_host is None:
        raise ConfigurationError("storage and ClamAV must be configured for upload processing")
    engine = create_task_db_engine(settings)
    scanner = ClamdScanner(
        settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds
    )
    return UploadProcessor(engine, S3ObjectStore.from_settings(settings), scanner), engine


async def _process(settings: Settings, envelope: TaskEnvelope) -> ProcessOutcome:
    processor, engine = _processor(settings)
    try:
        return await processor.process(envelope)
    finally:
        await engine.dispose()


async def _purge(settings: Settings, user_id: UUID, project_id: UUID) -> int:
    processor, engine = _processor(settings)
    try:
        return await processor.purge_project(user_id, project_id)
    finally:
        await engine.dispose()


def _scan_countdown(retries: int) -> int:
    return int(min(30 * 2**retries, SCAN_RETRY_MAX_COUNTDOWN))


@shared_task(name=PROCESS_UPLOAD_TASK, bind=True, max_retries=SCAN_RETRY_LIMIT)
def process_upload(self: Task[..., str], envelope: dict[str, Any]) -> str:
    parsed = _envelope(envelope, PROCESS_UPLOAD_TASK)
    try:
        outcome = asyncio.run(_process(get_settings(), parsed))
    except ScanRetryNeededError as exc:
        # The upload is back in 'uploaded'; the client's next "complete" also re-queues it.
        raise self.retry(countdown=_scan_countdown(self.request.retries), exc=exc) from None
    logger.info(
        "upload processed",
        extra={"fields": {"upload_id": str(parsed.job_id), "outcome": outcome.value}},
    )
    return outcome.value


@shared_task(name=PURGE_PROJECT_TASK)
def purge_project(envelope: dict[str, Any]) -> int:
    parsed = _envelope(envelope, PURGE_PROJECT_TASK)
    project_id = parsed.project_id
    if project_id is None:  # _envelope already rejects this; kept for the type checker
        raise ValueError("purge needs a project")
    purged = asyncio.run(_purge(get_settings(), parsed.tenant_id, project_id))
    logger.info(
        "project purged",
        extra={"fields": {"project_id": str(project_id), "assets": purged}},
    )
    return purged
