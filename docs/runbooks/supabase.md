# Runbook: run the stack on a Supabase development project

Decision: ADR 0003, which uses Supabase as **PostgreSQL only**. Sign-in stays on Descope, files
on R2, and our migrations stay on Alembic. The Data API, Auth, Storage and Supabase migrations
are not used.

This runbook is for a **development** project. Production is provisioned at P12, with its own
project and checklist. Never put production credentials on a development machine.

## 1. Supabase dashboard (owner)

1. **Create the project.**
   - Region: **Southeast Asia (Singapore)**. The region cannot be changed later, so check it in
     the Connect dialog: the pooler host names the region.
   - The current development project is in Tokyo (`ap-northeast-1`); see ADR 0003.
   - The Free plan pauses a project after 7 days with low activity.
2. **Turn off the Data API:** Data API → **Enable Data API** off. If there is an option to
   expose new tables automatically, turn that off too.
3. **Enforce SSL:** Database Settings → SSL Configuration → **Enforce SSL on incoming
   connections**.
4. **Save the CA certificate.** In the same SSL Configuration section, download the certificate
   and save it as `infra/.data/supabase/ca.crt`. That folder is git-ignored.
5. **Turn off automatic production deploys.** If the GitHub integration is connected, turn off
   **Deploy to production**: the repository has no `supabase/` folder, and migrations run only
   through Alembic.
6. **Copy the Session pooler string.** Click **Connect**, choose **Session pooler**, and copy
   the host, which looks like `aws-…-ap-southeast-1.pooler.supabase.com`.
   - Port 5432 and IPv4: it works from Docker Desktop.
   - It supports prepared statements, so psycopg needs no change.
   - Do not use transaction mode (port 6543): it does not support prepared statements.
7. **Note the project ref** (Project Settings → General) and the **database password**. Keep the
   password in a password manager.
   - Use letters and digits only, because make and compose treat `$` and `#` specially.
   - If the password has other characters, reset it in Database Settings.

Do not copy the `anon` or `service_role` keys anywhere: we do not use them.

## 2. Passwords for our two login roles

Generate two passwords on your machine and keep them in the password manager:

```bash
python3 -c "import secrets; print(secrets.token_hex(24))"   # runtime (API, worker)
python3 -c "import secrets; print(secrets.token_hex(24))"   # relay
```

## 3. `.env` (git-ignored)

Add this block, from the commented example in `.env.example`. The local values above it stay as
they are, so switching back is one line.

```bash
PHIMAI_DB=external
PHIMAI_EXTERNAL_MIGRATION_DATABASE_URL=postgresql+psycopg://postgres.<ref>:<db-password>@<pooler-host>:5432/postgres?sslmode=verify-full
PHIMAI_EXTERNAL_DATABASE_URL=postgresql+psycopg://phimai_runtime.<ref>:<runtime-password>@<pooler-host>:5432/postgres?sslmode=verify-full
PHIMAI_EXTERNAL_RELAY_DATABASE_URL=postgresql+psycopg://phimai_relay.<ref>:<relay-password>@<pooler-host>:5432/postgres?sslmode=verify-full
```

- On the shared pooler, the user is `<role>.<project ref>`.
- Settings refuse any non-local database URL without `sslmode=require` or stricter. Use
  `verify-full`: libpq checks the certificate against `infra/.data/supabase/ca.crt` (the
  Makefile and compose set `PGSSLROOTCERT`).

## 4. Migrate, create the roles, check

```bash
make migrate-external CONFIRM=<ref>    # Alembic upgrade head, as postgres
make db-roles-external CONFIRM=<ref>   # phimai_runtime and phimai_relay
make db-check-external                 # all three roles must connect; both login roles "OK"
```

**`migrate-external`:**

- It refuses unless `CONFIRM` is the project ref of the migration URL.
- It runs every migration in one transaction. Migration 0007 revokes everything that
  Supabase's default privileges give `anon`, `authenticated` and `service_role`.

**`db-roles-external`:**

- It creates or updates the two login roles with the same attributes as locally: LOGIN, no
  elevated attribute, member of exactly one group (ADR 0007).
- It sends a SCRAM verifier computed on your machine. The plaintext password never reaches
  Supabase, its logs or the SQL editor history.
- If you prefer the SQL editor, run the statements below, and then set each password with
  psql's `\password <role>`. That command also sends a verifier, not the plaintext password.

```sql
CREATE ROLE phimai_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT;
GRANT phimai_app TO phimai_runtime;
CREATE ROLE phimai_relay WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT;
GRANT phimai_system TO phimai_relay;
```

## 5. Run the stack and the tests

```bash
make up                  # the local postgres is not started; migrate only checks the schema head
make test-integration    # writes throwaway users and projects to the project, then deletes them
make test-e2e
```

- `test_database_privileges.py` audits every grant on our tables and functions in the hosted
  database: only the owner and our group roles may hold privileges.
- Report the Postgres and pgvector versions printed by `make db-check-external`, so they can be
  recorded in ADR 0003.

## Switching back to the local database

Set `PHIMAI_DB=local` in `.env` (or comment the line), then run `make up`. `make migrate` and
`make downgrade` refuse to run while `PHIMAI_DB=external`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `root certificate file ... does not exist` | `infra/.data/supabase/ca.crt` is missing or misnamed |
| `password authentication failed for user "phimai_runtime"` | `make db-roles-external` not run yet, or the password in `.env` differs |
| `migrate` service exits 1 on `make up` | The schema is not at head: run `make migrate-external CONFIRM=<ref>` |
| `max clients reached` or pool timeouts | Pooler connection limit of the plan. Lower `PHIMAI_DB_POOL_SIZE` (default 5) and retry |
| `a non-local database URL must set sslmode` | Add `?sslmode=verify-full` to the URL |
| `(ENOTFOUND) tenant/user postgres.<ref> not found` | Wrong pooler host or region: copy the host from Connect → Session pooler |
| `Network is unreachable` from a container | The direct host is IPv6 only and Docker Desktop has no IPv6: use the session pooler |
| `env: Input should be 'local', 'test', ...` | `PHIMAI_ENV` was changed by mistake. Keep `PHIMAI_ENV=local`; the switch is `PHIMAI_DB=external` |
| `permission denied to alter role` | A role pre-existed with SUPERUSER, REPLICATION or BYPASSRLS; only a superuser can fix it |
| Values cut off at `#` or broken at `$` | Use a password with letters and digits only |
