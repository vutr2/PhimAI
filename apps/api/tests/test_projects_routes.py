"""HTTP contract of the P02 routes with a recording fake service (real behaviour: integration)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from phimai.core.errors import (
    NotFoundError,
    OverloadedError,
    RateLimitedError,
    RetryableError,
)
from phimai.identity.service import IdentityService
from phimai.identity.verifier import TestIdentityVerifier
from phimai.persistence.projects import ProjectRow, UploadRow
from phimai.projects.service import (
    ProjectDetail,
    ProjectService,
    StorageNotConfiguredError,
    UploadTicket,
)
from phimai.security.upload_policy import UploadKind
from phimai.storage.ports import SignedRequest
from phimai_api.dependencies import AppContainer
from phimai_api.main import create_app

from .conftest import make_settings
from .test_auth import FakeDirectory

NOW = datetime(2026, 12, 11, tzinfo=UTC)
PROJECT = ProjectRow(uuid4(), "Đêm mưa", "active", 1, NOW, NOW)
UPLOAD_ID = uuid4()


def _upload(user: UUID) -> UploadRow:
    return UploadRow(
        id=UPLOAD_ID,
        owner_id=user,
        project_id=PROJECT.id,
        kind="script",
        file_type="txt",
        filename="a.txt",
        content_type="text/plain",
        declared_size=3,
        quarantine_key=f"quarantine/{user}/{PROJECT.id}/{'0' * 32}",
        status="pending",
        reject_reason=None,
        asset_id=None,
        attempts=0,
        claimed_at=None,
        expires_at=NOW + timedelta(minutes=10),
        created_at=NOW,
    )


class FakeProjects:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.fail: Exception | None = None

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))
        if self.fail is not None:
            raise self.fail

    async def create_project(self, user_id: UUID, title: str) -> ProjectRow:
        self._record("create_project", user_id, title)
        return PROJECT

    async def list_projects(self, user_id: UUID) -> list[ProjectRow]:
        self._record("list_projects", user_id)
        return [PROJECT]

    async def get_project(self, user_id: UUID, project_id: UUID) -> ProjectDetail:
        self._record("get_project", user_id, project_id)
        return ProjectDetail(PROJECT, [], [])

    async def delete_project(self, user_id: UUID, project_id: UUID) -> None:
        self._record("delete_project", user_id, project_id)

    async def create_upload(self, user_id: UUID, project_id: UUID, **kw: Any) -> UploadTicket:
        self._record("create_upload", user_id, project_id, **kw)
        request = SignedRequest("PUT", "https://r2.invalid/k?X-Amz-Signature=s", {}, NOW)
        return UploadTicket(_upload(user_id), request)

    async def complete_upload(self, user_id: UUID, project_id: UUID, upload_id: UUID) -> UploadRow:
        self._record("complete_upload", user_id, project_id, upload_id)
        return _upload(user_id)

    async def get_upload(self, user_id: UUID, project_id: UUID, upload_id: UUID) -> UploadRow:
        self._record("get_upload", user_id, project_id, upload_id)
        return _upload(user_id)

    async def download(self, user_id: UUID, asset_id: UUID) -> SignedRequest:
        self._record("download", user_id, asset_id)
        return SignedRequest("GET", "https://r2.invalid/a?X-Amz-Signature=s", {}, NOW)


@pytest.fixture
def fake() -> FakeProjects:
    return FakeProjects()


@pytest.fixture
def client(fake: FakeProjects) -> Iterator[TestClient]:
    identity = IdentityService(TestIdentityVerifier(), FakeDirectory())
    app = create_app(
        make_settings(),
        container_factory=lambda s: AppContainer(
            s, readiness_checks=(), identity=identity, projects=cast(ProjectService, fake)
        ),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


AUTH = {"Authorization": "Bearer test.alice"}
P = f"/v1/projects/{PROJECT.id}"
ROUTES = [
    ("POST", "/v1/projects", {"title": "x"}),
    ("GET", "/v1/projects", None),
    ("GET", P, None),
    ("DELETE", P, None),
    (
        "POST",
        f"{P}/uploads",
        {"kind": "script", "filename": "a.txt", "content_type": "text/plain", "size_bytes": 3},
    ),
    ("GET", f"{P}/uploads/{UPLOAD_ID}", None),
    ("POST", f"{P}/uploads/{UPLOAD_ID}/complete", None),
    ("GET", f"/v1/assets/{uuid4()}/download", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_requires_a_session(
    client: TestClient, fake: FakeProjects, method: str, path: str, body: Any
) -> None:
    response = client.request(method, path, json=body)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert fake.calls == []


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_user_comes_from_the_token_only(
    client: TestClient, fake: FakeProjects, method: str, path: str, body: Any
) -> None:
    response = client.request(method, path, json=body, headers=AUTH)
    assert response.status_code in {200, 201, 202}, response.text
    assert response.headers["cache-control"] == "private, no-store"
    alice = fake.calls[0][1][0]
    client.request(method, path, json=body, headers={"Authorization": "Bearer test.bob"})
    assert fake.calls[1][1][0] != alice


def test_body_cannot_name_an_owner(client: TestClient, fake: FakeProjects) -> None:
    response = client.post(
        "/v1/projects", json={"title": "x", "owner_id": str(uuid4())}, headers=AUTH
    )
    assert response.status_code == 422
    assert fake.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"title": ""},
        {"title": "x" * 121},
        {},
    ],
)
def test_project_body_validated(client: TestClient, fake: FakeProjects, body: Any) -> None:
    assert client.post("/v1/projects", json=body, headers=AUTH).status_code == 422
    assert fake.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "video", "filename": "a.mp4", "content_type": "video/mp4", "size_bytes": 3},
        {"kind": "script", "filename": "a.txt", "content_type": "text/plain", "size_bytes": 0},
        {"kind": "script", "filename": "", "content_type": "text/plain", "size_bytes": 3},
        {"kind": "script", "filename": "a.txt", "content_type": "text/plain"},
    ],
)
def test_upload_body_validated(client: TestClient, fake: FakeProjects, body: Any) -> None:
    assert client.post(f"{P}/uploads", json=body, headers=AUTH).status_code == 422
    assert fake.calls == []


def test_upload_ticket_shape(client: TestClient, fake: FakeProjects) -> None:
    body = {"kind": "script", "filename": "a.txt", "content_type": "text/plain", "size_bytes": 3}
    ticket = client.post(f"{P}/uploads", json=body, headers=AUTH).json()
    assert ticket["request"]["method"] == "PUT"
    assert ticket["upload"]["status"] == "pending"
    assert "quarantine_key" not in ticket["upload"]  # storage layout stays private
    assert "owner_id" not in ticket["upload"]
    assert fake.calls[0][2]["kind"] is UploadKind.SCRIPT


def test_malformed_ids_are_422(client: TestClient, fake: FakeProjects) -> None:
    assert client.get("/v1/projects/not-a-uuid", headers=AUTH).status_code == 422
    assert fake.calls == []


def test_not_found_and_storage_errors(client: TestClient, fake: FakeProjects) -> None:
    fake.fail = NotFoundError("project not visible")
    response = client.get(P, headers=AUTH)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert "visible" not in response.text  # internal detail never leaks
    fake.fail = StorageNotConfiguredError("object storage not configured")
    response = client.get(f"/v1/assets/{uuid4()}/download", headers=AUTH)
    assert response.status_code == 503


def test_delete_is_accepted_without_body(client: TestClient) -> None:
    response = client.delete(P, headers=AUTH)
    assert response.status_code == 202
    assert response.content == b""


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (
            RateLimitedError("per-user active job limit reached", retry_after_seconds=30),
            429,
            "rate_limited",
        ),
        (
            OverloadedError("global queue depth limit reached", retry_after_seconds=45),
            503,
            "overloaded",
        ),
    ],
)
def test_admission_refusals_carry_retry_after(
    client: TestClient, fake: FakeProjects, error: RetryableError, status: int, code: str
) -> None:
    """P03 admission control: refused before anything is queued, with retry guidance."""
    fake.fail = error
    response = client.post(f"{P}/uploads/{UPLOAD_ID}/complete", headers=AUTH)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.headers["retry-after"] == str(error.retry_after_seconds)
    assert "limit reached" not in response.text  # internal detail never leaks
