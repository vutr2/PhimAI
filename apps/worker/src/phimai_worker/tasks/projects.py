"""Upload processing (memory_ingestion queue) and project purge (maintenance queue).

Tasks receive only a ``TaskEnvelope`` (IDs; no file bytes, no URLs). Each run goes through
``OperationRunner`` (P03): the operation is claimed in PostgreSQL first, so duplicate, late or
forged messages do nothing; retries are durable operations, not broker-side retries. The domain
services also re-check state through RLS as the runtime role. Each run gets its own event loop
and an unpooled engine.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task

from phimai.core.config import Settings, get_settings
from phimai.core.errors import ConfigurationError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import OperationContext, OperationRunner, RetryLater, RunOutcome
from phimai.memory.indexer import MemoryPurger
from phimai.orchestration.runs import RunPurger
from phimai.persistence.database import DatabaseEngine, create_task_db_engine
from phimai.projects.service import (
    PROCESS_UPLOAD_TASK,
    PURGE_PROJECT_TASK,
    ProjectPurger,
    ScanRetryNeededError,
    StorageNotConfiguredError,
    UploadProcessor,
)
from phimai.security.clamav import ClamdScanner
from phimai.storage.s3 import S3ObjectStore

logger = logging.getLogger("phimai_worker.projects")

SCAN_RETRY_MAX_COUNTDOWN = 600
# A worker without storage or scanner settings waits for the operator instead of failing jobs.
NOT_CONFIGURED_RETRY_SECONDS = 300


def _envelope(raw: Any, task_type: str) -> TaskEnvelope:
    envelope = TaskEnvelope.model_validate(raw)
    if envelope.task_type != task_type or envelope.project_id is None:
        raise ValueError("envelope does not match task")
    return envelope


def _upload_processor(settings: Settings, engine: DatabaseEngine) -> UploadProcessor:
    if not settings.storage_configured or settings.clamav_host is None:
        raise ConfigurationError("storage and ClamAV must be configured for upload processing")
    scanner = ClamdScanner(
        settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds
    )
    return UploadProcessor(engine, S3ObjectStore.from_settings(settings), scanner)


def _scan_countdown(retries: int) -> int:
    return int(min(30 * 2**retries, SCAN_RETRY_MAX_COUNTDOWN))


async def _process(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)

    async def handle(context: OperationContext) -> None:
        try:
            processor = _upload_processor(settings, engine)
        except ConfigurationError:
            raise RetryLater("worker_not_configured", NOT_CONFIGURED_RETRY_SECONDS) from None
        try:
            outcome = await processor.process(envelope)
        except ScanRetryNeededError:
            # The upload is back in 'uploaded'; the operation retries with a growing delay.
            raise RetryLater("scanner_unavailable", _scan_countdown(context.attempt - 1)) from None
        logger.info(
            "upload processed",
            extra={"fields": {"upload_id": str(context.subject_id), "outcome": outcome.value}},
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


async def _purge(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)
    store = S3ObjectStore.from_settings(settings) if settings.storage_configured else None

    async def handle(context: OperationContext) -> None:
        # Owner and project come from the claimed operation row, not from the message.
        # Graph checkpoints first (keyed by run, not owner: P07), then memory (P04).
        await RunPurger(engine).purge(context.owner_id, context.subject_id)
        await MemoryPurger(engine).purge(context.owner_id, context.subject_id)
        try:
            purged = await ProjectPurger(engine, store).purge_project(
                context.owner_id, context.subject_id
            )
        except StorageNotConfiguredError:
            raise RetryLater("storage_not_configured", NOT_CONFIGURED_RETRY_SECONDS) from None
        logger.info(
            "project purged",
            extra={"fields": {"project_id": str(context.subject_id), "assets": purged}},
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


@shared_task(name=PROCESS_UPLOAD_TASK)
def process_upload(envelope: dict[str, Any]) -> str:
    parsed = _envelope(envelope, PROCESS_UPLOAD_TASK)
    return asyncio.run(_process(get_settings(), parsed)).value


@shared_task(name=PURGE_PROJECT_TASK)
def purge_project(envelope: dict[str, Any]) -> str:
    parsed = _envelope(envelope, PURGE_PROJECT_TASK)
    return asyncio.run(_purge(get_settings(), parsed)).value
