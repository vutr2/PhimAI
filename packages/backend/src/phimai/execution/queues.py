"""Queue topology and task routing (handouts §12). Routing fails closed for unknown tasks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from phimai.core.errors import ConfigurationError

TASK_PREFIX = "phimai."


class QueueName(StrEnum):
    ORCHESTRATION = "orchestration"
    MEMORY_INGESTION = "memory_ingestion"
    EMBEDDING = "embedding"
    MEDIA_IMAGE = "media_image"
    MEDIA_VIDEO = "media_video"
    MEDIA_AUDIO = "media_audio"
    RENDER = "render"
    MAINTENANCE = "maintenance"


@dataclass(frozen=True, slots=True)
class QueuePolicy:
    """Initial per-queue limits (configuration defaults, not measured values)."""

    queue: QueueName
    soft_time_limit_seconds: int
    time_limit_seconds: int


# Task names are "phimai.<namespace>.<action>"; the namespace selects the queue.
_NAMESPACE_ROUTES: MappingProxyType[str, QueueName] = MappingProxyType(
    {
        "orchestration": QueueName.ORCHESTRATION,
        "memory": QueueName.MEMORY_INGESTION,
        "embedding": QueueName.EMBEDDING,
        "media_image": QueueName.MEDIA_IMAGE,
        "media_video": QueueName.MEDIA_VIDEO,
        "media_audio": QueueName.MEDIA_AUDIO,
        "render": QueueName.RENDER,
        "maintenance": QueueName.MAINTENANCE,
        # Payment reconciliation: off the media and render lanes (handouts §5).
        "billing": QueueName.MAINTENANCE,
    }
)

QUEUE_POLICIES: MappingProxyType[QueueName, QueuePolicy] = MappingProxyType(
    {
        QueueName.ORCHESTRATION: QueuePolicy(QueueName.ORCHESTRATION, 120, 180),
        QueueName.MEMORY_INGESTION: QueuePolicy(QueueName.MEMORY_INGESTION, 300, 360),
        QueueName.EMBEDDING: QueuePolicy(QueueName.EMBEDDING, 120, 180),
        QueueName.MEDIA_IMAGE: QueuePolicy(QueueName.MEDIA_IMAGE, 120, 180),
        QueueName.MEDIA_VIDEO: QueuePolicy(QueueName.MEDIA_VIDEO, 120, 180),
        QueueName.MEDIA_AUDIO: QueuePolicy(QueueName.MEDIA_AUDIO, 120, 180),
        QueueName.RENDER: QueuePolicy(QueueName.RENDER, 900, 960),
        QueueName.MAINTENANCE: QueuePolicy(QueueName.MAINTENANCE, 300, 360),
    }
)


def queue_for_task(task_name: str) -> QueueName:
    """Resolve the queue for a task name, or raise. There is no catch-all default queue."""
    if not task_name.startswith(TASK_PREFIX):
        raise ConfigurationError(f"task outside phimai namespace cannot be routed: {task_name!r}")
    namespace = task_name[len(TASK_PREFIX) :].split(".", 1)[0]
    try:
        return _NAMESPACE_ROUTES[namespace]
    except KeyError:
        raise ConfigurationError(f"no queue route for task {task_name!r}") from None


LEASE_MARGIN_SECONDS = 60


def lease_seconds_for(task_type: str) -> int:
    """Operation lease: the queue's hard time limit plus a margin, so a live worker never loses
    its lease to the reaper; a dead one is detected within that bound."""
    return QUEUE_POLICIES[queue_for_task(task_type)].time_limit_seconds + LEASE_MARGIN_SECONDS
