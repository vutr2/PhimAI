"""Who can reach our objects (ADR 0003, migration 0007).

``test_only_our_roles_hold_privileges_on_our_objects`` audits the database the tests run against:
the local container, or the hosted Supabase project when ``PHIMAI_DB=external``. The simulation
recreates Supabase's documented Data API grants inside one transaction that is rolled back, so it
proves the migration's revocation on a database that has no such roles.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

pytestmark = pytest.mark.integration

API_ROLES = frozenset({"anon", "authenticated", "service_role"})
MIGRATION = Path(__file__).resolve().parents[4] / "migrations/versions/0007_hosted_api_roles.py"

# Grants on relations and routines in ``public``, excluding objects owned by extensions (pgvector).
GRANTS = text(
    "SELECT 'relation' AS kind, c.relname AS name, coalesce(r.rolname, 'PUBLIC') AS grantee, "
    "a.privilege_type AS privilege, false AS definer, true AS callable, "
    "pg_get_userbyid(c.relowner) AS owner "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "CROSS JOIN LATERAL aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') "
    "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = CAST('pg_class' AS regclass) "
    "AND d.objid = c.oid AND d.deptype = 'e') "
    "UNION ALL "
    "SELECT 'routine', p.proname, coalesce(r.rolname, 'PUBLIC'), a.privilege_type, p.prosecdef, "
    "p.prorettype NOT IN (CAST('trigger' AS regtype), CAST('event_trigger' AS regtype)), "
    "pg_get_userbyid(p.proowner) "
    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    "CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
    "LEFT JOIN pg_roles r ON r.oid = a.grantee "
    "WHERE n.nspname = 'public' "
    "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = CAST('pg_proc' AS regclass) "
    "AND d.objid = p.oid AND d.deptype = 'e')"
)
# Default privileges of the migration role (the owner of our objects), for the schema our
# objects live in and globally. Other schemas belong to Supabase's own products (``storage``):
# we create nothing there.
DEFAULT_GRANTS = text(
    "SELECT coalesce(r.rolname, 'PUBLIC') AS grantee, d.defaclobjtype AS objtype "
    "FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a "
    "LEFT JOIN pg_roles r ON r.oid = a.grantee "
    "WHERE d.defaclrole = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
    "AND (d.defaclnamespace = 0 OR d.defaclnamespace = CAST('public' AS regnamespace))"
)
# What Supabase's documented default privileges amount to (securing-your-api, read 2026-12-18).
SUPABASE_LIKE_GRANTS = (
    "CREATE ROLE anon NOLOGIN",
    "CREATE ROLE authenticated NOLOGIN",
    "CREATE ROLE service_role NOLOGIN",
    "GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role",
    "GRANT ALL ON ALL TABLES IN SCHEMA public TO anon, authenticated, service_role",
    "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated, service_role",
    "GRANT ALL ON ALL ROUTINES IN SCHEMA public TO anon, authenticated, service_role",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
    "GRANT ALL ON TABLES TO anon, authenticated, service_role",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
    "GRANT ALL ON SEQUENCES TO anon, authenticated, service_role",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
    "GRANT ALL ON ROUTINES TO anon, authenticated, service_role",
)


def _revoke_sql() -> str:
    spec = importlib.util.spec_from_file_location("migration_0007", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sql = module.REVOKE_HOSTED_API_ROLES
    assert isinstance(sql, str)
    return sql


async def violations(conn: AsyncConnection) -> list[str]:
    """Every grant on our objects that is not the owner's or our own group roles'.

    Trigger and event-trigger functions cannot be called directly, so PUBLIC may hold EXECUTE on
    them even when they are SECURITY DEFINER (Supabase's ``rls_auto_enable`` event trigger, for
    one). The Data API roles may hold nothing at all.
    """
    found: list[str] = []
    for row in (await conn.execute(GRANTS)).mappings():
        grantee, owner = row["grantee"], row["owner"]
        if grantee == owner:
            continue
        if grantee in API_ROLES:
            allowed: set[str] = set()
        elif row["kind"] == "relation":
            allowed = {"phimai_app"}
        elif row["definer"] and row["callable"]:  # owner's rights: only our narrow group roles
            allowed = {"phimai_app", "phimai_system"}
        else:
            allowed = {"phimai_app", "phimai_system", "PUBLIC"}
        if grantee not in allowed:
            found.append(f"{row['kind']} {row['name']}: {row['privilege']} to {grantee}")
    for row in (await conn.execute(DEFAULT_GRANTS)).mappings():
        if row["grantee"] in API_ROLES:
            found.append(f"default privilege on {row['objtype']} to {row['grantee']}")
    return found


async def test_only_our_roles_hold_privileges_on_our_objects(owner: AsyncEngine) -> None:
    async with owner.connect() as conn:
        assert await violations(conn) == []


# Tables the application role can read that would behave differently on Supabase, which turns
# RLS on for every new table in public (its rls_auto_enable event trigger): with RLS on and no
# policy, the role would silently see nothing. Every such table must state its RLS and policy.
RLS_GAPS = text(
    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
    "AND has_table_privilege('phimai_app', c.oid, 'SELECT') "
    "AND (NOT c.relrowsecurity "
    "OR NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid)) ORDER BY 1"
)


async def test_every_table_the_application_role_reads_has_rls_and_a_policy(
    owner: AsyncEngine,
) -> None:
    async with owner.connect() as conn:
        assert list(await conn.scalars(RLS_GAPS)) == []


async def test_hosted_api_roles_lose_every_privilege(owner: AsyncEngine) -> None:
    async with owner.connect() as conn:
        existing = set(
            await conn.scalars(
                text(
                    "SELECT rolname FROM pg_roles "
                    "WHERE rolname IN ('anon', 'authenticated', 'service_role')"
                )
            )
        )
    if existing:
        pytest.skip("a hosted database: its real grants are audited by the test above")
    async with owner.connect() as conn:
        transaction = await conn.begin()
        try:
            for statement in SUPABASE_LIKE_GRANTS:
                await conn.execute(text(statement))
            before = await violations(conn)
            # The audit sees the hole, SECURITY DEFINER functions included...
            assert any("to anon" in v and "phimai_resolve_user" in v for v in before)
            assert any("default privilege" in v for v in before)

            await conn.execute(text(_revoke_sql()))
            assert await violations(conn) == []  # ...and the migration closes it.

            # A table created later by the migration role is not granted to them either.
            await conn.execute(text("CREATE TABLE phimai_privilege_probe (id integer)"))
            for role in sorted(API_ROLES):
                granted = await conn.scalar(
                    text("SELECT has_table_privilege(:role, 'phimai_privilege_probe', 'SELECT')"),
                    {"role": role},
                )
                assert granted is False
        finally:
            await transaction.rollback()  # roles, grants and the probe table all disappear
