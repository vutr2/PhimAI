# Implementation status

| Phase | Status | Date | Evidence |
|---|---|---|---|
| P00 Bootstrap | **PASS** (local) | 2026-12-06 | Below |
| P10a Studio UI on mock data | **PASS** (local, pending owner visual review) | 2026-12-09 | Below; ADR 0005 |
| P01 Identity + RLS | **PARTIAL**: web sign-in, API auth + RLS, and web→API session connected; vector and cache isolation verified in P05 (ADR 0012); SSE/URL isolation waits for those subsystems | 2026-12-11 | Below; ADR 0006, 0007, 0008 |
| P02 Projects + secure upload | **PARTIAL**: everything implemented and tested locally with real PostgreSQL and ClamAV; the R2 adapter is untested against R2 until the owner configures the dev bucket | 2026-12-11 | Below; ADR 0009 |
| P03 Durable jobs + outbox | **PASS** (local) | 2026-12-15 | Below; ADR 0010 |
| P04 Memory writer + ingestion | **PASS** (local); embedding model decided in P05 (BGE-M3, ADR 0012) | 2026-12-15 | Below; ADR 0011 |
| P05 Memory reader + secure cache | **PASS** (local); rerank always on (owner, 2026-12-16); self-hosted BGE-M3 optional (mock stays default); production isolation and sizing open | 2026-12-16 | Below; ADR 0012 |
| P06 Ledger + quote + budget gateway, mock payments | **PASS** (local); operation prices placeholder until P08; SePay at P11 | 2026-12-20 | Below; ADR 0013 |
| P07 FilmGraph: Director, Producer, Verifier | **PASS** (local, mock planning model); a real language model and moderation need owner approval | 2026-12-20 | Below; ADR 0014 |
| Pricing + gift credits (changes P06) | **PASS** (local); video cost and grant terms unverified | 2026-12-26 | Below; ADR 0015 |
| P10b, P08, P09, P11–P13 | Not started | — | Order changed by owner on 2026-12-09: UI first (ADR 0005) |

The owner deployed the mock web demo (P10a) to Vercel on their own account (2026-12-11, `PHIMAI_ENV=test`, sample data). No backend is deployed; the API runs only in the local compose stack. No paid API or payment provider has been used. All providers
are deterministic mocks.

---

## Pricing, packages and gift credits (ADR 0015, changes P06)

**Owner decisions (2026-12-25):**

- ElevenLabs is the real provider.
- The ElevenLabs grant of 30 million credits expires within a year.
- The per-film price was left to engineering.

**Decided (ADR 0015):**

| Item | Decision |
|---|---|
| Production price | 50 credits a second of film (47 without voice), plus the 10% retry reserve held |
| Preproduction | 40 credits |
| Packages | 50,000 / 100,000 / 200,000 / 500,000 VND for 500 / 1,100 / 2,400 / 6,500 credits (+0 / 10 / 20 / 30% bonus, never expires) |
| Daily cap | 7,000 credits a user |
| Gift credits | Expire after 90 days and are spent first; purchased credits never expire |
| Welcome gift | 800 credits once per account; campaign budget 590,000 credits (about 40% of the grant) |

### Implemented files

- `migrations/versions/0010_promo_credits.py`:
  - tables `promo_campaigns` and `promo_grants`;
  - ledger kinds `promo` and `promo_expire`;
  - `phimai_ledger_post` replaced, so a charge spends gift credits first;
  - `phimai_promo_grant`, `phimai_promo_expire_own`, `phimai_schedule_promo_expiry`;
  - the seeded `welcome` campaign.
- `billing/catalog.py`: pricing version `2026.12-v2`, packages with bonus, per-second rates.
- `billing/service.py`: `claim_promo`, `expire_promos`, and gift credits in `Balance`.
- `persistence/billing.py`: promo functions.
- `core/errors.py`: `promo_unavailable`.
- `core/config.py`: daily cap default 7,000.
- `orchestration/graph.py`: `price_plan`, used by the quote node and by requote.
- API:
  - `POST /v1/credits/welcome`;
  - the balance shows `promo` and `promo_expires_at`;
  - packages show `bonus_credits`;
  - new ledger kinds.
- Worker: `phimai.billing.expire_promos`. The relay queues gift expiry even when payments are
  disabled.
- Web mock: the same 4 packages, with "tặng thêm" shown.
- Contracts regenerated.
- Tests:
  - `tests/integration/test_promo_credits.py` (10 tests);
  - catalog unit tests rewritten;
  - billing, run and e2e amounts updated for the new packages.

### Commands executed and actual results (2026-12-26, macOS arm64, local database)

| Command | Result |
|---|---|
| `make lint`, `make typecheck` | clean (174 files); web lint and typecheck clean |
| `make test-unit` | **418 passed, 1 skipped**; web **100 passed** |
| `make test-integration` | **144 passed, 5 skipped** (R2 not configured) |
| `make test-e2e` (rebuilt images) | **18 passed** (two balance assertions updated for the new fields first) |
| Semgrep `p/default` | 2 findings on constant SQL in migration 0010, annotated like the rest of the repository; then **0** |
| bandit, npm audit | clean |
| pip-audit | **1 finding: Pillow 13.0.0, CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), no fixed version yet.** Pillow came in with P02 and is not new. The flaw is a crash in `ImageMath` divide/modulo on a crafted 32-bit TIFF. PhimAI never uses `ImageMath` and opens uploads only as JPEG, PNG or WebP (`Image.open(..., formats=[...])`), so it is not reachable. The audit stays red until Pillow releases a fix or the owner accepts a documented ignore |
| Trivy | not rerun for this change |

### Invariants verified by tests

- **Gifts:**
  - a gift is granted once per account, also under 8 concurrent claims;
  - a campaign budget cannot be overspent: 5 concurrent users against room for 2 gives exactly
    2 grants;
  - a closed or unknown campaign grants nothing;
  - the application role cannot read campaigns or change budgets or gifts.
- **Spending:** a charge spends gift credits first, soonest expiry first.
- **Expiry:**
  - expiry removes only unheld gift credits; the held part waits until its hold closes;
  - purchased credits never expire;
  - the relay queues one expiry per user, and only the system role can.
- **Ledger:** the balance equals the ledger sum after every scenario.

### Migration and rollback impact

- 0010 is additive.
- Its downgrade fails while gift ledger rows exist: the ledger is append-only. Never downgrade a
  database holding real credits.

### Not verified, remaining risks

- **Costs and grant terms:**
  - the video cost per second (read it in the ElevenLabs app);
  - the grant's exact expiry date, its scope (image and video API?), Pro plan and commercial
    use.
- **Abuse:** one gift per Descope account. The budget bounds the loss.
- **Terms of sale:** the 90-day gift expiry must be stated in the terms and in the Studio (P10b).

---

## P07: FilmGraph with Director, Producer and Verifier (ADR 0014)

**Acceptance (handouts §17):**

| Criterion | Status | Evidence |
|---|---|---|
| Approval interrupt/resume across process restart | **Met** | Integration: the run reaches `awaiting_approval`, every object is dropped, and a fresh advancer, checkpointer and graph resume the approval from PostgreSQL (`test_preproduction_waits_for_approval_and_resumes_after_a_restart`). End to end: `docker compose restart worker` between `awaiting_approval` and approve, then the run reaches `producing` with waves, and the balance shows exactly the preproduction fee plus the production hold (`test_a_film_run_waits_for_approval_across_a_worker_restart`). A worker killed mid-segment continues from its last checkpoint (`test_a_crashed_segment_continues_from_its_checkpoint`) |
| Bounded repair | **Met** | A model that always overshoots the duration is repaired at most 2 times, then the run ends `needs_review`: 3 plans, all rejected, the hold released, nothing charged (`test_repair_is_bounded_and_a_failed_plan_is_not_charged`). A model that fixes the plan when given the Verifier's feedback reaches approval on attempt 2 (`test_a_repair_that_works_reaches_approval`) |
| Version pinning | **Met** | langgraph 1.3.5, langgraph-checkpoint 4.4.1, langgraph-checkpoint-postgres 3.3.0 and langchain-core 1.9.5 pinned in `uv.lock`. The checkpoint tables are in Alembic (0009), and a unit test fails if the library's migration count changes. Plans have a per-project version. Approval binds the quote ID, plan version, total and pricing version; a revised plan makes the old quote 409 `quote_changed` (`test_revise_replans_and_requires_the_new_quote`, `test_approval_binds_the_exact_quote_and_one_pending_decision`) |

### Implemented files

**Backend (`packages/backend/src/phimai/`):**

- `agents/schemas.py`: the brief, plan, Verifier report and production plan (typed, bounded).
- `agents/ports.py`: `AgentContext`, `PlanningModel`, `AgentOutputError`.
- `agents/director.py`: retrieves project memory, then drafts or repairs the plan.
- `agents/verifier.py`: consistency rules plus the model's critique.
- `agents/producer.py`: dependency waves and the deterministic production plan.
- `agents/mock.py`: the deterministic Vietnamese planning model (default).
- `agents/llm.py`: a planning model through the gated language model. JSON is validated, then
  retried once; tested with a fake provider only.
- `security/models.py`: `GatedLanguageModel` (gate admission, then the provider).
- `security/content_policy.py`: `BasicContentPolicy` (a placeholder, not a moderation model).
- `orchestration/checkpoints.py`: the strict serializer and `open_checkpointer`.
- `orchestration/graph.py`: FilmGraph (11 nodes, idempotent side effects, `MAX_REPAIRS = 2`).
- `orchestration/runs.py`: `RunService` (API), `RunAdvancer` (worker), `RunPurger`.
- `persistence/runs.py`: literal SQL for runs, plans, reports, decisions, events, leases and
  checkpoint deletion.
- `persistence/billing.py`, `billing/service.py`: `get_quote`, `BillingService.quote` and
  `BillingService.hold`.
- `execution/task_names.py`: `phimai.orchestration.advance_run`.

**Migration, API, worker:**

- `migrations/versions/0009_film_runs.py`:
  - 5 run tables with RLS own-row policies;
  - the LangGraph checkpoint tables;
  - explicit RLS and a service policy for the checkpoint tables and `billing_daily_costs`.
- API: `routes/runs.py` (start, detail, approve, revise, cancel, requote); `dependencies.py`
  and `main.py` wire it.
- Worker: `tasks/orchestration.py`; a project purge deletes its checkpoints first.
- `packages/contracts`: regenerated.
- Dependencies: `langgraph` and `langgraph-checkpoint-postgres` added to `phimai-backend`.

**Tests:**

- `tests/unit/test_agents_units.py`: 14 functions, 24 cases.
- `tests/integration/test_film_runs.py`: 15 tests.
- `tests/integration/test_database_privileges.py`: a new RLS audit for every table the
  application role can read.
- `tests/e2e/test_film_run_api.py`: 1 test, including the worker restart.

### Commands executed and actual results (2026-12-20, macOS arm64, local database)

| Command | Result |
|---|---|
| `make lint`, `make typecheck` | clean (172 files) |
| `make test-unit` | **417 passed, 1 skipped**; web **100 passed** |
| `make test-integration` | **131 passed, 5 skipped** in 3 runs before the cancel fix below; **134 passed, 5 skipped** on the final code (R2 not configured) |
| `make test-e2e` (rebuilt images) | **18 passed**: twice before the cancel fix, once on the final code |
| `make security` (final code) | bandit clean after one fix (an `assert` replaced by an explicit error); pip-audit: no known vulnerabilities, including the new LangGraph packages; npm audit: 0 |
| Semgrep `p/default` | **0 findings** (498 rules, 257 files) before the fix; 0 findings again on the final code (`--error`) |
| Trivy (HIGH and CRITICAL), `phimai-api:local` and `phimai-worker:local`, rebuilt from the final code | clean |
| `make contracts` | regenerated (run routes). `contracts-check` fails only until the new contract files are committed |

**Problems found and fixed during the work:**

- **Unsafe checkpoint deserialization by default.** The library's serializer rebuilds arbitrary
  stored objects; a planted object was rebuilt in a test. We use the strict serializer.
- **Supabase auto-RLS.** On the development project, every new table in `public` gets RLS with
  no policy. That made P06's `billing_daily_costs` invisible to the application role, and would
  have done the same to the checkpoint tables. Fixed in 0009, and a test now audits every table.
  The audit was checked to fail on the P06 state.
- **Worker error handling.** Building the planning model outside the operation runner turned a
  configuration error into an unhandled task failure. It is now built inside the handler (a
  permanent failure).
- **A cancel could be lost.** A cancel accepted while the run was still in preproduction was
  voided if its operation ran before the graph had started. The queued start then planned and
  charged anyway. Also, the run's status was read before the lease, so a run cancelled in
  between could still be started.
  - Fix: the run is read again under the lease. A cancel before the graph starts ends the run
    with the hold released, and a start for an ended run does nothing.
  - Tests: `test_a_cancel_before_the_graph_starts_ends_the_run_without_charge` and
    `test_a_decision_the_graph_no_longer_waits_for_is_voided`.

### Security and financial invariants verified by tests

- **One graph invocation per run:**
  - while one operation holds the lease, another is told to retry later;
  - a writer with a stale fence cannot change the run;
  - a redelivered decision is a no-op;
  - a cancel before the graph starts ends the run without charge, and the queued start does
    nothing;
  - a cancel the graph can no longer apply (the run ended) is voided.
- **Money:**
  - the preproduction fee is held before any planning;
  - it is charged once, when a verified plan is delivered;
  - a refused, failed or cancelled run releases it;
  - the production hold is created in the same transaction as the approval decision;
  - one active run per project, and credit is checked before the run exists.
- **Checkpoints:**
  - they hold IDs, counters and statuses, never plans, ideas or memory text (checked by
    reading the stored checkpoints);
  - deserialization is strict;
  - purging a project deletes them.
- **Agents:**
  - user text is sent as data;
  - every model call passes the gate, and a paid language model call is refused without a
    reservation;
  - the content policy refuses before any planning or charge.
- **Memory:** a verified plan is written as approved by the Verifier, and an owner-approved plan
  as approved by the owner.
- **Isolation:**
  - another user gets not found for viewing, approving, revising, cancelling or requoting a
    run, at the service level;
  - the worker refuses an operation in another user's name;
  - RLS covers all 5 run tables, and the privilege and RLS audits cover the new tables.

### Migration and rollback impact

- 0009 is additive. Its downgrade drops the run and checkpoint tables (local data loss by
  design) and removes the explicit policy on `billing_daily_costs`.
- **Supabase development project:** still at 0007. Apply 0008 and 0009 with
  `make migrate-external CONFIRM=<ref>` before starting the stack in external mode.

### Performance

Not measured. LLM latency and token cost are unknown until a real model is approved.

### Not verified, remaining risks

- **Owner decisions needed:**
  - a real planning model: provider, terms, cost, and evaluation on real Vietnamese ideas;
  - a moderation model to replace the placeholder content policy;
  - whether a plan revision should be charged.
- **Placeholders and missing pieces:**
  - the `media` node (P08);
  - operation prices (P08);
  - the Studio screens (P10b);
  - an admin view of voided decisions and checkpoint pruning (P12).
- **Cancellation:**
  - cancelling while the graph is planning takes effect at the approval step, after the fee is
    charged;
  - cancelling during production is not built yet (P08).
- **Not covered by a test:** releasing an approval's production hold when its decision is
  voided. The release code is shared with the tested paths, but no realistic flow reaches it
  today, because the graph leaves the approval step only through a decision.

---

## P06: credits, payments, quotes and the budget gateway (ADR 0013)

**Owner decisions (2026-12-20):**

- Packages of 50,000, 100,000 and 200,000 VND, at 1 credit = 100 VND.
- Credits never expire.
- Only delivered results are charged. Uncertain costs are held for reconciliation.
- No cash refunds except where the law requires them.
- At most 2,000 credits a day per user.
- The per-film price is set in P08.

**Acceptance (handouts §17):**

| Criterion | Status | Evidence |
|---|---|---|
| Concurrent holds cannot overspend | **Met** | 5 concurrent approvals of 440 credits against 1,000: exactly 2 held, 3 refused with `insufficient_credit`. Available never below 0, and the account equals the ledger sum. The DB enforces `held <= balance`, and the single write function locks the account (`test_concurrent_approvals_cannot_overspend`) |
| Duplicate IPN credits once | **Met** | 8 identical signed callbacks in parallel: all acknowledged, 1 transaction, 1 `topup`, balance 1,000. A second transaction for a paid order is stored as `order_not_payable` without credit. A replay outside 5 minutes, a tampered body or a wrong secret is refused before anything is stored |
| Uncertain costs held | **Met** | `mark_uncertain` keeps the reservation. `close_hold` is refused while anything is reserved or uncertain, with nothing released. After the cost is reconciled and settled, the hold closes and releases exactly the unused remainder (`test_uncertain_costs_keep_the_hold_until_reconciled`) |

### Implemented files

**Backend (`packages/backend/src/phimai/`):**

- `billing/catalog.py`: versioned prices; the owner's packages; placeholder operation rates;
  the 10% retry reserve.
- `billing/payments.py`: the provider port and the signed mock provider (HMAC, 5-minute
  window, 16 KB limit).
- `billing/service.py`: `BillingService`. Orders (idempotent, at most 5 open per user),
  callbacks, reconciliation, refunds, quotes, holds, reservations and settlement.
- `billing/factory.py`: payment mode wiring, shared by the API and the worker.
- `security/budget.py`: `BudgetGateway`. Admits zero-cost calls; reserve, settle, release and
  mark_uncertain for metered calls.
- `persistence/billing.py`: literal SQL.
- `core/config.py`: payment mode (`mock`, `disabled`, `sepay`), mock secret, order and quote
  TTLs, user daily cap, company daily cost cap (default 0, which refuses paid calls), billing
  time zone.
- `core/errors.py`: billing error codes.
- `execution`: the `billing` namespace routes to the maintenance queue.

**Migration, API, worker and web:**

- `migrations/versions/0008_billing.py`: 10 tables, RLS, append-only triggers, and 4 SECURITY
  DEFINER functions.
- API: `routes/payments.py` and `routes/credits.py`. The mock-pay route is local and test only.
- Worker: `tasks/billing.py` (`phimai.billing.reconcile_order`). `relay.py` schedules payment
  checks.
- `packages/contracts`: regenerated (OpenAPI and TypeScript).
- Web mock: same packages as the catalog.
- Configuration: `PHIMAI_PAYMENT_MODE` and `PHIMAI_PAYMENT_MOCK_SECRET` (generated by
  `make env`).

**Tests:**

- `tests/unit/test_billing_units.py` (30 tests).
- `tests/integration/test_billing.py` (19 tests).
- `tests/e2e/test_billing_api.py` (2 tests).
- Integration cleanup sets `phimai.ledger_purge` (owner role) to erase test users' billing rows.

### Commands executed and actual results (2026-12-20, macOS arm64, local database)

| Command | Result |
|---|---|
| `make lint`, `make typecheck` | clean (153 files) |
| `make test-unit` | **393 passed, 1 skipped**; web **100 passed** |
| `make test-integration` (3 runs) | **117 passed, 5 skipped** twice before the open-order cap; **118 passed, 5 skipped** on the final code (R2 not configured) |
| `make test-e2e` | **17 passed** |
| `make security` | bandit clean; pip-audit: no known vulnerabilities; npm audit: 0 |
| Semgrep `p/default` | **0 findings** |
| `make contracts` | regenerated (new payment and credit routes); a second generation is identical. `contracts-check` fails only until the new contract files are committed |
| Live check | An overdue order created through the API was expired by relay → outbox → worker reconciliation in about 6 s |

Problems found and fixed during the work:

- **No production payment mode existed:** mock is forbidden in production and SePay is not
  implemented. Added `disabled` (orders answer 503).
- **Library ownership:** `billing` imported SQLAlchemy for a type. Fixed with the
  `DbConnection` alias, not by changing the rules.
- **Unbounded open orders:** each open order is checked with the provider until it closes, so
  one user could flood reconciliation. Capped at 5 per user (429).

### Security and financial invariants verified by tests

- **The balance always equals the ledger sum.** The runtime role cannot UPDATE or INSERT the
  ledger or the account, cannot UPDATE payment transactions, and cannot delete any of them. The
  owner role cannot rewrite the ledger either (trigger).
- **Prices come from the server only:** the client names a package.
- **Idempotency:** the same key returns the same order, including 6 concurrent requests; reusing
  a key for another package is a 409.
- **Callbacks:**
  - verified before anything is stored;
  - credited once;
  - wrong amount, currency or a second payment: stored without credit;
  - unmatched: stored once;
  - the redirect and mock-pay paths use the same verified code path.
- **Quotes:**
  - approval binds the total, pricing version and expiry; a changed quote gets 409
    `quote_changed`, an expired one 409 `quote_expired`;
  - approving twice holds once;
  - a failure in the caller's transaction holds nothing;
  - the daily cap gives 429 with Retry-After.
- **Reservations:**
  - a reservation per call is idempotent across retries and limited to the hold;
  - settled once, with usage recorded;
  - the company daily cost cap refuses with 503 and frees capacity at settlement.
- **Refunds:** a compensating entry, refused when the credits are held or spent.
- **Isolation:** Bob cannot see Alice's orders, ledger or balance, and cannot pay her order
  through the mock route (404).
- **Scheduling:** only `phimai_system` can queue reconciliation, and each due order is queued
  once.
- **Grants:** the privilege audit (migration 0007's test) covers all new tables and functions.

### Migration and rollback impact

- 0008 is additive.
- Downgrade drops every billing table and function: local data loss by design. Never downgrade
  a database that holds real payments.

### Performance

Not measured beyond the test suite. Each callback and approval is one transaction with row
locks on one order or account. Load tests are P12.

### Not verified, remaining risks

- **Placeholders and missing pieces:** operation prices (until P08); SePay (P11).
- **Not built yet:** an admin review queue for unmatched, mismatched or double payments, and
  for refunds (P12); the "I have transferred" route (P10b); revision quotes (P09).
- **Not exercised yet:** reservations for metered calls have no caller until P08. P07 uses
  quotes and holds for run approval.
- **Before real sales (P13):** VAT and invoices, a published refund policy and terms.

---

## Infrastructure: hosted database support (2026-12-18, ADR 0003)

The owner created a Supabase project, used as Postgres only. The repository can now run against
a hosted **development** database.

- **Runbook:** `docs/runbooks/supabase.md`.
- **Migration 0007:** revokes the privileges that Supabase's documented default grants give
  `anon`, `authenticated` and `service_role`. Without it, anyone holding the anon key could
  have called our SECURITY DEFINER functions through the Data API. It does nothing locally.
- **`test_database_privileges.py`** (2 tests):
  - It audits every grant on our objects.
  - It proves the revocation against Supabase-like grants in a rolled-back transaction. The
    audit detects the hole before the revocation, and none remains after it.
- **`PHIMAI_DB=external` mode** (`infra/compose.external-db.yaml`, Makefile):
  - The local Postgres is not started. Containers and host-side tools use the same hosted URLs,
    over the session pooler with `sslmode=verify-full`.
  - `make up` only checks that the schema is at head.
  - Explicit targets, which require the project ref: `migrate-external CONFIRM=<ref>`,
    `db-roles-external CONFIRM=<ref>` (SCRAM verifiers, no plaintext password) and
    `db-check-external`.
- **Settings:** any non-local database URL must use TLS, in every environment.
- **Run on the real project (2026-12-18).** The owner approved it as the development project.
  It is in Tokyo; production must be a separate Singapore project.
  - `migrate-external` reached revision 0007. `db-roles-external` created both login roles
    (SCRAM).
  - `db-check-external`: all three roles connect over the session pooler with TLS.
  - `make up`: healthy on Supabase.
  - Integration: 96 passed and 2 failed (test defects, fixed). The fixed files then passed:
    17 passed, 1 skipped.
  - E2E: 15 passed.
  - Fixed on the way: migrations 0002 and 0004 failed as a non-superuser. This was reproduced
    on a throwaway Postgres, fixed, and verified there before the real run.
  - Details and measurements: ADR 0003.
- **Verified locally:**
  - unit tests;
  - the privilege tests;
  - the compose rendering of the external mode, with fake values;
  - the `confirm` refusal of a wrong ref;
  - `probe` against the local database;
  - `roles` against the local database: SCRAM verifiers stored, login works, idempotent, test
    roles removed.

---

## P05: memory reader and secure cache (ADR 0012)

**Acceptance (handouts §17):**

| Criterion | Status | Evidence |
|---|---|---|
| Scope filters before search | **Met** | Owner (RLS), project, published status, version window and approval are in the SQL `WHERE` of both the full-text and vector queries, before ranking. Identical queries in Alice's and Bob's projects never return the other's chunks; drafts appear only when asked for and are labelled (`test_scope_filters_apply_before_search_and_identical_queries_never_leak`, `test_drafts_are_excluded_unless_asked_and_always_labelled`) |
| Token cap | **Met** | Default 4,000 tokens, 50 to 32,000 per query; facts are packed first and the bundle reports truncation (`test_token_budget_caps_the_context`, `test_structured_facts_come_first_exactly_and_before_indexing`) |
| Rerank always on (owner decision, 2026-12-16) | **Met** | No setting turns it off; the reranker must use the embedder's backend; production requires the real one. The composed reader always reranks, with the mock and with the real models (live check: hit@1 15 of 16). A rerank failure fails the retrieval and caches nothing (`test_rerank_decides_the_final_order_and_its_failure_is_never_hidden`, `test_rerank_misconfiguration_fails_closed`) |
| Stale cache rejected | **Met** | A new index version is a new key. Forged entries (another user's chunk ids, under the current schema) are re-read through RLS, rejected and deleted. Undecodable bytes and malformed query embeddings are rejected and recomputed. A Redis outage falls back to uncached search |
| Indexing race test | **Met** | Retrieval pinned to version 1 stays consistent while version 2 publishes concurrently; `wait_for_indexed` gives read-your-writes. Five concurrent identical queries compute once (single-flight); a lock holder rechecks the cache; an expired holder cannot release the next lease |

### Implemented files

**Self-hosted models and the embedder service:**

- `infra/models.lock.json`: pinned revisions, with a sha256 for every file.
- `scripts/prepare_models.py` (`make models`): verified install from the Hugging Face cache, or
  with `--download`. Lock entries are validated; pickle formats are refused.
- `apps/embedder/` (new workspace member `phimai-embedder`):
  - `models.py`: model loading, which refuses pickle files and links escaping the model folder.
  - `app.py`: bounded `/v1/embed` and `/v1/rerank`, plus `/healthz` and `/readyz`.
  - 9 tests with fake backends.
- `infra/compose.yaml`: an opt-in `embedder` service (profile), hardened and offline, with
  weights mounted read-only; new backend settings.
- `infra/docker/python.Dockerfile`: an `EXTRAS` build argument.
- Root `pyproject.toml`: the workspace member, and the PyTorch CPU index on Linux.
- `scripts/eval_retrieval.py` (`make eval-retrieval`): the retrieval smoke evaluation.

**Backend (`packages/backend/src/phimai/`):**

- `memory/reader.py`: `MemoryReader`, `RetrievalQuery` (NFC, blank queries refused),
  `ContextBundle.render` (escaped, untrusted-data header) and `wait_for_indexed`.
- `persistence/retrieval.py`: lexical and vector candidates, visible chunks by id, and current
  approved subjects. Literal SQL only.
- `rag/search.py`: query terms, tsquery building, weighted RRF, overlap removal and packing.
- `rag/rerank.py`: `ChunkReranker`, which goes through the gate.
- `caching/secure.py`: `CacheKeyFactory` (HMAC) and `SecureCache` (typed values, `reject`,
  single-flight lock, fail-safe).
- `providers/local.py`: `LocalEmbeddingProvider` and `LocalReranker` (httpx, validated
  responses).
- `providers/contracts.py`: the rerank port. `providers/factory.py`: builders that raise
  `ConfigurationError`.
- `security/gateway.py`: `ZeroCostGate` and the `RERANK` call kind.
- `core/config.py`: embedding and rerank backends, embedder URL and timeout, cache HMAC key, and
  retrieval budget, candidates and TTL. Production requires the real embedder and the key.
- `memory/schemas.py`: the subject-key pattern, shared with the reader.

**Worker, migration, CI and tests:**

- `apps/worker/tasks/memory.py`: `reranker()` and the `memory_reader()` builder.
- `migrations/versions/0006_retrieval.py`: the generated `body_tsv` column (`simple`
  configuration) and a partial GIN index on published chunks.
- Makefile: typecheck now covers `apps/embedder` and `scripts`; new targets `models` and
  `eval-retrieval`; `security` audits every extra.
- CI: the same typecheck scope; bandit on the embedder; pip-audit with all extras; the embedder
  image is built and scanned by Trivy.
- Tests:
  - `tests/unit/test_retrieval_units.py` (21 tests).
  - `tests/integration/test_retrieval.py` (17 tests).
  - `apps/worker/tests/test_memory_reader_wiring.py` (3 tests).
  - New production, rerank and misconfiguration cases in `tests/unit/test_config.py`.

### Commands executed and actual results (2026-12-16, macOS arm64, Docker Desktop)

| Command | Result |
|---|---|
| `make lint`, `make typecheck` | ruff clean; mypy clean (137 files, now including `apps/embedder` and `scripts`); eslint and tsc clean |
| `make test-unit` | **360 passed, 1 skipped** (Linux-only RLIMIT_AS); web **100 passed** |
| `make up`, `make migrate` | 8 services healthy; migration 0006 at head |
| `make test-integration` | 3 runs before the rerank decision: **96 passed, 5 skipped** each time; after it: **97 passed, 5 skipped** (R2 not configured) |
| `make test-e2e` | **15 passed** |
| `make security` | bandit clean (embedder included); pip-audit, all extras including torch and transformers: no known vulnerabilities; npm audit: 0 |
| Semgrep `p/default` on the working tree | **0 findings** |
| gitleaks on all changed and new files (`.env` excluded) | no leaks |
| Trivy fs (HIGH, CRITICAL) | clean |
| Trivy image, fresh builds of api, worker, web and embedder | clean (see below) |
| `make contracts-check` | unchanged |
| `make models` | 16 files verified by sha256 |
| `make eval-retrieval` (4 runs) | identical quality figures each run (table in ADR 0012) |
| Live check with both real models through `memory_reader` | always `lexical, vector, rerank`; hit@1 15 of 16; about 1.5 s per retrieval |

Problems found and fixed during the work (not hidden):

- **Reranker double sigmoid:** scores came out at about 0.5. The `CrossEncoder` in
  sentence-transformers 6.3 already applies a sigmoid; the manual one was removed and the score
  range is now validated.
- **Equal-weight fusion** was worse than vector search alone (hit@3 0.88 against 1.00). Full-text
  search now has weight 0.5.
- **Non-reproducible ranking:** ties were broken by random chunk ids, so the evaluation varied
  between indexing runs. Ties now go to the earlier passage. A test fails without this fix and
  passes with it (checked both ways).
- **Missing recheck after acquiring the single-flight lock** (S07). Added, with a test that fails
  without it (checked).
- **Case-folded cache keys:** "Mai" and "mai" shared a ranking, although their embeddings differ.
  Keys now use the exact NFC text.
- **The forged-entry test** used an old schema version, so it never reached the RLS re-read it
  meant to test. Fixed. That exposed rejected entries being kept and counted twice; rejected
  entries are now deleted (`SecureCache.reject`).
- **No query-embedding cache** (S06). Added, scoped to owner and project. A new index version no
  longer re-embeds the same question.
- **Semgrep** flagged SHA-1 and dynamic `urlopen` in the model installer:
  - SHA-1 was removed; every file is now pinned by sha256.
  - Lock entries are validated before a URL is built, and the single `urlopen` carries a
    justified `nosemgrep`.
- **Trivy** found 3 Debian advisories (util-linux CVE-2026-53613, glibc CVE-2026-136270) in
  stale cached image layers. A build with `--pull --no-cache` picks up the fixed packages, and
  CI builds without a cache.
- **The pip-audit `--strict` gate** would fail on Linux because of `torch==2.15.0+cpu`, which is
  unknown to PyPI. The `+cpu` local label is stripped before auditing; advisories are filed
  against the public release.
- **The new retrieval settings and `build_reranker` were unused.** They are now wired through
  `memory_reader`, which has tests.
- **Indexing calls could exceed the 30 s timeout.** Each indexing batch of up to 64 chunks was
  sent in one call. On CPU, a 24-chunk document alone takes 30.8 s, so long documents would fail
  to index, and queries waited behind them. The client now sends calls of at most 8 texts, which
  has a unit test.

### Security invariants verified by tests

- Scope comes before search and cache:
  - Bob never receives Alice's chunks, even with an identical query.
  - Cache keys include owner, project and version.
  - Cached ids are always re-read through RLS.
- Query embeddings are cached per owner and project, never globally.
- Retrieved text is rendered as escaped data under an "untrusted data, not instructions"
  header. A chunk containing `</item></memory>` and a fake `<item trust=...>` cannot break out.
- Query text cannot inject tsquery syntax (word characters only).
- Cache values are typed JSON:
  - Undecodable, oversized or mismatched entries are deleted and treated as misses.
  - Keys are HMAC digests with no plaintext.
  - Without an HMAC key there is no cache.
- Rerank cannot be turned off, cannot be mismatched with the embedder, and its failure is never
  hidden: retrieval fails and caches nothing.
- The embedder client:
  - refuses redirects;
  - validates the model id, dimension, count, finite values and the score range;
  - maps failures to dependency errors.
- The embedder service:
  - rejects oversized batches and blank or too-long texts;
  - never echoes input;
  - runs offline as non-root on a read-only filesystem.
- Model files are installed only when they match their sha256; pickle formats are never
  installed or loaded.
- No paid call is possible: `ZeroCostGate` admits only the mock and the self-hosted model.

### Migration and rollback impact

- 0006 adds a generated column and a partial GIN index to `document_chunks`. Postgres computes
  the column for existing rows (a table rewrite: fast at today's sizes).
- Downgrading drops the index and the column. Only derived data is lost.
- **Switching the embedding backend** from the mock to BGE-M3 makes existing chunks invisible to
  vector search (it joins on model and dimension) until they are re-indexed. Lexical search
  keeps working. No back-fill job exists yet.

### Performance (local, macOS arm64, Docker Desktop with 4 CPUs and 5.76 GiB; not production figures)

- **Embedder:**
  - ready in about 6 s; image 2.02 GB;
  - RAM: 1.06 GiB idle, 3.54 GiB peak (a batch of 16 long chunks), about 2.1 GiB during the
    evaluation.
- **Embedding latency:**
  - a query: about 75 to 120 ms warm (the first call takes 1.4 s);
  - a chunk of about 490 words: about 1 to 1.3 s on CPU, in background workers; a 24-chunk
    document indexed in 30.8 s.
- **Rerank:** 1.4 to 1.6 s for 16 to 20 documents. Every retrieval reranks.
- **Retrieval during indexing:** 18.2 s and 10.9 s while the 24-chunk document was indexing;
  1.5 and 1.7 s once it had finished. All stayed under the 30 s timeout.
- **Retrieval smoke evaluation** (16 Vietnamese scenes, 16 questions):

  | Method | hit@1 | hit@3 | MRR |
  |---|---|---|---|
  | Lexical | 0.62 | 0.75 | 0.70 |
  | Vector | 0.88 | 1.00 | 0.94 |
  | Hybrid | 0.88 | 0.94 | 0.92 |
  | Hybrid + rerank | 0.94 | 1.00 | 0.97 |

  The hybrid p50 was 78 to 83 ms; with rerank, about 1.4 to 1.7 s. Small hand-written set:
  smoke only.
- **Cache:** a hit costs one RLS re-read of the cached ids instead of an embedding call and two
  searches. Hit rate, RAM and cost avoided in real use are **not measured** (no traffic yet).

### Not verified, remaining risks

- **Production isolation of the embedder:** it has no authentication and must sit on a private
  network only (P12). Server sizing: about 2 to 3.5 GB more RAM.
- **Retrieval behind indexing:** with one inference slot, a retrieval can wait 10 to 18 s while a
  long document is indexing. A query-priority lane or a second embedder instance is proposed
  for P12. If the embedder is down, retrieval fails, and the agent task retries rather than
  proceeding on unranked context.
- **Retrieval quality on real scripts:** only a 16-question smoke set exists, and the fusion
  weights are tuned on it. Diacritic-free queries do not match lexically (`simple`
  configuration).
- **Re-embed or back-fill** on a model change; **HNSW** for large projects; **cache metrics**
  export; **retention** of old index versions: all open, in ADR 0012.
- **Local resources:** Docker Desktop at 5.76 GiB cannot run the embedder, ClamAV and the full
  stack together. ClamAV and web were stopped during the evaluation and restarted afterwards.
  About 8 GB is recommended.
- **Shared database:** as in P03 and P04, integration tests and the evaluation use the local dev
  database. The evaluation deletes its throwaway user and project.

---

## P04: memory writer and ingestion (ADR 0011)

**Acceptance (handouts §17):**

| Criterion | Status | Evidence |
|---|---|---|
| Director/Producer/Verifier/user writes persist before chunking | **Met** | All 9 write kinds persist canonical text and facts, readable at once with status `pending`, and queue indexing in the same transaction; no chunk exists before indexing (`test_every_write_path_persists_before_indexing`). Uploaded scripts are queued with their document in P02's promotion transaction |
| Changed chunks only | **Met** | Editing one of 6 scenes embeds exactly 1 chunk; an identical write and a duplicate job make no provider call; a retry after a partial failure embeds only the missing batch (36 of 100) |
| Index version atomic | **Met** | Chunks become visible only at publish (version v+1) in one transaction; a failure in the second embedding batch publishes nothing; old versions stay queryable when pinned; an older record cannot publish over a newer one; a draft never retires approved canon |

### Implemented files

**Backend (`packages/backend/src/phimai/`):**

- `core/text.py`: canonical normalization, shared with the upload parser (no duplicate logic).
- `memory/schemas.py`: typed writes, kinds, and the trust/approval policy.
- `memory/writer.py`: `MemoryWriter` (write, `record_document`, read-your-writes, index version).
- `memory/indexer.py`: `ContextIndexer` (fenced stage and publish) and `MemoryPurger`.
- `rag/chunker.py`: narrative chunker with Vietnamese and English headings and exact offsets.
- `rag/tokens.py`: token heuristic.
- `rag/embedding.py`: `ChunkEmbedder`, validated and batched.
- `security/gateway.py`: provider call gate; `MockOnlyGate` until P06 (renamed `ZeroCostGate`
  in P05, admitting the self-hosted model too).
- `persistence/memory.py`: literal SQL only.
- `persistence/operations.py`: `lease_held`.
- `execution/task_names.py`: cross-module task names.
- `projects/service.py`: promotion queues memory ingestion.
- `core/config.py`: embedding and chunk settings.

**Worker, migration and tests:**

- `apps/worker/tasks/memory.py`: `ingest_document` and `index_context` through
  `OperationRunner`. The purge task removes memory first.
- `migrations/versions/0005_memory_context.py`: five tables, RLS and grants; no f-strings.
- Tests:
  - `tests/unit/test_memory_units.py` (40 tests).
  - `tests/integration/test_memory.py` (14 tests).
  - A P02 hook test, and one P02 assertion narrowed to its own task type.

### Commands executed and actual results (2026-12-15, macOS arm64)

| Command | Result |
|---|---|
| ruff, `ruff format --check`, mypy | clean (120 files) |
| `pytest` unit | **314 passed, 1 skipped** (Linux-only RLIMIT_AS, covered by e2e) |
| `make up` | 8 services healthy; migration 0005 at head; worker registered `phimai.memory.ingest_document` and `index_context` |
| `make test-integration` | **80 passed, 5 skipped** (R2 not configured) |
| `make test-e2e` | **15 passed** |
| `make security` | bandit clean; pip-audit: no known vulnerabilities; npm audit: 0 |
| Semgrep `p/default` (tracked + new files) | **0 findings** |

Problems found and fixed during the work (not hidden):

- **Architecture test:** `memory` imported `providers` directly (ADR 0001 violation). Fixed by
  routing embeddings through `rag.ChunkEmbedder`, not by changing the rules.
- **Heading detection:** prose such as "Nội dung…" and "Chương cuối…" was detected as headings.
  The regex now requires slug-line separators and whole-word numbers. Unit tests cover both forms.
- **P02 assertion:** one test counted all outbox rows. Promotion now adds a memory ingestion job
  by design, so the test counts its own task type.

### Security invariants verified by tests

- Bob cannot read Alice's records, chunks, index version or cache entries, cannot write into her
  project, and cannot stage chunks in it (RLS).
- Identical text in Bob's project is embedded for Bob: there is no cross-user cache.
- A worker that lost its lease (fence moved) can neither stage nor publish.
- A project deleted while indexing publishes nothing; the purge removes records, chunks,
  embeddings and versions, and refuses an active project.
- Writes containing credentials or signed URLs are refused. Agents cannot claim the owner's
  approval. Repair notes are never canon. The `script` subject is reserved for uploads.
- No paid embedding call is possible: the gate admits only the mock provider until P06.

### Migration and rollback impact

- Downgrading 0005 drops the five memory tables with their rows (local data loss by design).
- Upgrading is additive. Existing P02 documents are not back-filled into memory: only scripts
  promoted after this change are ingested.

### Performance (local, macOS arm64; not production figures)

Chunker throughput:

| Input | Chunks | Time |
|---|---|---|
| 3 M characters of short scenes | 12,759 | 0.07 s |
| 3 M characters of paragraphs, no headings | 3,464 | 0.08 s |
| 1 M characters as one paragraph (sentence splitting) | 719 | 0.13 s |

- The largest chunk was 599 estimated tokens, under the 800 maximum.
- The heuristic gives 1.60 tokens per Vietnamese word.
- Embedding and retrieval quality: **not measured**; the model is not chosen.

### Not verified, remaining risks

- **Embedding model:** a real Vietnamese tokenizer and retrieval benchmark wait for the model
  choice; this is an owner decision with vendor terms.
- **Uploaded scripts end to end in the stack** need R2. The flow is covered by integration
  tests with real PostgreSQL.
- **Retention:** retired chunk versions accumulate; cleanup is a P05/P12 item.
- **Back-fill:** P02 documents stored before this change are not in memory.
- **Shared database:** as in P03, integration tests use the local dev database.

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
