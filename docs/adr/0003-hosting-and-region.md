# ADR 0003 — Hosting and data region (partly decided, not provisioned)

- Status: **Database accepted by the owner (2026-12-11): Supabase, Singapore.** Every other item
  below is still proposed. Nothing has been provisioned or paid for.
- Date: 2026-12-06; updated 2026-12-11
- Phase: P00 (record only). Provisioning happens at P12, after the owner approves a budget.

## Owner decisions

- **2026-12-11: production database is Supabase (managed PostgreSQL + pgvector), Singapore
  region.** The owner chose it over AWS RDS, Neon, Google Cloud SQL, self-hosting on a VPS and
  Vietnamese clouds. The comparison was given in chat; RDS was recommended for private
  networking, and the owner preferred Supabase.
  - **Supabase is used as a Postgres database only.** Supabase Auth is not used: sign-in is
    Descope (ADR 0006/0007). The Supabase Data API and other client-facing products are not used.
  - **Prices were not checked.** Plan and cost are confirmed at P12 with the budget.
- Still open: the compute host for API and workers. The proposal is a VPS (AWS Lightsail
  Singapore) running the Compose stack, with the web on Vercel. Redis and the other items below
  are also open.

## Proposal (from handouts.md §1–2)

- Region: Singapore for compute and data (closest major region to Vietnamese users).
- Compute: AWS Lightsail Singapore CPU host(s), Docker Compose, Nginx behind Cloudflare WAF/CDN
  with origin lockdown. Two independent hosts plus an external load balancer for any HA claim. No
  Kubernetes initially; move to ECS/ALB and managed queues only if load warrants it.
- Database: managed PostgreSQL with pgvector (Supabase, Singapore, if available).
- Object storage: private Cloudflare R2 bucket; delivery only through short-lived signed URLs.
- Redis: two separate private instances (cache and broker) with TLS and ACLs.
- GPU: none always-on. Optional NVIDIA NIM or partner inference only, behind the provider gateway.

## Supabase checklist before P12

These were **not verified against current Supabase documentation**. Check each one when
provisioning, and record what you find here.

- **Network:**
  - Turn on SSL enforcement and network (IP) restrictions, so that only the API host can connect.
  - Use the database password only on the server. It never goes to the web or to the browser.
- **Data API:**
  - Disable the Data API (PostgREST), or at least keep our schema out of the exposed schemas.
  - Check Supabase's default grants to `anon`, `authenticated` and `service_role` on new tables
    in `public`. `service_role` bypasses RLS.
  - If those grants apply, migrations must revoke them, or our tables must move to their own
    schema. Add an integration test that lists every role able to read our tables.
- **Roles (ADR 0007):**
  - The migration role (Supabase's `postgres` role) owns the tables and creates `phimai_app`.
  - Create the runtime login role once, by hand, with NOBYPASSRLS and membership in
    `phimai_app` only. `provision_runtime_role` refuses non-local environments by design.
  - Then run the P01 privilege test against the hosted database.
- **Connection pooling:**
  - The transaction-local RLS setting is safe with a transaction-mode pooler.
  - Check whether psycopg's automatic prepared statements work through Supabase's pooler. If
    they do not, disable them (`prepare_threshold=None`) or connect in session mode.
- **Extensions:** confirm which pgvector version is available, and that `CREATE EXTENSION vector`
  in migration 0001 works, or adapt it to Supabase's `extensions` schema.
- **Backups:** confirm daily backups. Point-in-time recovery may be a paid add-on and is needed
  once the credit ledger (P06) holds real money. Run a restore drill (P12).
- **Environments:** use separate Supabase projects for staging and production. Never connect a
  local machine with production credentials.

## Findings and development setup (2026-12-18)

The checklist above was checked against the Supabase documentation, read on 2026-12-18:
connecting-to-postgres, roles, roles-superuser, securing-your-api, using-custom-schemas,
extensions, pgvector, network-restrictions, ssl-enforcement, free-project-pausing and regions.
**Nothing has been tested against a real project yet.** The owner created a project and
connected its GitHub integration; this setup is for a **development** project.

- **Default grants (confirmed in the docs, the main risk):**
  - On existing projects, objects that `postgres` creates in `public` get every privilege
    granted to `anon`, `authenticated` and `service_role`. Functions get EXECUTE.
  - Our SECURITY DEFINER functions (user creation, outbox relay) were only protected by
    `REVOKE ... FROM PUBLIC`, which does not remove grants made to a role by name.
  - Supabase is changing this default to opt-in, but only for new objects; we do not rely on
    the change.
  - **Fix:** migration 0007 revokes everything on our tables, sequences, routines and the
    schema from those roles, and removes the default privileges, per schema and global. It does
    nothing where the roles do not exist.
  - `test_database_privileges.py` audits every grant on our objects. It also proves the
    migration against Supabase-like grants, in a transaction that is rolled back.
  - Alembic runs all migrations in one transaction, so a fresh database never commits our
    objects with those grants.
- **Data API:** it is disabled in the dashboard ("Enable Data API" off). We still do not rely on
  that.
- **Connections:**
  - The direct connection is IPv6 only on Free and Pro.
  - The shared pooler is IPv4. In session mode (port 5432) it supports prepared statements,
    `SET` and `LISTEN`; transaction mode (port 6543) does not support prepared statements.
  - **Decision for development:** the stack and the tools use the session pooler. The user is
    `<role>.<project ref>`, and URLs carry `sslmode=verify-full`, with the CA from the dashboard
    in `PGSSLROOTCERT`.
  - Settings now refuse any non-local database URL without `sslmode=require` or stricter, in
    every environment.
- **Roles:**
  - `postgres` is not a superuser but can create login roles. The docs do not say whether it
    has BYPASSRLS.
  - Our design does not depend on that: the tables are not FORCE RLS, and `postgres` owns them,
    so the SECURITY DEFINER functions see every row as the owner.
  - Login roles for a development project are created by
    `make db-roles-external CONFIRM=<ref>`. It runs as the owner and sends SCRAM verifiers
    computed on the client, so no plaintext password reaches the server, its logs or the SQL
    editor history.
  - The local `provision_runtime_role` still refuses role names of the form `role.<ref>`.
- **Migrations on a hosted database are never implicit.**
  - With `PHIMAI_DB=external`, `make up` only checks that the schema is at head
    (`alembic current --check-heads`); it does not start the local Postgres.
  - `make migrate-external` requires `CONFIRM=<project ref>` matching the URL.
  - `make migrate` and `make downgrade` refuse in this mode.
- **GitHub integration:**
  - The repository has no `supabase/` folder, and migrations are Alembic only. **"Deploy to
    production" should be off**: otherwise Supabase would apply SQL on merge to `main`,
    bypassing review.
  - The integration also gives Supabase read access to the repository.
- **pgvector:**
  - The docs recommend the `extensions` schema, but our migration 0001 creates `vector`
    unqualified, in `public`. That works. Supabase's advisor may warn about it.
  - Whether to move it is decided before P12. The available version is reported by
    `make db-check-external`; the docs state none.
- **Free plan:** it pauses after 7 days with low activity. Singapore is `ap-southeast-1`. The
  docs do not state whether network restrictions and SSL enforcement are available on Free.
- **Runbook:** `docs/runbooks/supabase.md`.

## Verified on the development project (2026-12-18)

The owner approved using this project as the **development** project, and the stack now runs on
it.

- **Region: Tokyo (`ap-northeast-1`), not Singapore.** Supabase created the project there, and a
  project's region cannot be changed.
  - Measured from the owner's machine: about 80 ms per round trip to the Tokyo pooler, against
    about 62 ms to Singapore (TCP handshake). The first connection takes 479 ms (TLS plus pooler
    authentication).
  - This is acceptable for development. **Production must be a separate project in Singapore**
    (P12): a Singapore server querying a Tokyo database would cross regions on every query.
- **Connections:**
  - The pooler host is `aws-0-ap-northeast-1.pooler.supabase.com`, in session mode.
  - The direct host is IPv6 only. The host machine can reach it, but Docker Desktop containers
    cannot ("Network is unreachable"), so the stack uses the pooler.
  - The wrong regional pooler answers `(ENOTFOUND) tenant/user ... not found`.
  - TLS `verify-full` with the dashboard CA ("Supabase Root 2021 CA", valid to 2031) works on
    the pooler and on the direct connection.
- **Versions:** Postgres 17.12; pgvector 0.8.2 (the local image has 0.8.7). Our use, the
  `vector` type and `<=>`, works on both.
- **The `postgres` role** is not a superuser. It has CREATEROLE, BYPASSRLS and REPLICATION. The
  app never logs in as it.
- **Migrations needed a fix.**
  - Migrations 0002 and 0004 re-asserted group-role attributes with `ALTER ROLE ... NOSUPERUSER
    ... NOBYPASSRLS`. A non-superuser may not even name those attributes, so the migrations
    would have failed.
  - They now alter the role only if it pre-existed with elevated attributes. A pre-existing,
    elevated role still fails the migration (fail closed).
  - This was reproduced and verified on a throwaway Postgres with a non-superuser owner and
    Supabase-like grants, before touching the project. Databases already migrated are not
    affected.
  - `db-roles-external` likewise names only LOGIN, NOCREATEDB, NOCREATEROLE and INHERIT when
    updating a role. It refuses a role that has SUPERUSER, REPLICATION or BYPASSRLS.
- **Objects Supabase adds:**
  - `auth.users`: tests must qualify `public.users`.
  - Default privileges for the API roles in the `storage` schema. That schema is not ours; we
    create nothing in it.
  - The `rls_auto_enable()` event trigger (`ensure_rls`). It enables RLS on new tables in
    `public`, which ours already have.
- **After migration 0007:**
  - No Data API role holds any privilege on our tables or functions.
  - Default privileges in `public` name only `postgres`.
  - The privilege audit is clean on the project.
- **Results on the project:**
  - Integration: 96 passed and 2 failed. Both failures were test defects, since fixed (an
    unqualified `users`, and an audit that covered Supabase's own schema and event trigger).
    After the fix, those files passed: 17 passed, 1 skipped (the simulation skips where the API
    roles exist).
  - E2E: 15 passed.
  - The integration suite takes 19 min 42 s against Tokyo, against 30 s locally; E2E takes 61 s
    against 13 s. That is the cost of about 80 ms per round trip.
- **Open:**
  - Rotate the development database password: it was shared outside the password manager.
  - Network restrictions wait for a fixed server IP (P12).

## Supabase RLS auto-enable (2026-12-20)

- Supabase's `rls_auto_enable()` event trigger enables RLS on every table created in `public`.
  Its definition was read on the development project.
- A table that our design leaves to service code would therefore have no visible rows for the
  application role. That covers P06's `billing_daily_costs` and the LangGraph checkpoint
  tables.
- **Fix:** migration 0009 states RLS with an explicit policy for `phimai_app` on those tables.
  `test_every_table_the_application_role_reads_has_rls_and_a_policy` checks the rule
  everywhere.
- The development project is still at migration 0007. Run
  `make migrate-external CONFIRM=<ref>` to apply 0008 and 0009 before using billing or runs
  there.

## Unverified assumptions (release blockers per handouts §1, §18)

- Cloud credit amounts and eligibility; Supabase plan, price and pgvector version.
- Cross-border data transfer and privacy obligations under applicable Vietnamese law for user
  scripts, likeness and voice data processed outside Vietnam.
- R2 jurisdiction and location hints for private assets.
- Legal entity and payment-merchant eligibility (affects SePay/MoMo/VNPAY onboarding).

## Consequence

P00–P11 proceed entirely on the local Compose stack with mocks. Before P12, the owner confirms or
amends this ADR and approves a budget; only then is any infrastructure created.
