"""Durable background work: enqueue (API/domain side) and run (worker side).

Enqueue writes an operation, its outbox row and a job event in the caller's transaction, so the
work exists if and only if the domain change commits (transactional outbox). Nothing talks to the
broker here: the relay publishes committed outbox rows.

Running is at-least-once. A message may arrive twice, late, or after the operation finished;
``claim_operation`` lets exactly one worker in per attempt, and every later write is fenced on the
claim's ``fence``. Handlers must therefore be idempotent: a crash after the handler commits but
before the operation is finished re-runs it once the lease expires.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from random import Random, SystemRandom
from uuid import UUID

from phimai.core.errors import ConflictError, OverloadedError, RateLimitedError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.queues import lease_seconds_for, queue_for_task
from phimai.execution.states import OperationStatus
from phimai.persistence import operations as repo
from phimai.persistence.database import DatabaseEngine, DbConnection
from phimai.persistence.operations import OperationRow
from phimai.persistence.rls import user_scope

logger = logging.getLogger("phimai.execution.jobs")

DEFAULT_MAX_ATTEMPTS = 3


# ---- enqueue ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AdmissionLimits:
    """Proposed defaults (not measured): per-user active work and global queue depth."""

    max_active_per_user: int = 20
    max_queue_depth: int = 2000
    retry_after_seconds: int = 30


@dataclass(frozen=True, slots=True)
class Enqueued:
    operation_id: UUID
    created: bool


class JobQueue:
    def __init__(self, limits: AdmissionLimits | None = None) -> None:
        self._limits = limits or AdmissionLimits()

    async def enqueue(
        self,
        conn: DbConnection,
        *,
        owner_id: UUID,
        task_type: str,
        subject_id: UUID,
        project_id: UUID | None = None,
        expected_version: int | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        admission: bool = True,
    ) -> Enqueued:
        """Queue work in the caller's ``user_scope`` transaction; reuse an active duplicate.

        ``admission=False`` is for cleanup that must never be refused (project deletion).
        """
        queue_for_task(task_type)  # unroutable task types fail closed before anything is written
        existing = await repo.get_active_operation(conn, task_type, subject_id)
        if existing is not None:
            return Enqueued(existing.id, created=False)
        if admission:
            await self._admit(conn)
        operation_id = await repo.insert_operation(
            conn,
            owner_id=owner_id,
            project_id=project_id,
            task_type=task_type,
            subject_id=subject_id,
            expected_version=expected_version,
            max_attempts=max_attempts,
        )
        if operation_id is None:  # a concurrent request inserted it first
            existing = await repo.get_active_operation(conn, task_type, subject_id)
            if existing is None:
                raise ConflictError("operation changed concurrently")
            return Enqueued(existing.id, created=False)
        await repo.insert_outbox(conn, owner_id, operation_id)
        await repo.insert_job_event(
            conn, owner_id, operation_id, "queued", OperationStatus.QUEUED, {"task": task_type}
        )
        return Enqueued(operation_id, created=True)

    async def _admit(self, conn: DbConnection) -> None:
        limits = self._limits
        if await repo.count_active(conn) >= limits.max_active_per_user:
            raise RateLimitedError(
                "per-user active job limit reached",
                retry_after_seconds=limits.retry_after_seconds,
            )
        if await repo.queue_depth(conn) >= limits.max_queue_depth:
            raise OverloadedError(
                "global queue depth limit reached",
                retry_after_seconds=limits.retry_after_seconds,
            )


async def cancel_operation(conn: DbConnection, operation_id: UUID) -> OperationRow | None:
    """Request cancellation in the caller's ``user_scope``. Queued work is cancelled at once."""
    row = await repo.request_cancel(conn, operation_id)
    if row is not None:
        await repo.insert_job_event(conn, row.owner_id, row.id, "cancel_requested", row.status)
    return row


# ---- run --------------------------------------------------------------------------------------


class RetryLater(Exception):  # noqa: N818 - a control-flow signal, not an error condition
    """The attempt did not finish but may succeed later (for example a scanner is down)."""

    def __init__(self, code: str, delay_seconds: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.delay_seconds = delay_seconds


class PermanentFailure(Exception):  # noqa: N818
    """Retrying cannot help; the operation fails (dead-letter set)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NeedsReview(Exception):  # noqa: N818
    """The outcome is unknown or unsafe to retry automatically (handouts §13)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    RETRY_SCHEDULED = "retry_scheduled"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"
    SKIPPED = "skipped"  # duplicate, finished, cancelled, not yet due, or not this user's
    LEASE_LOST = "lease_lost"  # another worker took over; this attempt's result is discarded


@dataclass(frozen=True, slots=True)
class OperationContext:
    operation_id: UUID
    owner_id: UUID
    project_id: UUID | None
    subject_id: UUID
    task_type: str
    attempt: int
    max_attempts: int
    fence: int
    expected_version: int | None


Handler = Callable[[OperationContext], Awaitable[None]]


@dataclass(frozen=True)
class Backoff:
    """Exponential backoff with jitter, between half and all of the exponential ceiling."""

    base_seconds: float = 5.0
    cap_seconds: float = 600.0
    rng: Random = field(default_factory=SystemRandom)

    def delay(self, attempt: int) -> float:
        ceiling = min(self.cap_seconds, self.base_seconds * 2 ** max(attempt - 1, 0))
        return self.rng.uniform(ceiling / 2, ceiling)


class OperationRunner:
    def __init__(
        self,
        engine: DatabaseEngine,
        *,
        backoff: Backoff | None = None,
        lease_seconds: int | None = None,
    ) -> None:
        self._engine = engine
        self._backoff = backoff or Backoff()
        self._lease_override = lease_seconds

    async def run(self, envelope: TaskEnvelope, handler: Handler) -> RunOutcome:
        lease = self._lease_override or lease_seconds_for(envelope.task_type)
        async with user_scope(self._engine, envelope.tenant_id) as conn:
            op = await repo.claim_operation(conn, envelope.operation_id, lease)
            if op is not None:
                await repo.insert_job_event(
                    conn,
                    op.owner_id,
                    op.id,
                    "started",
                    OperationStatus.RUNNING,
                    {"attempt": op.attempts},
                )
        if op is None:
            return RunOutcome.SKIPPED
        if (op.task_type, op.subject_id, op.project_id) != (
            envelope.task_type,
            envelope.job_id,
            envelope.project_id,
        ):
            # The relay builds messages from the row, so a mismatch means a forged message.
            return await self._finish(op, OperationStatus.NEEDS_REVIEW, "envelope_mismatch")
        context = OperationContext(
            operation_id=op.id,
            owner_id=op.owner_id,
            project_id=op.project_id,
            subject_id=op.subject_id,
            task_type=op.task_type,
            attempt=op.attempts,
            max_attempts=op.max_attempts,
            fence=op.fence,
            expected_version=op.expected_version,
        )
        try:
            await handler(context)
        except RetryLater as exc:
            return await self._retry(op, exc.code, exc.delay_seconds)
        except PermanentFailure as exc:
            return await self._finish(op, OperationStatus.FAILED, exc.code)
        except NeedsReview as exc:
            return await self._finish(op, OperationStatus.NEEDS_REVIEW, exc.code)
        except Exception:  # recorded durably as a bounded retry, then dead-lettered
            logger.exception(
                "operation handler raised",
                extra={"fields": {"operation_id": str(op.id), "task": op.task_type}},
            )
            return await self._retry(op, "unexpected_error", None)
        return await self._finish(op, OperationStatus.SUCCEEDED, None)

    async def _retry(self, op: OperationRow, code: str, delay: float | None) -> RunOutcome:
        if op.attempts >= op.max_attempts:
            return await self._finish(op, OperationStatus.FAILED, code)
        wait = self._backoff.delay(op.attempts) if delay is None else max(delay, 0.0)
        async with user_scope(self._engine, op.owner_id) as conn:
            if not await repo.requeue_operation(conn, op.id, op.fence, wait, code):
                return RunOutcome.LEASE_LOST
            await repo.insert_outbox(conn, op.owner_id, op.id, wait)
            await repo.insert_job_event(
                conn,
                op.owner_id,
                op.id,
                "retry_scheduled",
                OperationStatus.QUEUED,
                {"attempt": op.attempts, "code": code, "delay_seconds": round(wait, 1)},
            )
        return RunOutcome.RETRY_SCHEDULED

    async def _finish(
        self, op: OperationRow, status: OperationStatus, code: str | None
    ) -> RunOutcome:
        async with user_scope(self._engine, op.owner_id) as conn:
            if not await repo.finish_operation(conn, op.id, op.fence, status, code):
                return RunOutcome.LEASE_LOST
            detail = {"attempt": op.attempts} | ({"code": code} if code else {})
            await repo.insert_job_event(conn, op.owner_id, op.id, "finished", status, detail)
        if status in (OperationStatus.FAILED, OperationStatus.NEEDS_REVIEW):
            logger.warning(
                "operation dead-lettered",
                extra={"fields": {"operation_id": str(op.id), "status": status, "code": code}},
            )
        return RunOutcome(status.value)
