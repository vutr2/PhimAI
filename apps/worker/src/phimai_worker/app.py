"""Celery application factory.

Invariants (handouts §12, Agent.md #7): JSON-only serialization (no pickle), late acknowledgement,
prefetch 1, routing by task namespace that fails closed, no result backend (durable job state
lives in PostgreSQL from P03), no blocking waits on subtasks.
"""

from __future__ import annotations

from typing import Any

from celery import Celery
from kombu import Queue

from phimai.core.config import Settings
from phimai.execution.queues import QUEUE_POLICIES, QueueName, queue_for_task

TASK_MODULES = (
    "phimai_worker.tasks.maintenance",
    "phimai_worker.tasks.projects",
    "phimai_worker.tasks.memory",
    "phimai_worker.tasks.billing",
    "phimai_worker.tasks.orchestration",
)


def route_task(
    name: str, args: Any, kwargs: Any, options: Any, task: Any = None, **kw: Any
) -> dict[str, str]:
    return {"queue": queue_for_task(name).value}


def create_celery_app(settings: Settings) -> Celery:
    app = Celery("phimai", include=list(TASK_MODULES))
    maintenance = QUEUE_POLICIES[QueueName.MAINTENANCE]
    app.conf.update(
        broker_url=settings.redis_broker_url.get_secret_value(),
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": 3600},
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        event_serializer="json",
        result_backend=None,
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_queues=[Queue(queue.value) for queue in QueueName],
        task_routes=(route_task,),
        task_create_missing_queues=False,
        task_default_queue=QueueName.MAINTENANCE.value,
        task_soft_time_limit=maintenance.soft_time_limit_seconds,
        task_time_limit=maintenance.time_limit_seconds,
        worker_hijack_root_logger=False,
        worker_send_task_events=False,
        enable_utc=True,
        timezone="UTC",
    )
    return app
