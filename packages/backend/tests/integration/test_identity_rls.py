"""P01 tenant isolation on real PostgreSQL: runtime role, RLS policies and pooled-connection reset.

Runs as the runtime role from PHIMAI_DATABASE_URL (what API and worker use). The owner URL is used
only to arrange fixtures (disable an account) and to clean up. Refuses non-local environments.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.config import Settings
from phimai.persistence.database import create_async_db_engine
from phimai.persistence.rls import user_scope
from phimai.persistence.users import PostgresUserDirectory

pytestmark = pytest.mark.integration


async def test_runtime_role_is_least_privileged(runtime: AsyncEngine) -> None:
    async with runtime.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb, "
                    "pg_get_userbyid(c.relowner) = current_user AS owns_users, "
                    "has_table_privilege('public.users', 'INSERT') AS users_insert, "
                    "has_table_privilege('public.users', 'UPDATE') AS users_update, "
                    "has_table_privilege('public.users', 'DELETE') AS users_delete, "
                    "has_table_privilege('public.audit_events', 'UPDATE') AS audit_update, "
                    "has_table_privilege('public.audit_events', 'DELETE') AS audit_delete, "
                    "has_schema_privilege('public', 'CREATE') AS schema_create "
                    "FROM pg_roles r, pg_class c "
                    # Qualified: a hosted database may have other "users" tables (auth.users).
                    "WHERE r.rolname = current_user AND c.oid = CAST('public.users' AS regclass)"
                )
            )
        ).one()
    assert not any(row), f"runtime role has excess privilege: {row._asdict()}"


async def test_resolve_is_stable_distinct_and_concurrency_safe(
    runtime: AsyncEngine, owner: AsyncEngine, run_id: str
) -> None:
    directory = PostgresUserDirectory(runtime)
    results = await asyncio.gather(
        *(directory.resolve("test", f"{run_id}-carol") for _ in range(8))
    )
    assert len(set(results)) == 1
    assert results[0] is not None
    assert await directory.resolve("descope", f"{run_id}-carol") not in {results[0], None}
    async with owner.connect() as conn:
        created = await conn.scalar(
            text(
                "SELECT count(*) FROM audit_events WHERE user_id = :u AND action = 'user.created'"
            ),
            {"u": results[0]},
        )
    assert created == 1


async def test_user_sees_only_own_rows(runtime: AsyncEngine, two_users: tuple[UUID, UUID]) -> None:
    alice, bob = two_users
    async with user_scope(runtime, alice) as conn:
        visible = set((await conn.execute(text("SELECT id FROM users"))).scalars())
        by_id = (
            await conn.execute(text("SELECT id FROM users WHERE id = :id"), {"id": bob})
        ).one_or_none()
        audit_owners = set(
            (await conn.execute(text("SELECT DISTINCT user_id FROM audit_events"))).scalars()
        )
    assert visible == {alice}
    assert by_id is None
    assert audit_owners == {alice}
    directory = PostgresUserDirectory(runtime)
    record = await directory.get(bob)
    assert record is not None
    assert record.id == bob


async def test_no_scope_sees_nothing(runtime: AsyncEngine, two_users: tuple[UUID, UUID]) -> None:
    async with runtime.begin() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM audit_events")) == 0
        assert await conn.scalar(text("SELECT phimai_current_user_id()")) is None


@pytest.mark.parametrize("end", ["commit", "rollback"])
async def test_pooled_connection_does_not_keep_identity(
    settings: Settings, two_users: tuple[UUID, UUID], end: str
) -> None:
    alice, _ = two_users
    engine = create_async_db_engine(settings.model_copy(update={"db_pool_size": 1}))
    try:
        with pytest.raises(RuntimeError) if end == "rollback" else _nullcontext():
            async with user_scope(engine, alice) as conn:
                first_pid = await conn.scalar(text("SELECT pg_backend_pid()"))
                assert await conn.scalar(text("SELECT count(*) FROM users")) == 1
                if end == "rollback":
                    raise RuntimeError("simulated failure mid-request")
        async with engine.begin() as conn:
            assert await conn.scalar(text("SELECT pg_backend_pid()")) == first_pid
            assert await conn.scalar(text("SELECT phimai_current_user_id()")) is None
            assert await conn.scalar(text("SELECT count(*) FROM users")) == 0
    finally:
        await engine.dispose()


class _nullcontext:  # noqa: N801 - mirrors contextlib.nullcontext for the parametrized raises
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


async def test_cannot_write_for_another_user(
    runtime: AsyncEngine, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    async with user_scope(runtime, alice) as conn:
        await conn.execute(
            text("INSERT INTO audit_events (user_id, action) VALUES (:u, 'test.own_event')"),
            {"u": alice},
        )
    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_scope(runtime, alice) as conn:
            await conn.execute(
                text("INSERT INTO audit_events (user_id, action) VALUES (:u, 'test.forged')"),
                {"u": bob},
            )


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO users (identity_provider, subject) VALUES ('test', 'direct-insert')",
        "UPDATE users SET status = 'active'",
        "DELETE FROM users",
        "UPDATE audit_events SET action = 'x.y'",
        "DELETE FROM audit_events",
        "CREATE TABLE sneaky (id int)",
    ],
)
async def test_runtime_role_cannot_mutate_protected_data(
    runtime: AsyncEngine, two_users: tuple[UUID, UUID], statement: str
) -> None:
    alice, _ = two_users
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_scope(runtime, alice) as conn:
            await conn.execute(text(statement))


async def test_forged_scope_value_fails_closed(runtime: AsyncEngine) -> None:
    async with runtime.begin() as conn:
        await conn.execute(text("SELECT set_config('phimai.user_id', 'not-a-uuid', true)"))
        with pytest.raises(DBAPIError, match="uuid"):
            await conn.execute(text("SELECT count(*) FROM users"))


async def test_disabled_account_resolves_to_none(
    runtime: AsyncEngine, owner: AsyncEngine, run_id: str
) -> None:
    directory = PostgresUserDirectory(runtime)
    user_id = await directory.resolve("test", f"{run_id}-dave")
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": user_id}
        )
    assert await directory.resolve("test", f"{run_id}-dave") is None


async def test_resolve_rejects_invalid_subjects(runtime: AsyncEngine) -> None:
    directory = PostgresUserDirectory(runtime)
    for provider, subject in (("test", "has space"), ("other", "valid"), ("test", "x" * 129)):
        with pytest.raises(DBAPIError, match="check constraint"):
            await directory.resolve(provider, subject)
