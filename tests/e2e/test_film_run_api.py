"""A film run through the running stack, across a real worker restart (P07, ADR 0014).

Acceptance (handouts §17): the approval interrupt survives a process restart. The worker
container is restarted while the run waits for the owner. Afterwards, the approval resumes the
same graph thread from its PostgreSQL checkpoint.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Callable, Iterator
from typing import Any, cast

import httpx
import pytest

from phimai.core.config import Settings, get_settings

pytestmark = pytest.mark.e2e

API_URL = os.environ.get("PHIMAI_E2E_API_URL", "http://127.0.0.1:8000")
COMPOSE = [
    "docker",
    "compose",
    "--project-directory",
    ".",
    "-f",
    "infra/compose.yaml",
    "--env-file",
    ".env",
]
BRIEF = {
    "title": "Đêm Trung thu",
    "idea": "Hai chị em đi tìm con mèo lạc ở phố Hàng Mã. Đèn lồng sáng khắp phố. Mèo về nhà.",
    "target_seconds": 45,
    "aspect_ratio": "9:16",
}


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _key() -> dict[str, str]:
    return {"Idempotency-Key": f"e2e-{secrets.token_hex(8)}"}


def _wait_for(
    read: Callable[[], dict[str, Any]], done: Callable[[dict[str, Any]], bool], seconds: float
) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if done(value) or time.monotonic() > deadline:
            return value
        time.sleep(1)


def test_a_film_run_waits_for_approval_across_a_worker_restart(settings: Settings) -> None:
    if settings.auth_mode.value != "test":
        pytest.skip("stack runs Descope mode; runs are covered by integration tests")
    alice = {"Authorization": f"Bearer test.e2e-film-{secrets.token_hex(4)}"}
    with httpx.Client(base_url=API_URL, timeout=15) as client:
        project = client.post("/v1/projects", json={"title": "Phim e2e"}, headers=alice).json()
        order = client.post(
            "/v1/payments/orders", json={"package_id": "goi-500k"}, headers=alice | _key()
        ).json()
        assert (
            client.post(f"/v1/payments/mock/orders/{order['id']}/pay", headers=alice).status_code
            == 200
        )

        started = client.post(
            f"/v1/projects/{project['id']}/preproduction", json=BRIEF, headers=alice | _key()
        )
        assert started.status_code == 202
        run_id = started.json()["id"]

        def read() -> dict[str, Any]:
            return cast(dict[str, Any], client.get(f"/v1/runs/{run_id}", headers=alice).json())

        waiting = _wait_for(read, lambda r: r["status"] != "preproduction", 90)
        assert waiting["status"] == "awaiting_approval", waiting
        assert waiting["plan"]["status"] == "verified"
        quote = waiting["quote"]

        # The worker process dies and comes back while the run waits for the owner.
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [*COMPOSE, "restart", "worker"], check=True, capture_output=True, timeout=120
        )

        approved = client.post(
            f"/v1/runs/{run_id}/approve",
            json={
                "quote_id": quote["id"],
                "plan_version": waiting["plan_version"],
                "expected_total": quote["total"],
                "pricing_version": quote["pricing_version"],
            },
            headers=alice | _key(),
        )
        assert approved.status_code == 202, approved.text
        producing = _wait_for(read, lambda r: r["status"] != "awaiting_approval", 120)
        assert producing["status"] == "producing", producing
        assert producing["plan"]["status"] == "approved"
        assert producing["plan"]["production"]["waves"]
        balance = client.get("/v1/credits/balance", headers=alice).json()
        assert balance == {
            "balance": 6500 - 40,
            "held": quote["total"],
            "available": 6500 - 40 - quote["total"],
            "promo": 0,
            "promo_expires_at": None,
        }
