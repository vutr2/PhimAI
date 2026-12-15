"""P03 units: state table, backoff, leases and relay settings (SQL behaviour: integration)."""

from __future__ import annotations

import re
from pathlib import Path
from random import Random
from typing import Any

import pytest
from pydantic import ValidationError

from phimai.core.config import Settings
from phimai.core.errors import ConfigurationError
from phimai.execution.jobs import Backoff
from phimai.execution.queues import QUEUE_POLICIES, QueueName, lease_seconds_for
from phimai.execution.states import (
    ACTIVE,
    DEAD_LETTER,
    TERMINAL,
    TRANSITIONS,
    WAITING,
    OperationStatus,
    can_transition,
)

MIGRATION = Path(__file__).resolve().parents[4] / "migrations/versions/0004_durable_jobs.py"

BASE: dict[str, Any] = {
    "env": "local",
    "database_url": "postgresql+psycopg://phimai_runtime:p@127.0.0.1:55432/phimai",
    "migration_database_url": "postgresql+psycopg://phimai:p@127.0.0.1:55432/phimai",
    "redis_cache_url": "redis://:p@127.0.0.1:56379/0",
    "redis_broker_url": "redis://:p@127.0.0.1:56380/0",
}


def test_every_status_has_a_transition_entry_and_terminals_are_final() -> None:
    assert set(TRANSITIONS) == set(OperationStatus)
    for status in TERMINAL:
        assert TRANSITIONS[status] == frozenset()
    assert not (ACTIVE & TERMINAL)
    assert not (WAITING & TERMINAL)
    assert DEAD_LETTER <= TERMINAL


def test_database_status_check_matches_the_enum() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    block = re.search(r"_STATUSES = \((.*?)\)\n", source, re.S)
    assert block is not None
    in_db = set(re.findall(r"'([a-z_]+)'", block.group(1)))
    assert in_db == {status.value for status in OperationStatus}


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        (OperationStatus.QUEUED, OperationStatus.RUNNING, True),
        (OperationStatus.QUEUED, OperationStatus.SUCCEEDED, False),  # must be claimed first
        (OperationStatus.RUNNING, OperationStatus.QUEUED, True),  # retry later
        (OperationStatus.RUNNING, OperationStatus.WAITING_PROVIDER, True),
        (OperationStatus.WAITING_APPROVAL, OperationStatus.QUEUED, True),
        (OperationStatus.SUCCEEDED, OperationStatus.RUNNING, False),
        (OperationStatus.CANCELLED, OperationStatus.QUEUED, False),
    ],
)
def test_transitions(current: OperationStatus, target: OperationStatus, allowed: bool) -> None:
    assert can_transition(current, target) is allowed


def test_backoff_grows_with_jitter_and_is_capped() -> None:
    backoff = Backoff(base_seconds=5, cap_seconds=60, rng=Random(7))
    for attempt, ceiling in [(1, 5), (2, 10), (3, 20), (4, 40), (5, 60), (12, 60)]:
        for _ in range(50):
            assert ceiling / 2 <= backoff.delay(attempt) <= ceiling


def test_lease_outlives_the_queue_time_limit() -> None:
    for name, queue in [
        ("phimai.memory.process_upload", QueueName.MEMORY_INGESTION),
        ("phimai.maintenance.purge_project", QueueName.MAINTENANCE),
        ("phimai.render.timeline", QueueName.RENDER),
    ]:
        assert lease_seconds_for(name) > QUEUE_POLICIES[queue].time_limit_seconds
    with pytest.raises(ConfigurationError):
        lease_seconds_for("phimai.unknown.task")


def test_relay_role_must_differ_from_runtime_and_owner() -> None:
    ok = Settings(
        **BASE,
        relay_database_url="postgresql+psycopg://phimai_relay:p@127.0.0.1:55432/phimai",
    )
    assert ok.relay_database_url is not None
    for user in ("phimai_runtime", "phimai"):
        with pytest.raises(ValidationError, match="relay database role"):
            Settings(
                **BASE,
                relay_database_url=f"postgresql+psycopg://{user}:p@127.0.0.1:55432/phimai",
            )
    with pytest.raises(ValidationError):
        Settings(**BASE, relay_database_url="mysql://phimai_relay:p@h/db")


def test_admission_and_relay_settings_are_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(**BASE, queue_max_active_per_user=0)
    with pytest.raises(ValidationError):
        Settings(**BASE, relay_stale_dispatch_seconds=5)
