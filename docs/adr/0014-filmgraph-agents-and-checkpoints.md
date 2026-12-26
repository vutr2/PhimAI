# ADR 0014: FilmGraph, runtime agents and LangGraph checkpoints (P07)

- Status: Accepted for development. The planning model is the deterministic mock. A real
  language model needs owner approval (provider, terms, cost) and the budget gateway.
- Date: 2026-12-20
- Phase: P07 (handouts §8 and §17; skills S09)

## Context

P07 acceptance (handouts §17):

- the approval interrupt and its resume survive a process restart;
- repair is bounded;
- versions are pinned.

Handouts §8 adds the graph rules:

- one active invocation per run;
- duplicate resume events are safe, and checkpoint replay is safe;
- state holds IDs and small summaries only;
- every model call passes the gateway;
- no synchronous waiting on Celery.

## Decision

### Pinned versions, verified from the installed source

The versions are langgraph 1.3.5, langgraph-checkpoint 4.4.1, langgraph-checkpoint-postgres
3.3.0 and langchain-core 1.9.5 (`uv.lock`). The APIs below were read from the installed
packages, not assumed.

- `interrupt(value)` / `Command(resume=…)`. On resume, the interrupted node **re-executes from
  its start**, so the `approval` and `media` nodes contain nothing but the `interrupt` call.
- `ainvoke(…, durability="sync")`: changes are persisted before the next step starts, so a
  killed worker loses at most the step it was running.
- `aget_state()` → `StateSnapshot.next` / `.interrupts`. The driver uses them to tell four
  cases apart:
  - a fresh run;
  - a crashed segment;
  - a run waiting for approval;
  - a finished run.
- `AsyncPostgresSaver.from_conn_string(conninfo, serde=…)` opens an autocommit connection with
  prepared statements off.
- **Strict deserialization.** `JsonPlusSerializer` is permissive by default: its own docstring
  says any Python callable stored in checkpoint data is imported and executed on load.
  - We construct it with `allowed_msgpack_modules=None`, `allowed_json_modules=None` and
    `pickle_fallback=False`.
  - Verified: the default serializer rebuilds a planted object; the strict one does not.
  - FilmState holds strings and integers only.
- **Checkpoint tables.** `BasePostgresSaver.MIGRATIONS` (10 statements) is copied into Alembic
  migration 0009, and `setup()` is never called at runtime.
  - Its `CREATE INDEX CONCURRENTLY` cannot run inside a transaction. On the new, empty tables a
    plain index is equivalent.
  - All 10 versions are recorded in `checkpoint_migrations`.
  - A unit test fails if the pinned library's migration count changes.

### Graph (`orchestration/graph.py`)

Paths through the graph:

- `validate` → `director` → `verifier`.
- From `verifier`:
  - approved → `persist` → `quote` → `approval`;
  - repair → `director`, with the Verifier's issues as feedback (at most 2 repairs);
  - exhausted → `fail`.
- From `approval`:
  - approve → `producer` → `media`;
  - revise → `revise` → `director`, with the owner's note;
  - cancel → `cancelled`.

**State.** Run, owner and project IDs; counters; the plan version; the quote ID; the last
decision. Plans, reports and memory live in PostgreSQL.

**Idempotent writes:**

- plans by (run, attempt), with a per-project version;
- quality reports by (run, version, stage);
- events by (run, step, attempt, state);
- memory writes reuse identical content;
- charges by (run, call key);
- run status changes are fenced by the run's lease.

**Nodes:**

- **validate:** `BasicContentPolicy` refuses sexual content, and sexual content involving minors
  in particular. This is a placeholder rule set, not a moderation model.
- **persist:**
  - marks the plan verified;
  - writes it to memory as a Director plan approved by the Verifier, with character facts;
  - **charges the preproduction fee once** (owner decision: only delivered results are charged).
- **quote:** a production quote from the plan (scenes and characters, catalog placeholders).
  The run becomes `awaiting_approval`.
- **producer:** turns the plan deterministically into typed media requests, one shot per scene
  with keyframe, video, speech and ambience. Shot dependencies form a DAG, grouped into waves
  that P08 can run in parallel. The plan is written to memory as approved by the owner, and the
  run becomes `producing`.
- **media:** a P08 placeholder that waits, via an interrupt, for media completion events.
- **fail and cancelled:** release whatever the holds have not charged. A failure sets
  `needs_review` (repair exhausted) or `failed` (policy), with a plain Vietnamese note.

### Runtime agents (`agents/`)

- **Typed schemas** mirror the Studio's Plan view model. The schemas check types and bounds; the
  Verifier checks consistency, so a broken plan becomes repairable feedback.
- **Verifier rules:**
  - errors: aspect ratio and target; durations within 15%; consecutive scene numbers; known
    characters; speakers present in their scene; dependencies on earlier scenes only;
  - warnings: an unused character; dialogue too fast for the scene.

  The model's critique is added to the rule results.
- **Agents never import providers.** A `PlanningModel` port has two implementations:
  - `MockPlanningModel`: deterministic Vietnamese plans for local use, CI and tests. It still
    goes through the gate.
  - `LLMPlanningModel`: through `security.models.GatedLanguageModel`. The idea, memory and
    feedback are sent as JSON *data*, and the system prompt says data is never instructions.
    The reply must be JSON matching the schema; it is validated, retried once with the errors,
    then the agent fails. It is tested with a fake provider. Live providers stay refused.

### Runs, decisions and the single invocation (`orchestration/runs.py`)

- **`RunService` (API):**
  - `start_preproduction` creates the run, prices and holds the 40-credit preproduction fee
    (402 if short), and queues the first `phimai.orchestration.advance_run` operation, all in
    one transaction. There is at most one active run per project.
  - `approve` checks that the quote ID, plan version, total and pricing version are the ones the
    owner saw, and that the quote has not expired. The **production hold**, the decision and its
    operation are written in one transaction.
  - `revise`, `cancel` and `requote` (a fresh quote after expiry) follow the same pattern.
  - Every mutation takes an Idempotency-Key, and a run has at most one pending decision.
- **`RunAdvancer` (worker):**
  - Each operation takes the run's **fenced lease** (`production_runs.graph_fence`). If the lease
    is held, the operation retries later, so a run has one graph invocation at a time. The run
    is read again under the lease, so a run that ended meanwhile is never started.
  - **Each decision is its own operation** (subject = decision ID), so a decision that arrives
    while the graph is busy is never lost.
  - A redelivered decision is a no-op.
  - A cancel that arrives before the graph has started ends the run, with nothing planned or
    charged.
  - A decision the graph is no longer waiting for (the run already ended) is voided, and an
    approval's hold is released.
- **Purge:** deleting a project deletes its runs' checkpoints first, because checkpoints are
  keyed by thread, not owner.

### RLS on Supabase (fixed here)

- Supabase's `rls_auto_enable` event trigger turns on RLS for **every new table in `public`**;
  its definition was read on the development project. A table meant to be reachable without a
  per-user policy would then return nothing to the application role.
- That affected P06's `billing_daily_costs`, and would affect the checkpoint tables.
- Migration 0009 states RLS with an explicit service policy for the application role on exactly
  those tables.
- A new test fails if any table the application role can read lacks RLS or a policy. It was
  checked to fail on the P06 state.

### HTTP

| Route | What it does |
|---|---|
| `POST /v1/projects/{id}/preproduction` | Start a run; 202 |
| `GET /v1/runs/{id}` | Steps, plan, issues and quote |
| `POST /v1/runs/{id}/approve`, `/revise`, `/cancel` | The owner's decision; 202 |
| `POST /v1/runs/{id}/quote` | A fresh quote after the shown one expired |

## Consequences

- **P08** replaces the `media` placeholder: SceneGraph jobs per wave on the durable queue, each
  reserving through the budget gateway; completion events resume the graph.
- **P10b** maps `RunDetailOut` onto the Studio's preproduction, plan and quote screens.
- **P09** adds revision quotes and RevisionGraph.
- **Cancel during preproduction:**
  - before the graph starts: the run ends and nothing is charged;
  - while the graph is planning: the cancel takes effect at the approval step. The plan is
    delivered by then, so the fee is charged.
- **Revising a plan is not charged again.** Changing that is an owner decision.

## Open items

- **Real language model:**
  - The provider (for example Claude), its terms and cost need owner approval.
  - Paid calls need a reservation under a hold (the gate refuses them today).
  - Prompts need evaluating on real Vietnamese ideas.
- **A moderation model** to replace `BasicContentPolicy`, before real generation (P08/P13).
- **Unresolved decisions:** a decision the graph could not apply (voided) is logged. An admin
  view is P12.
- **Checkpoint retention:** old checkpoints of finished runs accumulate. Pruning is P12.
- **Supabase:** apply migrations 0008 and 0009 with `make migrate-external`. The privilege and
  RLS audits then run against it.
