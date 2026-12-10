from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from phimai.core.errors import ConfigurationError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.queues import QUEUE_POLICIES, QueueName, queue_for_task


def test_every_queue_has_a_policy() -> None:
    assert set(QUEUE_POLICIES) == set(QueueName)
    for policy in QUEUE_POLICIES.values():
        assert 0 < policy.soft_time_limit_seconds < policy.time_limit_seconds


@pytest.mark.parametrize(
    ("task", "queue"),
    [
        ("phimai.orchestration.resume_run", QueueName.ORCHESTRATION),
        ("phimai.memory.ingest", QueueName.MEMORY_INGESTION),
        ("phimai.embedding.embed_batch", QueueName.EMBEDDING),
        ("phimai.media_image.generate", QueueName.MEDIA_IMAGE),
        ("phimai.media_video.poll", QueueName.MEDIA_VIDEO),
        ("phimai.media_audio.tts", QueueName.MEDIA_AUDIO),
        ("phimai.render.timeline", QueueName.RENDER),
        ("phimai.maintenance.heartbeat", QueueName.MAINTENANCE),
    ],
)
def test_routing(task: str, queue: QueueName) -> None:
    assert queue_for_task(task) is queue


@pytest.mark.parametrize(
    "task", ["celery.backend_cleanup", "phimai.unknown.x", "phimai", "evil.task"]
)
def test_unknown_tasks_fail_closed(task: str) -> None:
    with pytest.raises(ConfigurationError):
        queue_for_task(task)


def test_envelope_accepts_only_ids_and_rejects_extra_payload() -> None:
    ids = {name: uuid.uuid4() for name in ("operation_id", "job_id", "tenant_id")}
    envelope = TaskEnvelope(task_type="phimai.media_video.poll", **ids)
    assert envelope.schema_version == 1
    with pytest.raises(ValidationError):
        TaskEnvelope(task_type="phimai.media_video.poll", token="secret", **ids)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        TaskEnvelope(task_type="os.system", **ids)
