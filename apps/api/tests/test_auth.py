"""HTTP authentication contract: 401/403/503 shapes, no token echo, identity from token only."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from phimai.identity.service import IdentityService
from phimai.identity.verifier import (
    DescopeSessionVerifier,
    SessionVerifier,
    TestIdentityVerifier,
    UnconfiguredVerifier,
)
from phimai.persistence.users import UserRecord
from phimai_api.dependencies import AppContainer
from phimai_api.main import create_app

from .conftest import make_settings

PROJECT_ID = "P2TestProject0000000000000"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeDirectory:
    def __init__(self) -> None:
        self.users: dict[UUID, UserRecord] = {}
        self.ids: dict[tuple[str, str], UUID] = {}
        self.disabled: set[str] = set()

    async def resolve(self, provider: str, subject: str) -> UUID | None:
        if subject in self.disabled:
            return None
        if (provider, subject) not in self.ids:
            user_id = uuid4()
            self.ids[(provider, subject)] = user_id
            self.users[user_id] = UserRecord(user_id, provider, "active", datetime.now(UTC))
        return self.ids[(provider, subject)]

    async def get(self, user_id: UUID) -> UserRecord | None:
        return self.users.get(user_id)


def _client(verifier: SessionVerifier | None, directory: FakeDirectory) -> TestClient:
    identity = IdentityService(verifier, directory) if verifier is not None else None
    app = create_app(
        make_settings(),
        container_factory=lambda s: AppContainer(s, readiness_checks=(), identity=identity),
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def directory() -> FakeDirectory:
    return FakeDirectory()


@pytest.fixture
def test_client(directory: FakeDirectory) -> Iterator[TestClient]:
    with _client(TestIdentityVerifier(), directory) as client:
        yield client


def _assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    assert body["error"]["request_id"]
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "test.alice"},
        {"Authorization": "Basic dGVzdDp0ZXN0"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer not-a-test-token"},
    ],
)
def test_missing_or_bad_credentials_get_401(
    test_client: TestClient, headers: dict[str, str]
) -> None:
    response = test_client.get("/v1/me", headers=headers)
    _assert_error(response, 401, "unauthenticated")
    assert response.headers["www-authenticate"] == "Bearer"
    assert "not-a-test-token" not in response.text


def test_me_returns_own_account_only(test_client: TestClient) -> None:
    alice = test_client.get("/v1/me", headers={"Authorization": "Bearer test.alice"})
    again = test_client.get("/v1/me", headers={"Authorization": "Bearer test.alice"})
    bob = test_client.get("/v1/me", headers={"Authorization": "Bearer test.bob"})
    assert alice.status_code == bob.status_code == 200
    assert alice.json()["user_id"] == again.json()["user_id"] != bob.json()["user_id"]
    assert alice.json()["identity_provider"] == "test"
    assert alice.headers["cache-control"] == "private, no-store"


def test_client_cannot_choose_identity(test_client: TestClient) -> None:
    alice = test_client.get("/v1/me", headers={"Authorization": "Bearer test.alice"}).json()
    bob = test_client.get(
        "/v1/me",
        params={"user_id": alice["user_id"]},
        headers={"Authorization": "Bearer test.bob", "X-User-Id": alice["user_id"]},
    ).json()
    assert bob["user_id"] != alice["user_id"]


def test_disabled_account_gets_403(test_client: TestClient, directory: FakeDirectory) -> None:
    directory.disabled.add("mallory")
    response = test_client.get("/v1/me", headers={"Authorization": "Bearer test.mallory"})
    _assert_error(response, 403, "forbidden")


@pytest.mark.parametrize("verifier", [None, UnconfiguredVerifier()])
def test_unconfigured_identity_fails_closed_with_503(
    verifier: SessionVerifier | None, directory: FakeDirectory
) -> None:
    with _client(verifier, directory) as client:
        response = client.get("/v1/me", headers={"Authorization": "Bearer test.alice"})
        _assert_error(response, 503, "dependency_unavailable")
        assert client.get("/healthz").status_code == 200


def _descope_token(**overrides: Any) -> str:
    now = int(time.time())
    claims = {"sub": "U2descopeUser", "iss": PROJECT_ID, "drn": "DS", "exp": now + 600}
    claims.update(overrides)
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k1"})


def test_descope_tokens_over_http(directory: FakeDirectory) -> None:
    jwk = {**RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1", "alg": "RS256"}
    with _client(DescopeSessionVerifier(PROJECT_ID, public_key=jwk), directory) as client:
        ok = client.get("/v1/me", headers={"Authorization": f"Bearer {_descope_token()}"})
        assert ok.status_code == 200
        assert ok.json()["identity_provider"] == "descope"

        expired = _descope_token(exp=int(time.time()) - 60)
        response = client.get("/v1/me", headers={"Authorization": f"Bearer {expired}"})
        _assert_error(response, 401, "unauthenticated")
        assert expired not in response.text

        refresh = _descope_token(drn="DSR")
        response = client.get("/v1/me", headers={"Authorization": f"Bearer {refresh}"})
        _assert_error(response, 401, "unauthenticated")


def test_openapi_declares_bearer_security(test_client: TestClient) -> None:
    schema = test_client.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert schema["paths"]["/v1/me"]["get"]["security"] == [{"HTTPBearer": []}]
