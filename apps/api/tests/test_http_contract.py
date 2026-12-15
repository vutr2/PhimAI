from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from phimai.core.config import Environment, Settings
from phimai_api.openapi import build_schema

REPO_ROOT = Path(__file__).resolve().parents[3]
ClientFactory = Callable[..., TestClient]


def test_security_headers_on_every_response(healthy_client: TestClient) -> None:
    for path in ("/healthz", "/v1/meta", "/does-not-exist"):
        response = healthy_client.get(path)
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "strict-transport-security" not in response.headers


def test_request_id_generated_and_safe_inbound_echoed(healthy_client: TestClient) -> None:
    generated = healthy_client.get("/healthz").headers["x-request-id"]
    assert len(generated) == 32
    echoed = healthy_client.get("/healthz", headers={"X-Request-ID": "trace-abc-12345"})
    assert echoed.headers["x-request-id"] == "trace-abc-12345"
    injected = healthy_client.get("/healthz", headers={"X-Request-ID": "bad id with spaces"})
    assert injected.headers["x-request-id"] != "bad id with spaces"


def test_structured_404_and_405(healthy_client: TestClient) -> None:
    not_found = healthy_client.get("/v1/does-not-exist", headers={"X-Request-ID": "req-00000001"})
    assert not_found.status_code == 404
    assert not_found.json() == {
        "error": {
            "code": "not_found",
            "message": "Resource not found.",
            "request_id": "req-00000001",
        }
    }
    wrong_method = healthy_client.post("/healthz")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"


def test_meta(healthy_client: TestClient) -> None:
    assert healthy_client.get("/v1/meta").json() == {
        "service": "phimai-api",
        "api_version": "v1",
        "build_version": "0.1.0",
    }


def test_cors_allows_only_configured_origin(healthy_client: TestClient) -> None:
    preflight = {"Access-Control-Request-Method": "GET"}
    allowed = healthy_client.options(
        "/v1/meta", headers={"Origin": "http://localhost:3000", **preflight}
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    denied = healthy_client.options(
        "/v1/meta", headers={"Origin": "https://evil.example", **preflight}
    )
    assert "access-control-allow-origin" not in denied.headers


def test_docs_disabled_outside_local_and_test(
    client_factory: ClientFactory, test_settings: Callable[[Environment], Settings]
) -> None:
    with client_factory(settings=test_settings(Environment.STAGING)) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_committed_openapi_contract_is_current() -> None:
    committed = json.loads(
        (REPO_ROOT / "packages/contracts/openapi.json").read_text(encoding="utf-8")
    )
    assert committed == build_schema(), "run `make contracts` and commit the regenerated contract"
