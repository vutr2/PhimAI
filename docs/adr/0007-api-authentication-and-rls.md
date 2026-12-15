# ADR 0007: API authentication, database roles and row-level security (P01, backend part)

- Status: Accepted for development; production prerequisites listed below
- Date: 2026-12-11
- Phase: P01, backend part. The web part is in ADR 0006.

## Context

P01 acceptance (handouts): "A cannot access B via ID, vector, cache, SSE or URL; expired JWT
rejected". Handouts §security asks for Descope server validation of signature, issuer, expiry and
the applicable audience or project claims. It also asks that the stable subject (not email) is
mapped to a user UUID, and for RLS with a transaction-local identity under non-owner,
non-BYPASSRLS roles, with pooled context reset.

The owner chose one personal account per user, with no workspaces.

So far the backend has a `users` table and nothing private beyond it. Vector, cache, SSE and URL
paths arrive with P02 and later. Each of them must reuse the mechanism defined here.

On 2026-12-11 the installed source of `descope` 2.20.0 for Python was checked.

## Decision

### Token verification

- **Package:** `descope==2.20.0`, pinned exactly in `packages/backend`, through
  `DescopeClientAsync.validate_session`. Only `phimai.identity` may import `descope` or `jwt`;
  `test_architecture.py` enforces this.
- **What the SDK checks:**
  - the signature against the project's published keys (cached 10 min, never used past 1 h stale);
  - `exp` and `nbf` with 5 s leeway;
  - `aud`, when present it must name this project;
  - that the token is a session token (`drn` must be `DS`), so refresh tokens are refused.
- **What PhimAI adds**, because the SDK does not check it: `iss` must equal the project ID or end
  in `/<project ID>`.
- **Further input checks:**
  - `sub` must match `^[A-Za-z0-9_-]{1,128}$`;
  - tokens longer than 8 KB or not shaped like a JWT are refused before parsing.
- **Error mapping:**
  - **401** with `WWW-Authenticate: Bearer`: any token problem. The reason is logged server-side;
    the token is never logged.
  - **403:** the account is disabled.
  - **503:** the signing keys are unreachable, or the Descope project ID is not configured. This
    fails closed without telling the client to throw away a session that may still be valid.
- **Side effects of the version pin:**
  - The SDK requires `httpx<0.29`, so the lock moved httpx from 0.29.0 to 0.28.1.
  - The SDK also reads the `DESCOPE_PUBLIC_KEY` and `DESCOPE_*MANAGEMENT_KEY` environment
    variables if they are present. PhimAI sets neither in any environment.

### Modes

`PHIMAI_AUTH_MODE` takes one of two values.

- **`descope`** is the default. It needs `PHIMAI_DESCOPE_PROJECT_ID`, which production requires at
  startup.
- **`test`** accepts `Bearer test.<subject>` as a deterministic local identity.
  - Settings refuse this mode outside local and test, and the factory checks again.
  - The local compose stack uses `test` mode so that end-to-end tests can sign in as two users.

### Identity mapping

- `users` has one row per (`identity_provider`, `subject`) and stores no email or other personal
  data.
- `users.id` is the tenant key.
- The runtime role cannot insert into `users`. The first sign-in goes through the SECURITY DEFINER
  function `phimai_resolve_user(provider, subject)`:
  - its search path is pinned;
  - it only inserts with ON CONFLICT DO NOTHING, then looks the row up;
  - it writes one `user.created` audit event;
  - it returns NULL for a disabled account;
  - it is safe under concurrency (tested with 8 parallel calls).

### Database roles

| Role | Login | Owns tables | BYPASSRLS | Used by |
|---|---|---|---|---|
| owner (`phimai` locally) | yes | yes | n/a (owner; superuser locally) | Alembic, role provisioning |
| `phimai_app` | no | no | no | group role holding all runtime grants |
| `phimai_runtime` (local) | yes | no | no | API and worker (`PHIMAI_DATABASE_URL`) |

- `PHIMAI_MIGRATION_DATABASE_URL` (the owner) and `PHIMAI_DATABASE_URL` (the runtime role) are
  separate. Settings refuse it when both name the same user.
- Locally, `python -m phimai.persistence.provision_runtime_role` creates or updates the login role
  from the runtime URL. It refuses to run outside local and test.
- Hosted databases get their login role from the owner.
- Every new table must enable RLS and GRANT to `phimai_app` explicitly.

### RLS

- RLS is enabled, but not forced, on every private table. The owner is used only by migrations and
  the narrow definer function, so it bypasses RLS. The runtime role never owns a table.
- Policies compare against `phimai_current_user_id()`, which reads `phimai.user_id`.
- `persistence.rls.user_scope(engine, user_id)` opens one transaction and runs
  `set_config('phimai.user_id', <uuid>, true)`. Because the setting is transaction-local,
  PostgreSQL discards it at COMMIT or ROLLBACK.
- With no scope, policies match nothing. A forged non-UUID value raises an error.
- Grants for the runtime role:
  - `users`: SELECT only, own row only;
  - `audit_events`: SELECT and INSERT, own rows only. It has no UPDATE or DELETE, so the table is
    append-only for the app.
  - It does not have CREATE on schema `public`.

### Roles and permissions

All users are plain users, and each can reach only their own account. There is no admin role in
P01. An admin role arrives together with admin MFA before any operator tooling.

## Consequences

- Downgrading migration 0002 drops `users` and `audit_events` with all their rows. The
  migrations roundtrip test does this to the local database. The `phimai_app` role is
  cluster-wide and survives the downgrade.
- An existing local `.env` needs the three new keys: `PHIMAI_RUNTIME_DB_PASSWORD`,
  `PHIMAI_MIGRATION_DATABASE_URL`, and `PHIMAI_DATABASE_URL` pointing at `phimai_runtime`. On
  2026-12-11 the owner's file was migrated in place; a backup was kept outside the repo.
- Until P10b, the web does not call the API. A real Descope token has therefore not yet travelled
  from the browser to the API; that path is covered only by tests that use locally signed tokens.

## Open items and production prerequisites

- **Hosted database (ADR 0003 is still awaiting the owner):**
  - create the runtime login role with NOBYPASSRLS and membership in `phimai_app` only;
  - confirm that the provider's own default roles do not leak access to `public`.
- **Later phases:**
  - vector, cache, SSE and URL isolation tests for P02 and later;
  - per-job worker scoping in P03 and later.
- **Access:**
  - an admin role and admin MFA;
  - a separate production Descope project (ADR 0006).
