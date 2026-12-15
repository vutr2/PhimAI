"""Publish task envelopes to the broker from non-worker processes (the API).

P02 interim: the publish happens after the database commit, without an outbox. A lost publish
leaves the row in its waiting state; repeating the client call (``complete``) publishes again,
and claims in PostgreSQL make duplicates harmless. P03 replaces this with the durable outbox.
"""

from __future__ import annotations

from typing import Protocol

from celery import Celery

from phimai.core.config import Settings
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.queues import queue_for_task


class TaskPublisher(Protocol):
    def publish(self, envelope: TaskEnvelope) -> None: ...


class CeleryTaskPublisher:
    def __init__(self, settings: Settings) -> None:
        self._app = Celery("phimai-publisher")
        self._app.conf.update(
            broker_url=settings.redis_broker_url.get_secret_value(),
            broker_connection_retry_on_startup=False,
            broker_connection_timeout=3,
            task_serializer="json",
            accept_content=["json"],
            result_backend=None,
            task_ignore_result=True,
        )

    def publish(self, envelope: TaskEnvelope) -> None:
        self._app.send_task(
            envelope.task_type,
            kwargs={"envelope": envelope.model_dump(mode="json")},
            queue=queue_for_task(envelope.task_type).value,
            retry=True,
            retry_policy={"max_retries": 2, "interval_start": 0.2, "interval_step": 0.5},
        )

    def close(self) -> None:
        self._app.close()
