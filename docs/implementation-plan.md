# PhimAI implementation plan (P00–P13)

Source of truth for scope and acceptance: handouts.md §17. This plan orders the work by dependency,
names what each phase introduces, and lists the approval gates. Phases are executed **in order, one
at a time, with a handoff report and owner review after each** (owner instruction, 2026-12-05).

## Dependency graph

```mermaid
flowchart LR
  P00[P00 Bootstrap] --> P01[P01 Identity + RLS]
  P01 --> P02[P02 Projects + uploads]
  P01 --> P03[P03 Durable jobs + outbox]
  P02 --> P04[P04 Memory writer + ingestion]
  P03 --> P04
  P04 --> P05[P05 Memory reader + secure cache]
  P03 --> P06[P06 Ledger + quote + budget gateway, mock pay]
  P01 --> P06
  P05 --> P07[P07 Agents + FilmGraph]
  P06 --> P07
  P07 --> P08[P08 SceneGraph + media jobs]
  P02 --> P08
  P08 --> P09[P09 Timeline + FFmpeg + RevisionGraph]
  P00 --> P10a[P10a Studio UI on mock data]
  P10a --> P10
  P09 --> P10[P10b Studio on real API + SSE]
  P06 --> P11{{P11 Real payment adapter}}
  P10 --> P12{{P12 Harden + staging}}
  P11 --> P13{{P13 Release readiness}}
  P12 --> P13
```

Hexagons are owner-approval gates (merchant, spend or deployment). P03 and P06 could in principle
proceed in parallel with P02 after P01, but the handout order is kept to serialize migrations.

## Phases

| Phase | Needs | Introduces (tables and modules) | Acceptance evidence (handouts §17) | External gate or open decision |
|---|---|---|---|---|
| **P00** | — | Monorepo, typed settings, provider ports + mocks, queue topology, health/readiness, baseline migration (pgvector), compose stack, CI | Local stack boots; mock providers; health; README; no secrets | — |
| **P01** | P00 | `users`, `audit_events`; DB roles: migration owner vs runtime role (non-owner, NOBYPASSRLS); transaction-local RLS context; Descope JWT verifier + test identity (blocked in production); Principal, RBAC, ownership | A cannot reach B by ID/vector/cache/SSE/URL; expired or tampered JWT rejected; pooled-connection context reset | Descope project/audience claims to verify against official docs; **tenant model** (personal account vs workspace) to confirm |
| **P02** | P01 | `projects`, `project_versions`, `scripts`, `scenes`, `characters`, `character_states`, `documents`, `assets`; storage port + local S3-compatible or filesystem fake; quarantine/scan pipeline; tombstones | Malformed/oversized/zip-bomb rejected; private access; deletion tombstone stops stale writes | Local object-store emulator choice; malware scanner choice (e.g. ClamAV) |
| **P03** ✅ | P01 | `operations`, `outbox_events`, `job_events` (done, ADR 0010); `production_runs` moves to P07 and `generation_jobs` to P08, where their fields are known; outbox relay; leases/fencing; job state machine (CAS); DLQ; admission 429/503 | Duplicate delivery safe; crash between commit and ack recovers; no inline long HTTP | — |
| **P04** ✅ | P02, P03 | `context_records`, `document_chunks` (pgvector), `index_versions`; MemoryWriter; narrative chunker; embedding cache; atomic index publish | All four write paths persist before chunking; only changed chunks re-embedded; atomic index version; out-of-order publish rejected | Embedding model/dimension (mock until provider approved); Vietnamese tokenization benchmark |
| **P05** ✅ | P04 | MemoryReader; hybrid vector + lexical search with SQL scope filters; HMAC-keyed scoped cache; single-flight; self-hosted BGE-M3 embedder and mandatory reranker (done, ADR 0012) | Scope filters before search; token cap; stale cache rejected; indexing race test | Production isolation and query priority of the embedder (P12); larger Vietnamese golden set |
| **P06** ✅ | P01, P03 | `payment_orders`, `payment_transactions`, `credit_ledger`, `credit_accounts`, `credit_quotes`, `credit_holds`, `credit_reservations`, `usage_records`, `idempotency_keys` (done, ADR 0013); price catalog; quotes and holds; budget gateway; mock IPN and reconciliation | Concurrent holds cannot overspend; duplicate IPN credits once; uncertain costs held | Operation prices at P08 (owner decided packages and caps 2026-12-20); SePay at P11 |
| **P07** ✅ | P05, P06 | `production_runs`, `project_plans`, `quality_reports`, `run_decisions`, `run_events`, LangGraph checkpoint tables (done, ADR 0014); Director/Producer/Verifier schemas and nodes; FilmGraph with approval interrupt | Interrupt/resume across process restart; bounded repair; version pinning | LangGraph 1.3.5 pinned and verified; real language model and moderation need owner approval |
| **P08** | P07, P02 | `asset_dependencies`; SceneGraph; media job lifecycle; provider submit/poll/reconcile; SSRF-safe downloader | Mock 5 scenes; independent fan-out; timeout/reconcile; no duplicate known charges | **Live providers need owner approval** (ElevenLabs credits/rights unconfirmed) |
| **P09** | P08 | `timelines`; FFmpeg sandbox adapter; subtitle/audio mix; RevisionGraph | MP4 probe valid; one-scene edit reuses others; failure keeps prior version | FFmpeg build/licensing in image |
| **P10a** | P00 | All Studio screens and states on a fail-closed mock data source (ADR 0005); design tokens; SSE route; unit tests | Owner visual review; lint/type/unit pass; mock refused outside local/test | Owner-directed reorder 2026-12-09 |
| **P10** (P10b) | P09 (and P06 for payments UI), P10a | Studio UI (Vietnamese), SSE progress, nonce-based CSP, Playwright E2E | Login/create/approve/progress/reload/download/revise E2E | Descope UI flow config |
| **P11** | P06 | Real SePay (default) IPN adapter | Sandbox signatures, amount mismatch, replay, refund/dispute reconciliation | **Merchant approval + verified official docs + owner approval** |
| **P12** | P10 (P11 optional) | Staging infra, observability, load/fault/restore tests, digest pinning | 100 VU test, cross-tenant + fault tests, restore drill; p95/cost/RAM report | **Owner approval for paid infrastructure; ADR 0003 confirmed** |
| **P13** | P11, P12 | Release checklist | Owner sign-off: vendor terms, merchant, legal/privacy, cost benchmark, security review | Legal, privacy and consent reviews |

**Order change (2026-12-09, owner-directed, ADR 0005):** the Studio UI is built first as P10a on mock
data, then P01–P09 proceed as planned. P10b swaps the mock for the real API, Descope login, nonce CSP
and Playwright E2E; P10 acceptance criteria apply to P10b.

## Cross-cutting rules applied in every phase

- Migrations are append-only in the single Alembic history, each with a documented downgrade and
  data-loss impact; the runtime role never owns tables.
- New modules respect ADR 0001; any new dependency edge updates the ADR and `test_architecture.py`.
- Every paid call (LLM, embeddings, QC included) goes through the security gateway with an atomic
  reservation and a durable `operation_id`. Mocks stay the default.
- Each phase updates docs/implementation-status.md with commands run and real results.
