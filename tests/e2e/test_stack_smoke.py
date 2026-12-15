"""Cross-service smoke tests for the running local stack (`make up`).

Covers P00 acceptance: the stack boots, health/readiness work, the web reaches the API, the worker
consumes every queue and processes a routed task, and no service port is exposed beyond localhost.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
from collections.abc import Iterator

import httpx
import pytest
from celery import Celery

from phimai.core.config import Settings, get_settings
from phimai.execution.queues import QueueName
from phimai_worker.app import create_celery_app
from phimai_worker.tasks.maintenance import HEARTBEAT_TASK

pytestmark = pytest.mark.e2e

API_URL = os.environ.get("PHIMAI_E2E_API_URL", "http://127.0.0.1:8000")
WEB_URL = os.environ.get("PHIMAI_E2E_WEB_URL", "http://127.0.0.1:3000")
COMPOSE = ["docker", "compose", "--project-directory", ".", "-f", "infra/compose.yaml",
           "--env-file", ".env"]  # fmt: skip


def _compose(*args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [*COMPOSE, *args], check=True, capture_output=True, text=True, timeout=60
    )
    return result.stdout


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def celery_client(settings: Settings) -> Celery:
    return create_celery_app(settings)


def test_api_health_and_readiness() -> None:
    assert httpx.get(f"{API_URL}/healthz", timeout=5).json() == {"status": "ok"}
    ready = httpx.get(f"{API_URL}/readyz", timeout=5)
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "checks": {"postgres": "ok", "redis_cache": "ok", "redis_broker": "ok"},
    }
    assert ready.headers["cache-control"] == "private, no-store"


def test_api_requires_authentication() -> None:
    response = httpx.get(f"{API_URL}/v1/me", timeout=5)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    assert response.headers["www-authenticate"] == "Bearer"


def test_api_identity_is_isolated_per_user(settings: Settings) -> None:
    """Runs against the compose API, which connects as the non-owner runtime role (P01)."""
    if settings.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode; isolation is covered by integration tests")
    suffix = secrets.token_hex(4)

    def me(subject: str) -> httpx.Response:
        headers = {"Authorization": f"Bearer test.e2e-{subject}-{suffix}"}
        return httpx.get(f"{API_URL}/v1/me", headers=headers, timeout=5)

    alice, alice_again, bob = me("alice"), me("alice"), me("bob")
    assert alice.status_code == bob.status_code == 200
    assert alice.json()["user_id"] == alice_again.json()["user_id"] != bob.json()["user_id"]
    assert alice.headers["cache-control"] == "private, no-store"


def test_web_renders_vietnamese_status_from_api() -> None:
    response = httpx.get(f"{WEB_URL}/trang-thai", timeout=10)
    assert response.status_code == 200
    assert '<html lang="vi"' in response.text
    assert "Xưởng phim ngắn AI" in response.text
    assert 'data-status="ready"' in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "x-powered-by" not in response.headers


def test_web_studio_serves_mock_data_in_local_stack() -> None:
    home = httpx.get(WEB_URL, timeout=10)
    assert home.status_code == 200
    assert "Xưởng phim ngắn AI" in home.text
    studio = httpx.get(f"{WEB_URL}/studio", timeout=10)
    assert studio.status_code == 200
    assert "Dự án của tôi" in studio.text
    assert "Chế độ mô phỏng" in studio.text
    missing = httpx.get(f"{WEB_URL}/du-an/khong-ton-tai/ke-hoach", timeout=10)
    assert missing.status_code == 404


def test_web_settings_shows_backend_account() -> None:
    """Web -> API with the session token (test identity in the local stack) -> account via RLS."""
    response = httpx.get(f"{WEB_URL}/cai-dat", timeout=10)
    assert response.status_code == 200
    assert "Đã kết nối" in response.text
    match = re.search(r'data-testid="account-id">([0-9a-f-]{36})<', response.text)
    assert match, "account ID from /v1/me not rendered"
    again = httpx.get(f"{WEB_URL}/cai-dat", timeout=10)
    assert match.group(1) in again.text  # stable mapping, same user on every request
    assert "test.test-user" not in response.text  # the API token never reaches the browser


def test_worker_consumes_every_queue(celery_client: Celery) -> None:
    active = celery_client.control.inspect(timeout=5).active_queues()
    assert active, "no worker answered the inspect broadcast"
    consumed = {queue["name"] for queues in active.values() for queue in queues}
    assert consumed == {queue.value for queue in QueueName}


def test_routed_task_is_processed_by_worker(celery_client: Celery) -> None:
    nonce = secrets.token_hex(8)
    result = celery_client.send_task(HEARTBEAT_TASK, args=[nonce])
    assert result.id
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if nonce in _compose("logs", "--no-color", "--since", "2m", "worker"):
            return
        time.sleep(0.5)
    pytest.fail("worker did not log the heartbeat within 20s")


def test_published_ports_bind_to_localhost_only() -> None:
    rows = [json.loads(line) for line in _compose("ps", "--format", "json").splitlines() if line]
    published = [p for row in rows for p in row.get("Publishers") or [] if p.get("PublishedPort")]
    assert published, "expected published ports"
    exposed = [p for p in published if p.get("URL") not in {"127.0.0.1"}]
    assert not exposed, f"ports exposed beyond localhost: {exposed}"


def _user(subject: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test.e2e-{subject}"}


def test_projects_are_isolated_per_user(settings: Settings) -> None:
    """P02 through the real API, runtime role and RLS."""
    if settings.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode; isolation is covered by integration tests")
    suffix = secrets.token_hex(4)
    alice, bob = _user(f"alice-{suffix}"), _user(f"bob-{suffix}")
    created = httpx.post(
        f"{API_URL}/v1/projects", json={"title": "Phim thử"}, headers=alice, timeout=5
    )
    assert created.status_code == 201
    project = created.json()
    path = f"{API_URL}/v1/projects/{project['id']}"
    assert httpx.get(path, headers=alice, timeout=5).json()["versions"][0]["version"] == 1
    assert httpx.get(path, headers=bob, timeout=5).status_code == 404
    assert httpx.delete(path, headers=bob, timeout=5).status_code == 404
    assert httpx.get(f"{API_URL}/v1/projects", headers=bob, timeout=5).json() == {"items": []}
    assert httpx.delete(path, headers=alice, timeout=5).status_code == 202
    assert httpx.get(path, headers=alice, timeout=5).status_code == 404


def test_uploads_fail_closed_without_storage(settings: Settings) -> None:
    if settings.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode")
    if settings.storage_configured:
        pytest.skip("R2 configured: the upload flow is covered by test_r2_storage")
    alice = _user(f"alice-{secrets.token_hex(4)}")
    project = httpx.post(
        f"{API_URL}/v1/projects", json={"title": "x"}, headers=alice, timeout=5
    ).json()
    response = httpx.post(
        f"{API_URL}/v1/projects/{project['id']}/uploads",
        json={"kind": "script", "filename": "a.txt", "content_type": "text/plain", "size_bytes": 3},
        headers=alice,
        timeout=5,
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "dependency_unavailable"


SANDBOX_PROBE = """
import subprocess, sys
from phimai.security import sandbox
from phimai.security.clamav import ClamdScanner
from phimai.security.upload_policy import FileType
assert sandbox.run_parser(FileType.TXT, "Cảnh 1".encode()).text == "Cảnh 1"
r = subprocess.run([sys.executable, "-I", "-c", "bytearray(2 * 1024**3)"], env={},
                   preexec_fn=sandbox._apply_limits, capture_output=True)
assert r.returncode != 0 and b"MemoryError" in r.stderr, r
assert ClamdScanner("clamav", 3310, 10).ping()
print("sandbox-ok")
"""


def test_worker_sandbox_limits_and_scanner_on_linux() -> None:
    """The memory cap only exists on Linux: prove it inside the worker container."""
    output = _compose("exec", "-T", "worker", "python", "-c", SANDBOX_PROBE)
    assert "sandbox-ok" in output
