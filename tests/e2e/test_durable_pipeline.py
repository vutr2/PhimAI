"""P03 end to end: API -> outbox -> relay -> broker -> worker -> PostgreSQL, on the running stack.

Deleting a project queues its purge in the same transaction as the tombstone. These tests follow
that operation through the real relay and worker, and check that queued work survives a stopped
relay and a stopped broker (the API accepts work without the broker; nothing is lost).
"""

from __future__ import annotations

import secrets
import subprocess
import time
from collections.abc import Callable, Iterator

import httpx
import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import NullPool

from phimai.core.config import Settings, get_settings

pytestmark = pytest.mark.e2e

API_URL = "http://127.0.0.1:8000"
PURGE_TASK = "phimai.maintenance.purge_project"
COMPOSE = ["docker", "compose", "--project-directory", ".", "-f", "infra/compose.yaml",
           "--env-file", ".env"]  # fmt: skip


def _compose(*args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [*COMPOSE, *args], check=True, capture_output=True, text=True, timeout=120
    )


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    loaded = get_settings()
    if loaded.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode; the pipeline is covered by integration tests")
    yield loaded
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def owner_db(settings: Settings) -> Iterator[Engine]:
    """Schema owner, used only to observe operation state (never by the code under test)."""
    if settings.migration_database_url is None:
        pytest.fail("PHIMAI_MIGRATION_DATABASE_URL is required")
    engine = create_engine(settings.migration_database_url.get_secret_value(), poolclass=NullPool)
    yield engine
    engine.dispose()


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer test.e2e-p03-{secrets.token_hex(4)}"}


def _create_and_delete_project() -> str:
    headers = _headers()
    created = httpx.post(
        f"{API_URL}/v1/projects", json={"title": "P03"}, headers=headers, timeout=5
    )
    assert created.status_code == 201
    project_id: str = created.json()["id"]
    deleted = httpx.delete(f"{API_URL}/v1/projects/{project_id}", headers=headers, timeout=5)
    assert deleted.status_code == 202
    return project_id


def _purge_status(db: Engine, project_id: str) -> str | None:
    with db.connect() as conn:
        status: str | None = conn.execute(
            text(
                "SELECT status FROM operations WHERE task_type = :task AND subject_id = :p "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"task": PURGE_TASK, "p": project_id},
        ).scalar_one_or_none()
    return status


def _wait_for(check: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.5)
    return False


def test_purge_flows_through_outbox_relay_and_worker(owner_db: Engine) -> None:
    project_id = _create_and_delete_project()
    assert _wait_for(lambda: _purge_status(owner_db, project_id) == "succeeded", 30)
    with owner_db.connect() as conn:
        purged = conn.execute(
            text(
                "SELECT count(*) FROM audit_events "
                "WHERE action = 'project.purged' AND detail->>'project_id' = :p"
            ),
            {"p": project_id},
        ).scalar_one()
        kinds = [
            r[0]
            for r in conn.execute(
                text(
                    "SELECT e.kind FROM job_events e JOIN operations o ON o.id = e.operation_id "
                    "WHERE o.subject_id = :p ORDER BY e.id"
                ),
                {"p": project_id},
            )
        ]
    assert purged == 1
    assert kinds == ["queued", "started", "finished"]


def test_queued_work_survives_relay_downtime(owner_db: Engine) -> None:
    _compose("stop", "relay")
    try:
        project_id = _create_and_delete_project()
        time.sleep(2)  # bounded observation window: nothing may publish without the relay
        assert _purge_status(owner_db, project_id) == "queued"
    finally:
        _compose("start", "relay")
    assert _wait_for(lambda: _purge_status(owner_db, project_id) == "succeeded", 60)


def test_api_accepts_work_while_the_broker_is_down(owner_db: Engine) -> None:
    _compose("stop", "redis-broker")
    try:
        project_id = _create_and_delete_project()  # 202: the work is in the outbox, not the broker
        ready = httpx.get(f"{API_URL}/readyz", timeout=10)
        assert ready.status_code == 503
        assert ready.json()["checks"]["redis_broker"] == "unavailable"
        assert _purge_status(owner_db, project_id) == "queued"
    finally:
        _compose("start", "redis-broker")
    # The relay retries the failed publish with backoff; the worker reconnects to the broker.
    assert _wait_for(lambda: _purge_status(owner_db, project_id) == "succeeded", 120)
