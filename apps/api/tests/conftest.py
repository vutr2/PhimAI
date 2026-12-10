from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from phimai.core.config import Environment, Settings
from phimai_api.dependencies import AppContainer
from phimai_api.main import create_app


class FakeCheck:
    def __init__(self, name: str, error: Exception | None = None, hang: bool = False) -> None:
        self.name = name
        self.error = error
        self.hang = hang

    async def check(self) -> None:
        if self.hang:
            await asyncio.Event().wait()
        if self.error is not None:
            raise self.error


def make_settings(env: Environment = Environment.TEST) -> Settings:
    return Settings(
        env=env,
        database_url=SecretStr("postgresql+psycopg://t:t@127.0.0.1:5432/t"),
        redis_cache_url=SecretStr("redis://127.0.0.1:6379/0"),
        redis_broker_url=SecretStr("redis://127.0.0.1:6380/0"),
        cors_allowed_origins=("http://localhost:3000",),
        dependency_check_timeout_seconds=0.2,
    )


def client_with_checks(*checks: FakeCheck, settings: Settings | None = None) -> TestClient:
    settings = settings or make_settings()
    app = create_app(settings, container_factory=lambda s: AppContainer(s, readiness_checks=checks))
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def healthy_client() -> Iterator[TestClient]:
    with client_with_checks(
        FakeCheck("postgres"), FakeCheck("redis_cache"), FakeCheck("redis_broker")
    ) as client:
        yield client


@pytest.fixture
def fake_check() -> type[FakeCheck]:
    return FakeCheck


@pytest.fixture
def client_factory() -> Callable[..., TestClient]:
    return client_with_checks


@pytest.fixture
def test_settings() -> Callable[[Environment], Settings]:
    return make_settings
