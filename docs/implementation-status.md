# Implementation status

| Phase | Status | Date | Evidence |
|---|---|---|---|
| P00 Bootstrap | **PASS** (local) | 2026-12-06 | Below |
| P10a Studio UI on mock data | **PASS** (local, pending owner visual review) | 2026-12-09 | Below; ADR 0005 |
| P01 Identity + RLS | **PARTIAL**: web sign-in, API auth + RLS, and web→API session connected; vector/cache/SSE/URL isolation waits for those subsystems (P02+) | 2026-12-11 | Below; ADR 0006, 0007, 0008 |
| P02 Projects + secure upload | **PARTIAL**: everything implemented and tested locally with real PostgreSQL and ClamAV; the R2 adapter is untested against R2 until the owner configures the dev bucket | 2026-12-11 | Below; ADR 0009 |
| P03 Durable jobs + outbox | **PASS** (local) | 2026-12-15 | Below; ADR 0010 |
| P10b, P04–P09, P11–P13 | Not started | — | Order changed by owner on 2026-12-09: UI first (ADR 0005) |

The owner deployed the mock web demo (P10a) to Vercel on their own account (2026-12-11, `PHIMAI_ENV=test`, sample data). No backend is deployed; the API runs only in the local compose stack. No paid API or payment provider has been used. All providers
are deterministic mocks.

---

## P03: durable jobs, transactional outbox and worker routing (ADR 0010)

**Acceptance (handouts §17):**

| Criterion | Status | Evidence |
|---|---|---|
| Duplicate delivery safe | **Met** | The same message processed twice at once runs the handler once; late duplicates and forged tenants are skipped; concurrent relays publish each event once (stress test: 5 rounds × 3 relays) |
| Crash recovery | **Met** | Worker dies mid-task → lease expires → reaper re-queues it → the next worker succeeds; the dead worker's late finish is fenced. A relay that crashes after claiming is recovered by the claim lease. A lost broker message is redispatched. Relay down or broker down: work waits in PostgreSQL and completes after restart (e2e) |
| No inline long HTTP | **Met** | The API only writes an operation and an outbox row in the request transaction; it no longer publishes to the broker. With the broker stopped, `DELETE /v1/projects/{id}` still returns 202 and the purge completes after the broker returns (e2e) |

### Implemented files

**Backend (`packages/backend/src/phimai/`):**

- `execution/states.py`: operation states and the legal-transition table (handouts §13).
- `execution/jobs.py`:
  - `JobQueue.enqueue`: in the caller's transaction, dedupe, admission 429/503.
  - `OperationRunner`: claim, fence, finish, durable retry with backoff, dead-letter.
  - `RetryLater`, `PermanentFailure`, `NeedsReview`, `cancel_operation`.
- `execution/relay.py`: `OutboxRelay` (fair batches, publish, fenced acknowledgement, retry,
  dead-letter, reconcile).
- `execution/queues.py`: `lease_seconds_for` (queue time limit + 60 s).
- `persistence/operations.py`: SQL for operations, outbox and job events, plus wrappers for the
  system functions.
- `persistence/database.py`: `DbConnection` alias, `create_system_db_engine`.
- `persistence/provision_runtime_role.py`: also provisions the relay login (member of
  `phimai_system` only; membership in exactly one group).
- `projects/service.py`:
  - Uploads and purges are enqueued in the same transaction as their state change.
  - The new `ProjectPurger` needs no scanner, and storage only when files remain.
- `core/config.py`: `relay_database_url` (must differ from runtime and owner), admission and
  relay settings.
- `core/errors.py`: `RateLimitedError` (429) and `OverloadedError` (503) with
  `retry_after_seconds`.

**API, worker, migration and infra:**

- `apps/api`: `JobQueue` wired with admission limits; the broker publisher removed; `Retry-After`
  header on retryable refusals.
- `apps/worker/tasks/projects.py`: tasks run through `OperationRunner`. Scanner outages are
  durable `RetryLater`, not Celery retries.
- `apps/worker/relay.py`: the relay process (SIGTERM-safe, heartbeat file for the health check).
- `migrations/versions/0004_durable_jobs.py`: the three tables, RLS, the `phimai_system` role and
  the system functions.
- `infra/compose.yaml`: `relay` service; migrate provisions the relay login.
- `.env.example`: relay settings. The owner's `.env` gained the 2 keys with a generated password;
  a backup was kept outside the repo.
- `scripts/with_relay_paused.sh`: `make test-integration` pauses the compose relay.

**Tests:**

- `tests/unit/test_execution_jobs.py` (13 tests).
- `tests/integration/test_durable_jobs.py` (22 tests).
- `tests/e2e/test_durable_pipeline.py` (3 tests).
- P02 tests moved from a recording publisher to the real outbox.

### Commands executed and actual results (2026-12-15, macOS arm64, Docker Desktop)

| Command | Result |
|---|---|
| `make ci` | ruff clean; mypy clean (106 files); Python unit **274 passed, 1 skipped** (Linux-only RLIMIT_AS; covered by e2e in the worker container); web **100 passed** |
| `make up` | 8 services healthy, including `relay`; migrate applied 0004 and provisioned `phimai_runtime` and `phimai_relay` |
| `make test-integration` | **65 passed, 5 skipped** (R2: dev bucket not configured). Repeated 3 times: same result |
| `make test-e2e` | **15 passed** (3 new P03 pipeline tests) |
| `make security` | bandit clean; pip-audit: no known vulnerabilities; npm audit: 0 |
| Semgrep `p/default` (all tracked + new files) | **0 findings** (the P01 commit had 23; see below) |

**Failure found and fixed during verification (not hidden):**

- The full integration run failed once in
  `test_concurrent_relays_publish_each_event_exactly_once`. Run alone, it passed 6 of 6 times.
- Cause: the outbox claim's lease condition was not re-checked at the row-locking query, so two
  relays could claim the same event under READ COMMITTED.
- A new stress test reproduced it 3 of 3 times. After the fix it passed 8 of 8 times, and the
  full suite passed 3 times in a row. Details are in ADR 0010.
- Migration 0004 was edited before any commit or deployment; locally it was downgraded and
  re-applied.

**CI Semgrep failure on the P01 commit (reported by the owner):**

- There were 23 blocking `formatted-sql-query`, `sqlalchemy-execute-raw-query` and
  `avoid-sqlalchemy-text` findings. All were reviewed: each interpolated only code constants, or
  used psycopg's safe composition. None was an injection.
- Fix:
  - `persistence/` SQL is now fully literal, so no suppression was needed.
  - Migrations and role provisioning carry line-level `# nosemgrep: <rule>` with the reason stated
    at the top of each file.
- Semgrep now reports 0 findings locally. CI has not run yet: nothing is pushed.

### Security invariants verified by tests

- The runtime role cannot read the outbox, cannot update it, and cannot call any relay function.
  It can read only an aggregate queue depth.
- The relay role cannot read `projects`, `documents`, `users`, `operations`, `outbox_events` or
  `job_events`, or call the runtime's queue-depth function.
- Bob cannot see, claim or cancel Alice's operation, or read its job events. He cannot attach an
  outbox row to it: refused by FK, or by RLS with a forged owner. A message with a forged tenant is
  skipped.
- Queue messages are built in SQL from operation rows (IDs only). An unroutable or invalid message
  is dead-lettered at once, never retried.
- Admission refuses before anything is written: 429 per user and 503 global, with `Retry-After`;
  internal detail is not in the response. Cleanup is never refused.

### Migration and rollback impact

- Downgrading 0004 drops `operations`, `outbox_events` and `job_events` with their rows (local data
  loss by design) and the system functions. The `phimai_system` role and the relay login stay;
  roles are cluster-wide.
- Upgrading 0004 on a database with P02 data is additive; no existing row changes.

### Performance

Not measured; no latency or throughput claims.

The relay polls every 0.5 s when idle, and reconciles every 15 s (configurable). Leases are the
queue time limit plus 60 s, so a dead worker's job restarts within about 7 minutes on the
`memory_ingestion` queue.

### Not verified, remaining risks

- **GitHub Actions** has not run P03 or the Semgrep fix; nothing has been pushed or committed.
- **Hosted database:** `phimai_system` and the relay login must be created by the owner
  (ADR 0003 checklist). Not tested on Supabase, including the pooler.
- **No `Idempotency-Key`** on mutating routes yet (handouts §16).
- **No HTTP API for operations or SSE** (P10b).
- **No alerting** on dead letters or queue age (P12).
- **Shared database:** integration tests touch the local dev database's pending outbox rows; they
  are recovered by redispatch. A separate test database is a follow-up.

---

## P02: versioned projects and secure upload (ADR 0009)

The owner's request: "P02 with MinIO, ClamAV, 10 MB for scripts and 8 MB for images". MinIO was
replaced by a real R2 dev bucket (owner's choice), because the MinIO image is no longer pullable.

**Acceptance (handouts §20):**

| Criterion | Status |
|---|---|
| Malformed and oversized uploads rejected | **Met** |
| Private access | **Met** in PostgreSQL, the API and signed URLs. R2-side behaviour is unconfirmed until the dev bucket exists |
| Deletion tombstone | **Met** |

The status is PARTIAL only because of the R2 check.

### Implemented files

**Backend (`packages/backend/src/phimai/`):**

- `storage/ports.py`, `storage/s3.py`: the private bucket adapter.
  - Signed PUT that covers type and size; signed GET that forces attachment.
  - Ranged, bounded reads; a fixed key layout.
- `security/upload_policy.py`: types, the owner's limits, magic bytes, filename sanitising.
- `security/clamav.py`: clamd INSTREAM client. Unknown replies count as unavailable, never as
  clean.
- `security/parse_worker.py`, `security/sandbox.py`: the parser for TXT, DOCX, PDF and images,
  running in a child process with resource limits.
- `persistence/projects.py`: SQL for projects, versions (compare-and-set), uploads (claim with
  lease and fencing), assets, documents, purge and audit.
- `persistence/database.py`: `create_task_db_engine` (unpooled, one per task) and the
  `DatabaseEngine` alias.
- `execution/publisher.py`: `CeleryTaskPublisher` (interim: publishes after commit).
- `projects/service.py`: `ProjectService` (API side) and `UploadProcessor` (worker side).
- `core/config.py`: storage and ClamAV settings.
  - All four storage settings are needed, or none.
  - Production requires https storage and ClamAV.

**API, worker and migration:**

- `apps/api/src/phimai_api/routes/projects.py`: 8 routes under `/v1`. They are wired in
  `dependencies.py` (`projects`, publisher closed on shutdown) and `main.py`.
- `apps/worker/src/phimai_worker/tasks/projects.py`:
  - `phimai.memory.process_upload` (queue `memory_ingestion`, bounded scan retries).
  - `phimai.maintenance.purge_project`.
  - Both are registered in `TASK_MODULES`.
- `migrations/versions/0003_projects_uploads.py`:
  - Five tables with composite `(id, owner_id)` foreign keys.
  - Check constraints for sizes and states.
  - RLS and column-level update grants.

**Infra and contracts:**

- `infra/compose.yaml`: `clamav` service (port 127.0.0.1:53310, health check, signature volume).
  The worker waits for it. Storage environment variables are passed through, empty by default.
- `.env.example`: storage keys (empty), ClamAV host and port. The owner's `.env` received the
  same keys, empty; values are never printed.
- `packages/backend/pyproject.toml`: boto3, pypdf, pillow and defusedxml pinned; celery
  added. Root dev dependencies: boto3-stubs[s3], types-defusedxml. `uv.lock` updated.
- `packages/contracts/openapi.json`, `src/schema.d.ts`: regenerated.

**Tests:**

- `test_upload_policy.py`, `test_clamav_client.py` (fake clamd checks the wire framing).
- `test_parser_sandbox.py`: real files, plus bomb, macro, XXE and EXIF cases.
- `test_s3_adapter.py`: offline signing.
- `apps/api/tests/test_projects_routes.py`.
- Worker tests in `test_celery_app.py`.
- `integration/test_projects_uploads.py`, `integration/test_r2_storage.py`, and the shared
  `integration/conftest.py`.
- 3 new e2e tests.
- `test_architecture.py`: `pypdf`, `PIL`, `defusedxml` and `zipfile` belong to security.

### Commands executed and actual results (2026-12-11, macOS arm64)

| Command | Result |
|---|---|
| `make lint` | exit 0 |
| `make typecheck` | exit 0 (mypy strict, 97 files; web tsc) |
| `make test-unit` | Python 259 passed, 1 skipped; web 99 passed |
| `make test-integration` | 43 passed, 5 skipped |
| `make up` | all services healthy, `clamav` included |
| `make test-e2e` | 12 passed |
| `make security` | bandit clean, pip-audit no known vulnerabilities, npm audit 0 |
| `npm run web:build` | OK |
| `make contracts-check` | fails, as expected: the contract differs from the last commit until it is committed. The unit test comparing the code with `openapi.json` passes |

**Skips:**

- 1 unit test: `RLIMIT_AS` cannot be set on macOS. The same check passes inside the Linux worker
  container (e2e `test_worker_sandbox_limits_and_scanner_on_linux`).
- 5 integration tests (`test_r2_storage.py`): "R2 dev bucket not configured".

**Mutation check.** With RLS disabled on `assets` and `uploads`,
`test_rls_blocks_direct_sql_across_users` and `test_envelope_for_other_project_is_ignored` fail.
RLS was restored and verified (`relrowsecurity = t`).

**Problems found and fixed during the phase:**

- **Purge could not delete documents.** Versions still referenced them.
  - Fix: changed the foreign key to `ON DELETE SET NULL (script_document_id)` in 0003.
  - Migration 0003 was rolled back and re-applied locally; it is not deployed anywhere.
- **The API image lacked celery.** The publisher lives in the backend package, so celery is now
  a backend dependency.
- **Unknown parser reasons raised `ValueError`.** They now map to `parse_failed`.
- **Purge now also deletes quarantine leftovers** of unprocessed or cancelled uploads.

### Security invariants verified by tests

- **Isolation between users (IDOR/BOLA).**
  - For another user's project, upload or asset, every service call and HTTP route answers 404.
  - Direct SQL as the runtime role sees 0 rows in all 5 tables.
  - Inserting into another user's project fails, even when the request carries that user's ID.
- **Identity.**
  - Identity comes from the token only. The body cannot name an owner (422).
  - Every route answers 401 without a session.
  - A forged task envelope (another tenant or project) is skipped.
- **Upload checks.**
  - Size and type are enforced at the request, in the signed URL, at `complete`, in the worker
    and by PostgreSQL constraints.
  - Disguised files (a PDF as `.txt`, a PNG as `.jpg`, SVG, an executable) are rejected.
- **Malware.** EICAR is rejected as `malware` by the real ClamAV. The object is deleted and the
  audit event records the signature.
- **Parser attacks** that are rejected or contained:
  - zip bombs, too many entries, macros, XXE/DTD;
  - encrypted PDFs, more than 500 pages;
  - pixel bombs (64 M pixels in a few KB), sides over 8,192 px, truncated images;
  - a timeout.
  - The child cannot write files (EFBIG), and its memory is capped at 1 GiB on Linux.
- **Images.** EXIF, GPS and text chunks are removed by re-encoding.
- **Duplicates, races and retries.**
  - Duplicate messages produce exactly one asset and one version.
  - A stale worker is fenced: its asset is not written and its object is deleted.
  - Version compare-and-set conflicts raise.
  - When the scanner is down, the upload returns to `uploaded` and the retry succeeds.
- **Tombstone.**
  - After deletion, reads, uploads, downloads and repeat deletes answer 404.
  - An upload being processed is cancelled and adds no asset.
  - Purge removes objects and text, and running it again does nothing.
  - Purge does nothing for an active project or another user's project.
- **Signed URLs and key layout.** Signed URLs carry size and type, a 600 s / 300 s expiry and an
  attachment filename with no CR/LF injection. Keys outside the layout are refused.
- **Fail closed.** Without storage settings, uploads answer 503. Without storage or ClamAV, the
  worker refuses to process.

### Migration and rollback impact

- **0003** adds five new tables; nothing existing is altered.
- **Downgrade** drops the five tables and **deletes all project data**. Use it on local or test
  data only.
- **Production** has nothing to migrate yet (no backend is deployed).

### Performance (local, macOS arm64, Docker Desktop; not production figures)

| Step | Measured |
|---|---|
| Parser child for a 200 B text | median 29 ms (process start dominates) |
| Parser child for a 3 MiB text (2.88 M characters) | median 220 ms |
| ClamAV scan, 200 B | median 1 ms |
| ClamAV scan, 10 MiB | median 37 ms, max 160 ms (n = 5) |

PDF and DOCX parse times for large real scripts were not measured.

### Not verified, remaining risks

- **R2 itself.** Not yet checked:
  - the signed `Content-Length` being enforced;
  - unsigned access being refused;
  - the end-to-end upload through the API and worker against R2.
  - Fill `PHIMAI_STORAGE_*` in `.env`, then run `make test-integration`.
- **Network isolation for the parser** is not enforced by the OS (ADR 0009, open item 1).
- **R2 lifecycle rule** for `quarantine/` (owner).
- ~~**No outbox (P03).**~~ Resolved by P03: uploads and purges are queued through the transactional outbox (ADR 0010).
- **No Idempotency-Key** on `POST /v1/projects` or the upload request.
- **Text limit vs file limit.** A 10 MiB `.txt` of Vietnamese (about 8 M characters) exceeds the
  3 M-character cap and is rejected as `too_long`. DOCX and PDF up to 10 MiB normally fit.
- **Web Studio** still uses sample data (P10b connects these routes).
- **ClamAV** needs about 1 GB of RAM, and its first start downloads signatures (a few minutes).

---

## P01 (connection): web forwards the session to the API (ADR 0008)

**Status: done locally.** The owner asked for this.

- The Next.js server sends the user's session token to `GET /v1/me` as a bearer token. The API
  verifies it again and maps it to its user through RLS.
- Settings shows the backend account. If the API refuses the session, the Studio is blocked; this
  is enforced in data access, actions and SSE, not only in the layout.

### Commands executed and actual results (2026-12-11)

| Command | Result |
|---|---|
| `npx vitest run` | 8 files, **99 passed** (9 new `fetchAccount` tests) |
| `make lint`, `make typecheck`, `npm run web:build` | exit 0; the build succeeded |
| `make test-unit` / `make test-integration` | Python 134 passed / 22 passed |
| `make up` (web rebuilt), then `make test-e2e` | **9 passed**. The new test checks that `/cai-dat` shows "Đã kết nối" and a stable account UUID from the API, and that the API token does not appear in the HTML |

**Manual fail-closed check.** The API was restarted with `PHIMAI_AUTH_MODE=descope` while the web
sent the test identity:

- `/cai-dat`, `/studio` and `/credit` returned the blocked view only. A grep for page content and
  the account ID found nothing, apart from the static page title.
- The SSE route returned 401.
- The API was then restored to test mode.

**The first attempt was wrong, and was fixed before acceptance.** It blocked only in the layout.
The settings page content still appeared in the HTML, because Next.js renders the page and sends
its payload even when the layout omits it. The block now lives in `getAuthorizedDataSource()` and
in the SSE route.

**Real Descope key fetch.** `DescopeSessionVerifier` was run against the owner's project with a
token carrying an unknown `kid`. It fetched 1 signing key from Descope and rejected the token with
401, not 503.

### Not verified

- **A real Descope sign-in through to the API:** this needs the owner's sign-in, with the API in
  `descope` mode.
- **Latency of the extra API call:** not measured.

---

## P01 (backend part): API authentication, database roles and RLS (ADR 0007)

**Status: PARTIAL.** The foundation is complete and tested on real Postgres.

The P01 acceptance items "A cannot access B via vector, cache, SSE or URL" cannot be tested yet,
because those subsystems do not exist (P02+). Each must reuse `user_scope` and RLS from here and
add its own A/B test.

"A cannot access B via ID" and "expired JWT rejected" pass.

### Implemented files

- **Identity:** `packages/backend/src/phimai/identity/`, with `principal.py`, `verifier.py`,
  `service.py` and `factory.py`.
- **Persistence:** `packages/backend/src/phimai/persistence/`, with `rls.py`, `users.py` and
  `provision_runtime_role.py`.
- **Core:** `core/config.py` adds `auth_mode`, `descope_project_id` and
  `migration_database_url`; `core/errors.py` adds 401, 403 and the authentication-unavailable 503.
- **API:** `apps/api/src/phimai_api/auth.py` (Bearer dependency) and `routes/me.py`
  (`GET /v1/me`). The 401 response now carries `WWW-Authenticate: Bearer`.
- **Migration:** `migrations/versions/0002_identity_rls.py`.
  - It adds the tables `users` and `audit_events`.
  - It adds the group role `phimai_app`, the function `phimai_current_user_id()`, the SECURITY
    DEFINER function `phimai_resolve_user()` and the RLS policies.
  - `migrations/env.py` now uses the owner URL.
- **Config and infrastructure:**
  - `.env.example`: runtime and owner URLs, `PHIMAI_AUTH_MODE` and `PHIMAI_DESCOPE_PROJECT_ID`.
  - `infra/compose.yaml`: API and worker connect as `phimai_runtime`. The migrate service runs
    as the owner and then provisions the runtime role.
  - `Makefile`: `make migrate` also provisions the role.
  - `.dockerignore`: excludes nested `.env*` files.
- **Contracts:** `packages/contracts/openapi.json` and `src/schema.d.ts` were regenerated.
- **Tests:**
  - unit: `packages/backend/tests/unit/test_identity.py` and `apps/api/tests/test_auth.py`;
  - integration: `packages/backend/tests/integration/test_identity_rls.py`;
  - plus additions to `test_config.py`, `test_architecture.py`, `test_infrastructure.py` and
    `tests/e2e/test_stack_smoke.py`.

### Commands executed and actual results (2026-12-11)

| Command | Result |
|---|---|
| `uv add --package phimai-backend descope==2.20.0` | Added the SDK. httpx went from 0.29.0 to 0.28.1 (the SDK requires <0.29) |
| `make migrate` | Migrated to 0002; `phimai_runtime` provisioned. Postgres reports it with `rolsuper=f`, `rolbypassrls=f`, a member of `phimai_app` only |
| `make lint`, `make typecheck` | exit 0 (ruff, ESLint, mypy strict on 77 files, tsc) |
| `make test-unit` | Python **134 passed** (30 deselected); web **90 passed** |
| `make test-integration` | **22 passed** (16 new in `test_identity_rls.py`) |
| `make up`, then `make test-e2e` | **8 passed**. The first run failed 1 test; the cause is described below |
| `pg_stat_activity` while the stack runs | The API's connection is `phimai_runtime` |

**Mutation checks**, run to prove that the tests detect a regression:

- With RLS disabled on `users`, 5 isolation tests failed. With RLS re-enabled, all 22 passed.
- With `set_config(..., is_local => false)`, the pooled-connection test failed (commit case).
  The code was then restored.

**The first e2e failure:** `/studio` in the local stack returned 307 instead of 200.

- **Cause:** `.dockerignore` did not exclude `apps/web/.env.local`. The Descope project ID was
  therefore baked into the local web image, which switched it to Descope mode.
- **Fix:** exclude `**/.env.*`. After a rebuild, the image contains no env file and no project ID,
  and 8 of 8 tests pass.

### Security invariants verified by tests

- **Tokens:**
  - The API accepts only `Authorization: Bearer`. A missing or bad token gets 401 with
    `WWW-Authenticate`.
  - The token is never echoed in a response.
  - Expired, not-yet-valid, foreign-key, tampered, refresh (`drn=DSR`), wrong-issuer and
    wrong-audience tokens are rejected, as are alg-none, HS256 confusion, a bad `sub` and
    oversized input.
- **Identity:**
  - Identity comes only from the token; a `user_id` query value or an `X-User-Id` header is
    ignored.
  - A disabled account gets 403.
  - Without a project ID, the API returns 503 and health still answers 200.
- **Runtime role:**
  - It is not a superuser, has no BYPASSRLS, CREATEROLE or CREATEDB, and owns no table.
  - It cannot INSERT, UPDATE or DELETE in `users`, cannot UPDATE or DELETE in `audit_events`,
    and cannot CREATE in `public`.
- **RLS:**
  - A sees only A's rows, and a lookup by B's ID returns nothing.
  - With no scope, the runtime role sees 0 rows. A forged non-UUID scope raises an error.
  - A cannot write an audit row for B.
  - A pooled connection carries no identity after commit or after rollback; the test checks that
    the same backend PID is reused.
- **Sign-in:** `phimai_resolve_user` is stable under 8 concurrent calls and writes exactly one
  `user.created` audit event.
- **Configuration:** test identity is refused outside local/test, in settings and again in the
  factory. Production requires a Descope project ID. The runtime and owner database users must
  differ.

### Migration and rollback impact

- Downgrading 0002 drops `users` and `audit_events` with all their rows. `make test-integration`
  does this to the local database through the roundtrip test.
- The `phimai_app` role survives the downgrade, so the runtime role keeps its membership after
  upgrading again; the test checks this.
- No hosted database exists yet.

### Performance

Not measured.

The cost is one `phimai_resolve_user` call per authenticated request (an indexed lookup plus a
no-op insert). Caching that mapping would need a revocation design first.

### Not verified, remaining risks

- **A real Descope token over HTTP to the API.** The web app does not call the API until P10b. The
  real SDK is covered with locally signed keys only; no network key fetch was exercised.
- **Isolation for vector, cache, SSE and URL** (P02+), and **per-job worker scope** (P03+).
- **A hosted runtime role and Supabase role audit:** the owner chose Supabase Singapore (ADR 0003, 2026-12-11). Its checklist runs at P12.
- **Admin role and MFA:** none yet.
- **Existing `.env` files** need the new keys. The owner's file was migrated in place, with a
  backup kept outside the repo.

---

## P01 (web part) — Descope sign-in for the Studio (ADR 0006)

**Status: done for the web part.** The owner asked for the web part first. The backend part
(API verification, roles and RLS) is in the section above.

Owner decisions:

- **Tenant model:** personal account per user.
- **Descope project:** "PhimAI Dev".
- **Flow:** `sign-up-or-in-passwords-or-social`.
- **Token response method:** response body. Cookies need a Descope custom domain.

### Commands executed and actual results (2026-12-11)

| Command | Result |
|---|---|
| `npm install --save-exact @descope/nextjs-sdk@1.0.3 -w @phimai/web` | 0 vulnerabilities reported |
| `npm install --save-dev --save-exact jose@6.2.19 -w @phimai/web` | Dev dependency for test tokens |
| `npx eslint .`, `npx tsc --noEmit` (apps/web) | exit 0, exit 0 |
| `npx vitest run` | 8 files, **90 passed**. `tests/auth.test.ts` has 32 tests |
| `npm run web:build` | Succeeded. The build lists `Proxy (Middleware)` |
| `next start`, local + mock + project ID, then curl | See the list below |
| Headless Chromium on `/dang-nhap` | The owner's flow fetched its config and theme from static.descope.com and rendered its first screen. No CSP violations were logged |

Results of the curl checks against the running server:

- `/`, `/dang-nhap` and `/trang-thai` → 200.
- `/studio`, `/du-an/...?ban=v1`, `/credit` and `/cai-dat` → 307 to `/dang-nhap?tiep=<encoded path>`.
- A forged `DS` cookie → 307.
- The SSE route without a session → 401 JSON.
- A POST to `/studio/tao-moi` without a session → 307.

### Verified by tests

- **Real SDK validation** (`validateSession`) against tokens signed with a local test key, with the
  same verification code as production. The verifier:
  - accepts a valid session token, and the URL form of the issuer;
  - rejects expired tokens, tokens signed with another key, tampered payloads, another project's
    tokens, **a refresh token presented as a session token**, a missing or malformed `sub`, an
    unknown `kid`, garbage, and oversized tokens.
- **Mode selection:**
  - Descope is used in every environment once a project ID is set.
  - The test identity is used only in local/test.
  - A malformed project ID or flow ID fails closed.
- **Open-redirect protection:** absolute URLs, `//host`, backslashes, control characters,
  non-private paths and over-long values are rejected.
- **Access decision:** allow, login redirect or 401.

### Not verified

- **Real sign-in:** a full sign-in with a real account (password, Google, Apple, GitHub) needs the
  owner's accounts.
- **Session lifecycle:** session refresh, sign-out and the 10-minute session expiry were not
  exercised in a real browser session.
- **Vercel:** the deployment was not retested, because the change is not pushed.

### Profile widget on the settings page (2026-12-15)

The owner asked for the Descope User Profile widget (`user-profile-widget`, configured by the owner
in the Descope Widget Editor).

- `/cai-dat` shows it in a "Hồ sơ đăng nhập" panel, in Descope mode only. Test mode shows a
  banner instead. Its logout also clears the app session; an unrecognised session goes to
  `/dang-nhap?tiep=/cai-dat`.
- The widget ID comes from `NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID` (default
  `user-profile-widget`). A malformed ID fails closed (`invalid_widget_id`).
- The visible text "Descope" was removed from the settings page.
- Profile data (name, email, phone, avatar, passkeys) is stored at Descope. PhimAI keeps only the
  stable subject, so profile edits never change the account mapping.

Verified: `tsc`, ESLint, Vitest (**100 passed**, including the new widget-ID tests) and
`next build`. On the built app, `/cai-dat` without a session, or with a forged `DS` cookie, returns
307 to `/dang-nhap?tiep=%2Fcai-dat`.

**Not verified:**
- The widget rendering with a real signed-in session; this needs the owner's sign-in.
- Whether it loads under the CSP. Avatars hosted elsewhere (for example Google profile photos)
  would be blocked by `img-src`; the CSP was deliberately not widened.
- Vietnamese text inside the widget (owner: Localization).

### Known limitations (production blockers, ADR 0006)

- **XSS exposure:** the session token cookie (`DS`) is readable by JavaScript, and the refresh
  token is in localStorage. Production needs a Descope custom domain with HttpOnly cookies.
- **CSP:** still `'unsafe-inline'` scripts, plus `cdn.jsdelivr.net`, which Descope requires. A
  nonce-based CSP is planned for P10b.
- **Flow content:** the flow text is in English, and its privacy and terms links are Descope
  defaults. Edit them in the Descope flow editor.

---

## P10a — Studio UI on a fail-closed mock data source (owner-directed, ADR 0005)

**Acceptance:**

- Every Studio screen and state is implemented in Vietnamese using the direction B tokens.
- Mock data is refused outside local/test.
- Lint, typecheck and unit tests pass.
- The owner reviews the visuals.

handouts §17 P10 acceptance (Descope login, E2E, nonce CSP) belongs to P10b and is **not** claimed here.

### Commands executed and actual results (2026-12-09, macOS arm64)

| Command | Result |
|---|---|
| `make lint` | exit 0 (ruff, eslint) |
| `make typecheck` | exit 0 (mypy, `tsc --noEmit`) |
| `make test-unit` | Python 86 passed, 12 deselected (integration/e2e); vitest 7 files, **58 passed** |
| `npm run web:build` | Succeeded, 19 routes |
| `next start` with `PHIMAI_ENV=local PHIMAI_WEB_DATA_SOURCE=mock`, then curl | All 15 screen URLs → 200. Unknown or malformed project and unknown order → 404. CSP, `X-Frame-Options: DENY`, `Cache-Control: private, no-store` present. The SSE route sends `retry` and `snapshot`; an unknown project → 404 |
| `next start` with `PHIMAI_ENV=production PHIMAI_WEB_DATA_SOURCE=mock`, then curl | The Studio shows "Studio chưa sẵn sàng", with no mock bar, balance or env hint. `/thiet-ke` → 404, the login page has no test-account button, SSE → 404 |
| Headless Chromium screenshots | Desktop 1440 px: studio, create, plan, quote, production, result, revision, credit, settings, landing, design system. Mobile 390 px: studio, quote. Reviewed by eye; issues found and fixed are listed below |
| `make test-e2e` | **Not run**: the Docker daemon was not running. `tests/e2e/test_stack_smoke.py` was updated (status page moved to `/trang-thai`; new Studio smoke test), and passes ruff and py_compile only |

### Implemented (apps/web, 68 TS/TSX/CSS files)

- **Tokens and layout:** `app/globals.css` and `app/layout.tsx`.
  - Fraunces, Inter and IBM Plex Mono, self-hosted with the `vietnamese` subset.
  - Focus ring, skip link and reduced motion.
- **Data layer (`lib/studio/`):**
  - View models, formatters (vi-VN, Asia/Ho_Chi_Minh), sample pricing and revision impact.
  - Labels, routes, limits, and the `StudioDataSource` with fail-closed config.
  - The mock store, with a fake-clock simulation.
- **Components (`components/`):**
  - UI kit, Studio domain components and deterministic poster art.
  - Client islands: navigation, forms, a dialog-based confirm, the quote countdown, SSE hooks, the
    revision editor, payments and consent.
- **Screens:**
  - Landing, login placeholder, projects list, and create (idea or upload).
  - Pre-production live, plan (storyboard, script, cast), quote (shortfall, expired and
    plan-changed states).
  - Production live, plus failed, needs-review and cancelled states.
  - Result with versions, revision with impact and re-quote, delete with typed confirmation.
  - Credit: packages, ledger filters, order with poller, simulated IPN.
  - Settings and consent, the design-system page (local/test only), not-found and error pages.
- **Server actions** in `app/(studio)/actions.ts`: input validation and typed error codes. No
  amount or permission is taken from the client.

### Invariants verified (unit tests on the mock, which encodes the backend contract)

- The mock source is refused unless env ∈ {local, test} and the flag is `mock`. Production with the
  flag still gets `null`.
- **Quotes:** approval needs the exact quote id and plan version. Expired, stale or short-balance
  quotes are rejected. Repeated approval reserves once.
- **Settlement:** charges come from the hold, and the unused remainder is released once.
  - Seed ledger: available 665, held 1,920.
- **Payments:** "I transferred" never credits. A simulated IPN credits once, and a duplicate
  makes no change. Orders expire after 15 minutes.
- **Revisions:** re-quoted on the server. Unaffected scenes are reused.
- **Deletion:** a tombstone, so the project disappears from reads.

### Visual issues found in screenshots and fixed

- **Poster art:** a signed shift (`>>`) on a uint32 hash put the sun outside the frame for 5 of 6
  seeds, and could give negative building heights. Now uses `>>>`, with a regression test.
- **Stepper on mobile:** labels wrapped ("Kế / hoạch"). Items no longer shrink, and the row
  scrolls horizontally.
- **Credit packages:** laid out 3+1. Now 4, 2 or 1 per row depending on width.
- **Idea suggestions:** looked like plain text. Now dashed chips with a full-text `aria-label`.
- **Earlier in the phase:**
  - Unknown project ids returned 200 because loading streamed at the group level. Loading moved
    to `/studio`, so they now return 404.
  - Decimal seconds now use a comma ("2,5 giây").

### Performance

Not measured. No Lighthouse, Web Vitals or bundle-size budget has been recorded yet (P10b/P12).

### Known limitations and follow-ups

- **CSP:** still `'unsafe-inline'` for scripts and styles. Some pages still use inline `style`
  attributes. A nonce CSP comes in P10b.
- **No real authentication:** the Studio uses a mock test identity, and `/dang-nhap` is a
  placeholder. Descope arrives in P01/P10b.
- **Prices:** all values are labelled samples (`2026.12-mau`) until the P06 catalogue.
- **Status codes:** the "unavailable" Studio page returns HTTP 200, not 503. It reveals no data, but
  monitoring should not treat it as healthy (P10b).
- **Colour:** dark mode only. The Make palette pairs primary/error and producer/warning are close in
  hue. Every status has an icon and text, but it has not been tested with users.
- **Accessibility:** keyboard and screen-reader behaviour was reviewed in code only. No axe or
  manual assistive-technology pass has been done (P10b).
- **E2E:** Docker e2e and Playwright were not run.


## P00 — Bootstrap repository and typed contracts; establish module ownership

**Acceptance (handouts §17): local stack boots; mock providers, health and README; no secrets.**

| Criterion | Result | Evidence |
|---|---|---|
| Local stack boots | Met | `make up` → postgres, redis-cache, redis-broker, api, worker, web all `healthy`; `migrate` exited 0 |
| Mock providers | Met | `phimai.providers.mock` (LLM, embedding, image PNG, async video, speech/sound WAV); 9 unit tests; live mode refused |
| Health | Met | `/healthz` liveness, `/readyz` checks Postgres with pgvector + both Redis instances (unit + e2e) |
| README | Met | `README.md` |
| No secrets | Met | gitleaks: no leaks in the 105 files git would track; `.env` git-ignored and generated per machine; generated passwords appear 0 times in stack logs; settings never echo values |

### Commands executed and actual results (2026-12-06, macOS arm64, Docker 29.9.3)

| Command | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | All checks passed / 77 files formatted |
| `uv run mypy --strict` (src, migrations, all tests, root conftest) | Success: no issues in 64 source files |
| `uv run pytest -m "not integration and not e2e"` | **86 passed**, 11 deselected |
| `npm run web:lint` / `web:typecheck` / `web:test` | Clean / clean / **4 passed** |
| `npm run web:build` | Next.js 16.5.0 production build succeeded |
| `make up` | 6 services healthy; migration 0001 applied |
| `make test-integration` | **6 passed** (real Postgres+pgvector, both Redis, migration downgrade/upgrade round trip) |
| `make test-e2e` | **5 passed** (API ready, web renders Vietnamese status from API, worker consumes all 8 queues and processes a routed task, ports bound to 127.0.0.1 only) |
| `bandit` | No issues |
| `pip-audit --strict` (locked runtime deps) | No known vulnerabilities |
| `npm audit --audit-level=high` | 0 vulnerabilities |
| gitleaks `dir` (tracked file set) | No leaks found |
| semgrep `p/default` | 0 findings after pinning Actions by SHA (12 mutable-tag findings found first and fixed) |
| trivy fs (lockfiles, Dockerfiles) | 0 HIGH/CRITICAL vulns or misconfigs |
| trivy image (api, worker, web) | 0 fixable HIGH/CRITICAL after fixes (first run found 6 Debian base-package and 20 npm-bundled `tar` findings; fixed with a security upgrade in the runtime stage and by removing npm from the web runtime image) |
| Fail-closed startup (container without config; production + mock) | Both refuse to start with `ConfigurationError`; secret value not printed |

Failures found and fixed during verification (not hidden):

1. Port 5432 was already used by a local Homebrew PostgreSQL. Host ports were made configurable;
   the defaults moved to 55432/56379/56380. The local Postgres was not touched.
2. A redis-py 8 return-type difference broke one integration assertion; the test now normalizes it.
   The configuration itself was correct.
3. Under `make`, the exported `.env` leaked into unit tests, so 4 fail-closed config tests failed.
   Fixed with a root `conftest.py` that isolates `PHIMAI_*` variables for non-integration tests.

### Implemented

- Root: `CLAUDE.md`, `AGENTS.md`, `README.md`, `Makefile`, `.env.example`, `.gitignore`,
  `.dockerignore`, `pyproject.toml` (uv workspace), `uv.lock`, `package.json`,
  `package-lock.json`, `alembic.ini`, `conftest.py`, `scripts/init_env.py`.
- `packages/backend/src/phimai/`: `core` (settings, errors, IDs, clock, contracts, JSON logging),
  `observability.redaction`, `persistence` (base metadata, engines, DB readiness), `caching.client`,
  `execution` (queue topology and routing, task envelope, broker probe), `providers` (contracts,
  mocks, factory). The other 10 modules hold ownership docstrings only.
- `apps/api`: app factory, request-ID and security-header ASGI middleware, structured errors,
  restricted CORS, `/healthz`, `/readyz`, `/v1/meta`, OpenAPI export.
- `apps/worker`: Celery factory (JSON only, acks late, prefetch 1, fail-closed routing, no result
  backend) and a `phimai.maintenance.heartbeat` task.
- `apps/web`: Next.js Vietnamese status page using generated contract types, security headers,
  `/healthz`.
- `packages/contracts`: `openapi.json` + generated `src/schema.d.ts`.
- `migrations/`: env + `0001` (pgvector extension).
- `infra/`: `compose.yaml`, `docker/python.Dockerfile`, `docker/web.Dockerfile`.
- `.github/workflows/ci.yml`: python, web, contracts, security, stack jobs.
- `docs/`: ADRs 0001–0004, `implementation-plan.md`, this file.

### Security invariants verified

- Settings fail closed; production rejects mock providers, non-TLS Redis, non-SSL Postgres,
  non-https or wildcard CORS, and DEBUG logging. Cache and broker must be separate instances.
- Readiness and error responses never include internal detail (tested with a password embedded in
  an exception). Validation errors never echo input.
- API responses are `Cache-Control: private, no-store` with CSP `default-src 'none'`. Inbound
  request IDs are validated against log injection.
- Queue payload contract carries IDs only; unknown fields and unroutable tasks are rejected.
  Celery accepts JSON only (no pickle).
- Module boundaries are enforced by `test_architecture.py` (allowlist, acyclic graph, library
  ownership, no private cross-module imports, no root-to-root imports).
- Containers: non-root, read-only root filesystem, all capabilities dropped, no-new-privileges.
  Data services bound to localhost only.

Financial invariants: not applicable to P00 (billing starts at P06).

### Performance

Not measured. No latency, throughput, RAM or cost claims are made for P00.

### Known limitations and follow-ups

- **CI workflow is not yet executed on GitHub** (no remote configured). Its steps were run locally
  as listed above, but the workflow file itself is unverified until the first push.
- No git commit has been made. `make contracts-check` (git diff) only becomes meaningful after the
  first commit; until then the unit test `test_committed_openapi_contract_is_current` enforces
  contract freshness.
- Uvicorn access logs are plain text, not the JSON format (P03/P12: uvicorn log config).
- Web CSP still allows `'unsafe-inline'` scripts, which Next.js needs without nonces. Moving to a
  nonce-based CSP is planned for P10.
- `/readyz` names its components. Restrict it to internal networks at Nginx in staging (P12).
- Local Redis passwords are visible in container process arguments. That is acceptable for local
  development only; production uses managed Redis with ACLs and TLS.
- Base and scanner images are pinned by tag, not digest (P12). Redis production licence choice is
  open (ADR 0002).
- Upstream deprecation warnings from FastAPI's TestClient (`httpx` → `httpx2`) and OpenTelemetry
  imports; they do not affect behaviour. Revisit when upstream settles.
- TypeScript resolved to 6.0.3 (TS 7 not adopted). The `fsevents` install script was blocked by
  npm policy; it is an optional macOS file watcher and has no effect.
- The migration round-trip test drops and recreates the extension. Safe only while no tables exist,
  so it will be revised in P01.

### Open decisions needed before or during P01

1. **Tenant model:** one personal tenant per user, or workspaces/teams with members? This affects
   RLS keys and every table from P01 on.
2. Descope project: audience/project-ID claims, session strategy (cookie vs bearer), admin MFA
   setup. Official docs must be verified; no credentials are needed for the mock path.
3. ADR 0003: database decided (Supabase, Singapore, 2026-12-11). Compute host still to confirm before P12.
