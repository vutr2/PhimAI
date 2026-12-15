# ADR 0010: Durable jobs, transactional outbox and relay (P03)

- Status: Accepted for development
- Date: 2026-12-15
- Phase: P03 (handouts §12, §13; skills S04)

## Context

Up to P02, the API committed a change and then published a Celery message. A failed publish lost
the work until the client retried, and retries lived only in the broker. handouts §12–13 require:

- jobs and outbox saved atomically;
- an at-least-once relay;
- consumers deduplicated by operation ID with leases and fencing;
- explicit state transitions, a dead-letter set and reconciliation;
- admission control (429/503 with retry guidance);
- no long work inside HTTP requests.

## Decision

### Tables (migration 0004)

- **`operations`**: one row per unit of background work, owned by a user (RLS, like every
  private table).
  - Status set from handouts §13, enforced by a CHECK constraint and by compare-and-swap UPDATEs.
    `execution/states.py` holds the written transition table.
  - `fence` grows on every claim. Every later write by a worker must match its fence, so a worker
    whose lease expired cannot finish the operation.
  - A partial unique index allows one active (queued or running) operation per owner, task type
    and subject. Repeated requests reuse it.
- **`outbox_events`**: a dispatch request, inserted in the caller's transaction.
  - It has **no payload**. The relay builds the message from the operation row
    (`TaskEnvelope` v1: IDs only), so the runtime role cannot forge message content.
- **`job_events`**: append-only lifecycle history (IDs, statuses, error codes). It is the source
  for SSE replay in P10b.

### Roles

- **Runtime role** (`phimai_app`): operations SELECT/INSERT/UPDATE, own rows only; outbox
  INSERT only, so it cannot read the outbox; job_events SELECT/INSERT.
- **New group role `phimai_system`** (NOLOGIN, NOBYPASSRLS, **no table privileges**). It may only
  EXECUTE these SECURITY DEFINER functions:
  - `phimai_outbox_claim`: a fair batch. Round-robin across owners, `FOR UPDATE SKIP LOCKED`, and
    a claim lease.
  - `phimai_outbox_mark_published` and `phimai_outbox_mark_failed`: fenced on the claim attempt;
    retry with backoff, then dead-letter.
  - `phimai_reap_expired_operations`: crash recovery. Expired leases are re-queued, cancelled, or
    dead-lettered on the last attempt.
  - `phimai_redispatch_stale_operations`: broker loss. Queued work whose dispatch was published
    long ago and never claimed is dispatched again.
  - `phimai_dead_letter_count`: counts only.
- The relay process logs in as `phimai_relay`, a member of `phimai_system` only. Locally, the
  migrate step creates it from `PHIMAI_RELAY_DATABASE_URL`.
- `phimai_queue_depth()` (one number) is executable by the runtime role, for admission control.

### Flow

1. Domain code calls `JobQueue.enqueue(conn, ...)` inside its own `user_scope` transaction.
   - The work exists **if and only if** the domain change commits.
   - Admission control runs first: a per-user active limit (429) and a global queue depth (503),
     both with `Retry-After`. Nothing is written when work is refused.
   - Cleanup (project purge) passes `admission=False` and is never refused.
2. The relay (`python -m phimai_worker.relay`, compose service `relay`):
   - claims due outbox rows, publishes them, and marks them published;
   - every 15 s, reaps expired leases and redispatches stale queued work.
3. The worker task calls `OperationRunner.run(envelope, handler)`:
   - It claims the operation through RLS (the envelope's tenant must own it).
   - It runs the handler, then finishes, retries (a durable new outbox row with backoff) or
     dead-letters, always fenced.
   - Handlers raise `RetryLater`, `PermanentFailure` or `NeedsReview`. An unexpected exception is
     a bounded retry, then `failed`.
4. The API no longer talks to the broker for jobs. It keeps only the readiness probe.

### Delivery semantics

At-least-once: a message may arrive twice, late, or after the work finished. Exactly one claim
wins per attempt. **Handlers must be idempotent**: a crash after the handler commits but before
the operation finishes re-runs it once the lease expires. The P02 handlers are idempotent through
their own claims and tombstones. Leases are the queue's hard time limit plus 60 s.

### Dead-letter set

Operations in `failed` or `needs_review`, plus outbox rows in `dead`. They are kept in PostgreSQL
and counted by the relay. A separate DLQ table would duplicate the operation row. Requeueing them
by hand is an operator action, not built yet.

## Consequences

- Integration tests write outbox rows, so the compose relay is paused while they run
  (`scripts/with_relay_paused.sh`). The tests call the global relay functions, which also
  "publish" foreign pending rows to an in-memory recorder. Those operations stay queued, and the
  reconciler redispatches them after `PHIMAI_RELAY_STALE_DISPATCH_SECONDS`.
- A new secret, the relay DB password, exists. Hosted databases need the `phimai_relay` login
  created by the owner (ADR 0003 checklist).
- Duplicate *redispatch* by two concurrent reconcilers is possible (the NOT EXISTS check runs on
  the statement snapshot). It only produces a duplicate message, which the claim discards.

## Bug found while testing (kept here as a warning)

The first version of `phimai_outbox_claim` checked `claimed_until` only in a CTE, not in the
query that locks the rows. Under READ COMMITTED, PostgreSQL re-checks a row claimed and committed
by another relay only against the locking query's own WHERE clause. Two relays could therefore
publish the same event. `test_concurrent_relays_never_double_claim_under_stress` reproduced it
3 of 3 times. With the condition repeated in the locking query and in the UPDATE, it passed 8 of
8. Any future `SKIP LOCKED` claim must keep its claim condition at the locking query level.

## Static analysis policy (Semgrep)

CI runs Semgrep `p/default` with `--error`. Its formatted-SQL audit rules flag any SQL that is not
a single string literal. That includes f-strings built only from constants, which caused 23
blocking findings on the P01 commit.

- **Runtime code (`persistence/`)** uses only literal SQL, so these rules have nothing to flag.
  Rows map by column name, so a literal column list cannot drift silently.
- **Migrations** (static DDL looping over literal table names) and the psycopg
  `sql.SQL`/`sql.Identifier`/`sql.Literal` composition in role provisioning are suppressed
  **line by line** (`# nosemgrep: <rule>`), with the reason stated at the top of each file. Rules
  are never disabled globally.

## Open items

- `Idempotency-Key` on mutating HTTP routes (handouts §16) is not implemented yet. Duplicate
  "complete upload" calls are already safe through operation dedupe.
- There is no HTTP API for operations or job events yet (P10b: runs and SSE).
- Provider concurrency slots and provider 429 handling belong to P08.
- Alerting on dead-letter counts and queue age is a P12 task; today the relay logs them.
- A separate test database would stop integration tests from touching local dev rows (a
  follow-up).
