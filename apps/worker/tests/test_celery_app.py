from __future__ import annotations

import pytest
from pydantic import SecretStr

from phimai.core.config import Environment, Settings
from phimai.core.errors import ConfigurationError
from phimai.execution.queues import QueueName
from phimai_worker.app import create_celery_app
from phimai_worker.tasks.maintenance import HEARTBEAT_TASK, heartbeat

SETTINGS = Settings(
    env=Environment.TEST,
    database_url=SecretStr("postgresql+psycopg://t:t@127.0.0.1:5432/t"),
    redis_cache_url=SecretStr("redis://127.0.0.1:6379/0"),
    redis_broker_url=SecretStr("redis://:brokerpw@127.0.0.1:6380/0"),
)


@pytest.fixture
def app():  # type: ignore[no-untyped-def]
    celery = create_celery_app(SETTINGS)
    celery.loader.import_default_modules()
    return celery


def test_json_only_serialization_and_no_pickle(app) -> None:  # type: ignore[no-untyped-def]
    conf = app.conf
    assert conf.task_serializer == "json"
    assert conf.result_serializer == "json"
    assert list(conf.accept_content) == ["json"]
    assert "pickle" not in conf.accept_content


def test_reliability_settings(app) -> None:  # type: ignore[no-untyped-def]
    conf = app.conf
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_ignore_result is True
    assert conf.result_backend is None
    assert conf.task_create_missing_queues is False


def test_uses_broker_not_cache(app) -> None:  # type: ignore[no-untyped-def]
    assert app.conf.broker_url.endswith(":6380/0")


def test_all_queues_declared(app) -> None:  # type: ignore[no-untyped-def]
    assert {queue.name for queue in app.conf.task_queues} == {q.value for q in QueueName}


def test_heartbeat_registered_and_routed_to_maintenance(app) -> None:  # type: ignore[no-untyped-def]
    assert HEARTBEAT_TASK in app.tasks
    route = app.amqp.router.route({}, HEARTBEAT_TASK)
    assert route["queue"].name == QueueName.MAINTENANCE.value


def test_unknown_task_routing_fails_closed(app) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ConfigurationError):
        app.amqp.router.route({}, "phimai.unknown.task")


def test_heartbeat_validates_input() -> None:
    assert heartbeat.run("abc123") == {"status": "ok", "nonce": "abc123"}
    with pytest.raises(ValueError, match="alphanumeric"):
        heartbeat.run("$(rm -rf /)")
