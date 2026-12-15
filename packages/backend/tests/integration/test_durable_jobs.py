"""P03 on real PostgreSQL: operations, transactional outbox, relay, leases and reconciliation.

Runs as the real roles: ``runtime`` (phimai_app, RLS) for domain/worker code, ``system`` (the
relay login, phimai_system) for the relay, ``owner`` only to arrange time (expire a lease, make a
delayed retry due) and to inspect rows.

The relay functions are global (all users). Tests that publish therefore also publish any pending
rows that are not theirs (on a dev machine: rows queued while the compose relay was paused) to an
in-memory recorder. That is the "lost message" case: those operations stay queued and the
reconciler dispatches them again after ``relay_stale_dispatch_seconds``. Tests that make
publishing fail first drain foreign rows with a working recorder, so they dead-letter only their
own rows.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from random import Random
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.config import Settings
from phimai.core.errors import ConfigurationError, OverloadedError, RateLimitedError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import (
    AdmissionLimits,
    Backoff,
    JobQueue,
    NeedsReview,
    OperationContext,
    OperationRunner,
    PermanentFailure,
    RetryLater,
    RunOutcome,
    cancel_operation,
)
from phimai.execution.relay import OutboxRelay, RelayConfig
from phimai.persistence import operations as ops_repo
from phimai.persistence.database import create_system_db_engine
from phimai.persistence.rls import user_scope

pytestmark = pytest.mark.integration

TASK = "phimai.maintenance.test_probe"  # routable (maintenance queue); never published for real
FAST = Backoff(base_seconds=0.01, cap_seconds=0.01, rng=Random(0))


@dataclass
class Recorder:
    sent: list[TaskEnvelope] = field(default_factory=list)
    fail: Exception | None = None

    def publish(self, envelope: TaskEnvelope) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append(envelope)

    def for_users(self, *users: UUID) -> list[TaskEnvelope]:
        return [e for e in self.sent if e.tenant_id in users]


@pytest.fixture
async def system(settings: Settings) -> AsyncIterator[AsyncEngine]:
    if settings.relay_database_url is None:
        pytest.fail("PHIMAI_RELAY_DATABASE_URL is required (make env, then make migrate)")
    engine = create_system_db_engine(settings.relay_database_url)
    yield engine
    await engine.dispose()


def make_relay(engine: AsyncEngine, recorder: Recorder, **config: object) -> OutboxRelay:
    return OutboxRelay(engine, recorder, RelayConfig(**config), FAST)  # type: ignore[arg-type]


def runner(runtime: AsyncEngine) -> OperationRunner:
    return OperationRunner(runtime, backoff=FAST, lease_seconds=60)


async def enqueue(
    runtime: AsyncEngine,
    user: UUID,
    *,
    subject: UUID | None = None,
    max_attempts: int = 3,
    jobs: JobQueue | None = None,
) -> UUID:
    async with user_scope(runtime, user) as conn:
        result = await (jobs or JobQueue()).enqueue(
            conn,
            owner_id=user,
            task_type=TASK,
            subject_id=subject or uuid4(),
            max_attempts=max_attempts,
        )
    return result.operation_id


async def drain(relay: OutboxRelay) -> None:
    while await relay.dispatch_once():
        pass


async def deliver(system: AsyncEngine, *users: UUID) -> list[TaskEnvelope]:
    recorder = Recorder()
    await drain(make_relay(system, recorder))
    return recorder.for_users(*users)


async def ok(context: OperationContext) -> None:
    return None


async def row(owner: AsyncEngine, op: UUID) -> dict[str, object]:
    async with owner.connect() as conn:
        result = (
            await conn.execute(
                text(
                    "SELECT status, attempts, fence, last_error, finished_at, "
                    "available_at > now() + interval '60 seconds' AS delayed, "
                    "cancel_requested_at FROM operations WHERE id = :id"
                ),
                {"id": op},
            )
        ).one()
    return dict(result._mapping)


async def outbox(owner: AsyncEngine, op: UUID) -> list[tuple[str, int, str | None]]:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT status, attempts, last_error FROM outbox_events "
                "WHERE operation_id = :id ORDER BY id"
            ),
            {"id": op},
        )
        return [(r[0], r[1], r[2]) for r in rows]


async def owner_exec(owner: AsyncEngine, sql: str, op: UUID) -> None:
    async with owner.begin() as conn:
        await conn.execute(text(sql), {"id": op})


async def make_due(owner: AsyncEngine, op: UUID) -> None:
    """Let time pass for a delayed retry or a failed dispatch."""
    await owner_exec(owner, "UPDATE operations SET available_at = now() WHERE id = :id", op)
    await owner_exec(
        owner,
        "UPDATE outbox_events SET available_at = now() "
        "WHERE operation_id = :id AND status = 'pending'",
        op,
    )


async def expire_lease(owner: AsyncEngine, op: UUID) -> None:
    await owner_exec(
        owner,
        "UPDATE operations SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
        op,
    )


async def run_sql(engine: AsyncEngine, sql: str, user: UUID | None) -> None:
    if user is None:
        async with engine.begin() as conn:
            await conn.execute(text(sql))
    else:
        async with user_scope(engine, user) as conn:
            await conn.execute(text(sql))


async def denied(engine: AsyncEngine, sql: str, user: UUID | None = None) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        await run_sql(engine, sql, user)


# ---- enqueue: atomic with the domain change, deduplicated -------------------------------------


async def test_enqueue_commits_with_the_domain_change_or_not_at_all(
    runtime: AsyncEngine, owner: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    subject = uuid4()

    async def enqueue_then_fail() -> None:
        async with user_scope(runtime, alice) as conn:
            await JobQueue().enqueue(conn, owner_id=alice, task_type=TASK, subject_id=subject)
            raise RuntimeError("the domain change failed")

    with pytest.raises(RuntimeError):
        await enqueue_then_fail()
    async with owner.connect() as conn:
        count = await conn.scalar(
            text("SELECT count(*) FROM operations WHERE subject_id = :s"), {"s": subject}
        )
    assert count == 0  # no orphan job without its domain change

    op = await enqueue(runtime, alice, subject=subject)
    assert (await row(owner, op))["status"] == "queued"
    assert await outbox(owner, op) == [("pending", 0, None)]


async def test_duplicate_enqueue_reuses_the_active_operation(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    subject = uuid4()
    first = await enqueue(runtime, alice, subject=subject)
    assert await enqueue(runtime, alice, subject=subject) == first
    assert len(await outbox(owner, first)) == 1
    (envelope,) = await deliver(system, alice)
    assert await runner(runtime).run(envelope, ok) is RunOutcome.SUCCEEDED
    # Once it has finished, the same request queues new work.
    assert await enqueue(runtime, alice, subject=subject) != first


async def test_admission_limits_refuse_before_writing(
    runtime: AsyncEngine, owner: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    jobs = JobQueue(AdmissionLimits(max_active_per_user=2, retry_after_seconds=7))
    await enqueue(runtime, alice, jobs=jobs)
    await enqueue(runtime, alice, jobs=jobs)
    with pytest.raises(RateLimitedError) as info:
        await enqueue(runtime, alice, jobs=jobs)
    assert info.value.retry_after_seconds == 7
    async with owner.connect() as conn:
        count = await conn.scalar(
            text("SELECT count(*) FROM operations WHERE owner_id = :u"), {"u": alice}
        )
    assert count == 2
    await enqueue(runtime, bob, jobs=jobs)  # another user is not affected
    async with user_scope(runtime, alice) as conn:  # cleanup work is never refused
        await jobs.enqueue(
            conn, owner_id=alice, task_type=TASK, subject_id=uuid4(), admission=False
        )
    with pytest.raises(OverloadedError):
        await enqueue(runtime, bob, jobs=JobQueue(AdmissionLimits(max_queue_depth=1)))
    with pytest.raises(ConfigurationError):  # unroutable work is refused before any write
        async with user_scope(runtime, alice) as conn:
            await JobQueue().enqueue(
                conn, owner_id=alice, task_type="phimai.nowhere.task", subject_id=uuid4()
            )


# ---- privileges and isolation -----------------------------------------------------------------


async def test_runtime_role_cannot_read_outbox_or_run_relay_functions(
    runtime: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await denied(runtime, "SELECT count(*) FROM outbox_events", alice)
    await denied(runtime, "UPDATE outbox_events SET status = 'dead'", alice)
    await denied(runtime, "SELECT * FROM phimai_outbox_claim(1, 1)", alice)
    await denied(runtime, "SELECT phimai_reap_expired_operations(1)", alice)
    await denied(runtime, "SELECT * FROM phimai_dead_letter_count()", alice)
    async with user_scope(runtime, alice) as conn:  # an aggregate number only
        assert await ops_repo.queue_depth(conn) >= 0


async def test_relay_role_reads_no_tables(system: AsyncEngine) -> None:
    for table in ("projects", "documents", "users", "operations", "outbox_events", "job_events"):
        await denied(system, f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608 - fixed names
    await denied(system, "SELECT phimai_queue_depth()")
    async with system.connect() as conn:
        failed, dead = await ops_repo.dead_letter_counts(conn)
    assert failed >= 0
    assert dead >= 0


async def test_operations_are_isolated_per_user(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    op = await enqueue(runtime, alice)
    async with user_scope(runtime, bob) as conn:
        assert await ops_repo.get_operation(conn, op) is None
        assert await ops_repo.claim_operation(conn, op, 60) is None
        assert await ops_repo.list_job_events(conn, op) == []
        assert await cancel_operation(conn, op) is None
    for owner_id in (bob, alice):  # FK (other owner) or RLS (forged owner) refuses the row
        with pytest.raises(DBAPIError):
            async with user_scope(runtime, bob) as conn:
                await ops_repo.insert_outbox(conn, owner_id, op)
    (envelope,) = await deliver(system, alice)
    forged = envelope.model_copy(update={"tenant_id": bob})
    assert await runner(runtime).run(forged, ok) is RunOutcome.SKIPPED
    assert (await row(owner, op))["status"] == "queued"


# ---- relay ------------------------------------------------------------------------------------


async def test_relay_publishes_each_committed_event_once(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    subjects = [uuid4() for _ in range(3)]
    ops = [await enqueue(runtime, alice, subject=s) for s in subjects]
    recorder = Recorder()
    relay = make_relay(system, recorder)
    await drain(relay)
    mine = recorder.for_users(alice)
    assert sorted(e.operation_id for e in mine) == sorted(ops)
    for envelope in mine:
        assert envelope.task_type == TASK
        assert envelope.job_id in subjects
        assert envelope.project_id is None
    await drain(relay)
    assert len(recorder.for_users(alice)) == 3  # nothing published twice
    for op in ops:
        assert await outbox(owner, op) == [("published", 1, None)]


async def test_concurrent_relays_publish_each_event_exactly_once(
    runtime: AsyncEngine, settings: Settings, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    ops = [await enqueue(runtime, alice) for _ in range(15)]
    assert settings.relay_database_url is not None
    other = create_system_db_engine(settings.relay_database_url)
    first, second = Recorder(), Recorder()
    try:
        await asyncio.gather(
            drain(make_relay(system, first, batch_size=4)),
            drain(make_relay(other, second, batch_size=4)),
        )
    finally:
        await other.dispose()
    published = [e.operation_id for e in first.for_users(alice) + second.for_users(alice)]
    assert sorted(published) == sorted(ops)


async def test_relay_crash_after_claim_republishes_after_the_claim_lease(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice)
    async with system.begin() as conn:  # a relay claims, then dies before publishing
        claimed = [
            c
            for c in await ops_repo.claim_dispatches(conn, 500, 30)
            if c.envelope["operation_id"] == str(op)
        ]
    assert len(claimed) == 1
    assert await deliver(system, alice) == []  # still leased to the dead relay
    await owner_exec(
        owner,
        "UPDATE outbox_events SET claimed_until = now() - interval '1 second' "
        "WHERE operation_id = :id",
        op,
    )
    assert [e.operation_id for e in await deliver(system, alice)] == [op]
    async with system.begin() as conn:  # the dead relay's late acknowledgement is fenced
        assert not await ops_repo.mark_dispatched(conn, claimed[0].event_id, claimed[0].attempt)
    assert await outbox(owner, op) == [("published", 2, None)]


async def test_publish_failures_retry_then_dead_letter(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await deliver(system)  # foreign pending rows must not be dead-lettered by this test
    op = await enqueue(runtime, alice)
    failing = make_relay(
        system, Recorder(fail=ConnectionError("broker down")), max_dispatch_attempts=2
    )
    assert await failing.dispatch_once() == 0
    assert await outbox(owner, op) == [("pending", 1, "publish_failed")]
    assert (await row(owner, op))["status"] == "queued"
    await make_due(owner, op)
    await failing.dispatch_once()
    assert await outbox(owner, op) == [("dead", 2, "publish_failed")]
    state = await row(owner, op)
    assert (state["status"], state["last_error"]) == ("failed", "dispatch_failed")
    async with user_scope(runtime, alice) as conn:
        kinds = [e.kind for e in await ops_repo.list_job_events(conn, op)]
    assert kinds == ["queued", "dead_lettered"]


async def test_invalid_dispatch_is_dead_lettered_at_once(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    await deliver(system)
    op = await enqueue(runtime, alice)
    relay = make_relay(system, Recorder(fail=ConfigurationError("no route")))
    await relay.dispatch_once()
    assert await outbox(owner, op) == [("dead", 1, "invalid_dispatch")]
    assert (await row(owner, op))["status"] == "failed"


async def test_fair_batches_interleave_users(
    runtime: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    await deliver(system)
    for _ in range(8):
        await enqueue(runtime, alice)
    await enqueue(runtime, bob)  # queued last, behind Alice's backlog
    recorder = Recorder()
    await make_relay(system, recorder, batch_size=2).dispatch_once()
    assert {e.tenant_id for e in recorder.sent} == {alice, bob}


async def test_lost_broker_message_is_dispatched_again(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice)
    assert len(await deliver(system, alice)) == 1  # published, then lost (broker rebuilt)
    reconciler = make_relay(system, Recorder(), stale_dispatch_seconds=0)
    assert (await reconciler.reconcile_once()).redispatched >= 1
    (again,) = await deliver(system, alice)
    assert again.operation_id == op
    assert await runner(runtime).run(again, ok) is RunOutcome.SUCCEEDED
    await reconciler.reconcile_once()
    assert await deliver(system, alice) == []  # finished work is never redispatched


# ---- worker side: claim, fencing, retries, dead letters, cancellation -------------------------


async def test_duplicate_delivery_runs_the_handler_once(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice)
    (envelope,) = await deliver(system, alice)
    calls = 0

    async def count(context: OperationContext) -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)

    work = runner(runtime)
    results = await asyncio.gather(work.run(envelope, count), work.run(envelope, count))
    assert sorted(results) == sorted([RunOutcome.SUCCEEDED, RunOutcome.SKIPPED])
    assert calls == 1
    assert await work.run(envelope, count) is RunOutcome.SKIPPED  # late duplicate
    state = await row(owner, op)
    assert (state["status"], state["attempts"]) == ("succeeded", 1)
    assert state["finished_at"] is not None


async def test_crashed_worker_is_recovered_and_fenced(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice)
    await deliver(system, alice)
    async with user_scope(runtime, alice) as conn:  # worker A claims, then dies
        dead_worker = await ops_repo.claim_operation(conn, op, 600)
    assert dead_worker is not None
    reconciler = make_relay(system, Recorder())
    await reconciler.reconcile_once()
    assert (await row(owner, op))["status"] == "running"  # lease still valid: not touched
    await expire_lease(owner, op)
    assert (await reconciler.reconcile_once()).reaped >= 1
    state = await row(owner, op)
    assert (state["status"], state["attempts"], state["last_error"]) == (
        "queued",
        1,
        "lease_expired",
    )
    (again,) = await deliver(system, alice)
    assert await runner(runtime).run(again, ok) is RunOutcome.SUCCEEDED
    async with user_scope(runtime, alice) as conn:  # worker A comes back: its fence is stale
        assert not await ops_repo.finish_operation(conn, op, dead_worker.fence, "failed", "late")
    state = await row(owner, op)
    assert (state["status"], state["attempts"], state["fence"]) == ("succeeded", 2, 2)


async def test_lease_expiry_on_the_last_attempt_dead_letters(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice, max_attempts=1)
    async with user_scope(runtime, alice) as conn:
        assert await ops_repo.claim_operation(conn, op, 600) is not None
    await expire_lease(owner, op)
    await make_relay(system, Recorder()).reconcile_once()
    state = await row(owner, op)
    assert (state["status"], state["last_error"]) == ("failed", "lease_expired")


async def test_retry_later_is_durable_and_not_early(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    op = await enqueue(runtime, alice)
    (envelope,) = await deliver(system, alice)

    async def scanner_down(context: OperationContext) -> None:
        raise RetryLater("scanner_unavailable", 120)

    work = runner(runtime)
    assert await work.run(envelope, scanner_down) is RunOutcome.RETRY_SCHEDULED
    state = await row(owner, op)
    assert (state["status"], state["delayed"]) == ("queued", True)
    assert await work.run(envelope, ok) is RunOutcome.SKIPPED  # redelivered early: not due
    assert await deliver(system, alice) == []  # its dispatch waits for the delay too
    await make_due(owner, op)
    (retry,) = await deliver(system, alice)
    assert await work.run(retry, ok) is RunOutcome.SUCCEEDED
    async with user_scope(runtime, alice) as conn:
        events = await ops_repo.list_job_events(conn, op)
    assert [e.kind for e in events] == [
        "queued",
        "started",
        "retry_scheduled",
        "started",
        "finished",
    ]
    assert events[2].detail["code"] == "scanner_unavailable"
    async with user_scope(runtime, bob) as conn:
        assert await ops_repo.list_job_events(conn, op) == []


async def test_unexpected_errors_retry_then_dead_letter(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice, max_attempts=2)
    (envelope,) = await deliver(system, alice)

    async def bug(context: OperationContext) -> None:
        raise RuntimeError("unexpected")

    work = runner(runtime)
    assert await work.run(envelope, bug) is RunOutcome.RETRY_SCHEDULED
    await make_due(owner, op)
    (retry,) = await deliver(system, alice)
    assert await work.run(retry, bug) is RunOutcome.FAILED
    state = await row(owner, op)
    assert (state["status"], state["attempts"], state["last_error"]) == (
        "failed",
        2,
        "unexpected_error",
    )
    async with system.connect() as conn:
        failed, _ = await ops_repo.dead_letter_counts(conn)
    assert failed >= 1


@pytest.mark.parametrize(
    ("error", "outcome", "code"),
    [
        (PermanentFailure("invalid_input"), RunOutcome.FAILED, "invalid_input"),
        (
            NeedsReview("provider_outcome_unknown"),
            RunOutcome.NEEDS_REVIEW,
            "provider_outcome_unknown",
        ),
    ],
)
async def test_permanent_failure_and_review_are_not_retried(
    runtime: AsyncEngine,
    owner: AsyncEngine,
    system: AsyncEngine,
    two_users: tuple[UUID, UUID],
    error: Exception,
    outcome: RunOutcome,
    code: str,
) -> None:
    alice, _ = two_users
    op = await enqueue(runtime, alice, max_attempts=5)
    (envelope,) = await deliver(system, alice)

    async def fail(context: OperationContext) -> None:
        raise error

    assert await runner(runtime).run(envelope, fail) is outcome
    state = await row(owner, op)
    assert (state["status"], state["attempts"], state["last_error"]) == (outcome.value, 1, code)


async def test_cancellation(
    runtime: AsyncEngine, owner: AsyncEngine, system: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    queued = await enqueue(runtime, alice)
    running = await enqueue(runtime, alice)
    envelopes = {e.operation_id: e for e in await deliver(system, alice)}
    async with user_scope(runtime, alice) as conn:
        assert await ops_repo.claim_operation(conn, running, 600) is not None
        await cancel_operation(conn, queued)
        await cancel_operation(conn, running)
    assert (await row(owner, queued))["status"] == "cancelled"
    assert await runner(runtime).run(envelopes[queued], ok) is RunOutcome.SKIPPED
    state = await row(owner, running)  # in flight: allowed to finish, flagged for stop
    assert state["status"] == "running"
    assert state["cancel_requested_at"] is not None
    await expire_lease(owner, running)  # its worker died: the reaper cancels, not retries
    await make_relay(system, Recorder()).reconcile_once()
    assert (await row(owner, running))["status"] == "cancelled"


async def test_concurrent_relays_never_double_claim_under_stress(
    runtime: AsyncEngine, settings: Settings, two_users: tuple[UUID, UUID]
) -> None:
    """Regression: the claim condition must be re-checked where rows are locked.

    Under READ COMMITTED, a relay that locks a row another relay has just claimed and committed
    re-evaluates only the locking query's own WHERE clause. Several relays with small batches over
    several rounds make that interleaving likely if the condition lives elsewhere.
    """
    alice, bob = two_users
    assert settings.relay_database_url is not None
    engines = [create_system_db_engine(settings.relay_database_url) for _ in range(3)]
    try:
        for _ in range(5):
            ops = [await enqueue(runtime, user) for user in (alice, bob) for _ in range(9)]
            recorders = [Recorder() for _ in engines]
            await asyncio.gather(
                *(
                    drain(make_relay(engine, recorder, batch_size=2))
                    for engine, recorder in zip(engines, recorders, strict=True)
                )
            )
            published = [e.operation_id for r in recorders for e in r.for_users(alice, bob)]
            assert len(published) == len(set(published)), "an event was published twice"
            assert sorted(published) == sorted(ops)
            # Finish them so the per-user admission limit is not reached in the next round.
            for recorder in recorders:
                for envelope in recorder.for_users(alice, bob):
                    assert await runner(runtime).run(envelope, ok) is RunOutcome.SUCCEEDED
    finally:
        for engine in engines:
            await engine.dispose()
