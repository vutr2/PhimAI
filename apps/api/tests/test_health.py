from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

ClientFactory = Callable[..., TestClient]


def test_liveness(healthy_client: TestClient) -> None:
    response = healthy_client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_all_ok(healthy_client: TestClient) -> None:
    response = healthy_client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"postgres": "ok", "redis_cache": "ok", "redis_broker": "ok"},
    }


def test_readiness_failure_is_503_without_leaking_detail(
    fake_check: Any, client_factory: ClientFactory
) -> None:
    secret_error = RuntimeError("could not connect to postgresql://phimai:hunter2@db:5432")
    checks = (
        fake_check("postgres", error=secret_error),
        fake_check("redis_cache"),
        fake_check("redis_broker"),
    )
    with client_factory(*checks) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["postgres"] == "unavailable"
    assert "hunter2" not in response.text
    assert "postgresql://" not in response.text


def test_readiness_times_out_hanging_dependency(
    fake_check: Any, client_factory: ClientFactory
) -> None:
    checks = (
        fake_check("postgres"),
        fake_check("redis_cache", hang=True),
        fake_check("redis_broker"),
    )
    with client_factory(*checks) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "postgres": "ok",
        "redis_cache": "unavailable",
        "redis_broker": "ok",
    }
