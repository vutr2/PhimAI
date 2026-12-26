# Architecture decision records

handouts.md is the architecture authority. ADRs record how it is implemented, assumptions that need
owner confirmation, and any proposed deviation (which requires approval; see Agent.md constraint 1).

| ADR | Title | Status |
|---|---|---|
| [0001](0001-module-boundaries.md) | Module boundaries and dependency rules | Accepted |
| [0002](0002-toolchain-and-local-stack.md) | Toolchain, dependency pinning and local stack | Accepted |
| [0003](0003-hosting-and-region.md) | Hosting and data region | Database accepted (Supabase, Singapore, 2026-12-11); compute and the rest proposed |
| [0004](0004-configuration-and-mock-providers.md) | Fail-closed configuration and mock-first providers | Accepted |
| [0005](0005-ui-first-studio-on-mock-data.md) | UI-first Studio on a fail-closed mock data source (P10a) | Accepted (owner-directed) |
| [0006](0006-descope-web-authentication.md) | Descope sign-in for the web app (P01, web part) | Accepted for development; production prerequisites open |
| [0007](0007-api-authentication-and-rls.md) | API authentication, database roles and RLS (P01, backend part) | Accepted for development; production prerequisites open |
| [0008](0008-web-forwards-session-to-api.md) | Web server forwards the user's session to the API | Accepted for development |
| [0009](0009-object-storage-upload-scanning-and-parsing.md) | Object storage (R2), upload scanning (ClamAV) and sandboxed parsing (P02) | Accepted for development; production prerequisites open |
| [0010](0010-durable-jobs-outbox-relay.md) | Durable jobs, transactional outbox and relay (P03); Semgrep SQL policy | Accepted for development |
| [0011](0011-memory-writer-and-ingestion.md) | Memory writer, chunking, embedding cache and versioned index (P04) | Accepted for development; embedding model decided by the owner (BGE-M3), implemented in 0012 |
| [0012](0012-self-hosted-embedder-retrieval-and-secure-cache.md) | Self-hosted embedder, hybrid retrieval and secure cache (P05) | Accepted for development; rerank always on (owner, 2026-12-16); production isolation and sizing open |
| [0013](0013-credits-payments-and-budget-gateway.md) | Credits, payments, quotes and the budget gateway (P06) | Accepted for development; operation prices wait for P08, SePay for P11 |
| [0014](0014-filmgraph-agents-and-checkpoints.md) | FilmGraph, runtime agents and LangGraph checkpoints (P07) | Accepted for development; real language model and moderation need owner approval |
| [0015](0015-film-pricing-packages-and-gift-credits.md) | Film pricing per second, credit packages with bonus, expiring gift credits | Accepted for development; video cost and grant terms to verify before sales |

Template: Context, Decision, Consequences, Open items. Number sequentially; never rewrite an
accepted ADR's decision. Supersede it with a new ADR instead.
