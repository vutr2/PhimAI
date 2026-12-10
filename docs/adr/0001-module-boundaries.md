# ADR 0001 — Module boundaries and dependency rules

- Status: Accepted (implements handouts.md §3; no deviation)
- Date: 2026-12-06
- Phase: P00

## Context

handouts.md §3 prescribes a modular monolith: one installable backend package (`phimai`) shared by
two composition roots (API, worker), one owner per concern, no circular or private cross-module
imports, DB models only in `persistence`, money only in `billing`. Rules that live only in prose
erode, so they need automated enforcement from the first commit.

## Decision

1. `packages/backend/src/phimai/` has exactly the 17 subpackages listed in handouts §3. Unbuilt
   ones contain only an ownership docstring naming their phase.
2. The allowed direct dependencies between subpackages form an acyclic graph, recorded in
   `packages/backend/tests/unit/test_architecture.py` (`ALLOWED_DEPENDENCIES`):

   | Module | May import |
   |---|---|
   | core | — |
   | observability | core |
   | persistence, caching, storage, providers | core, observability |
   | execution, identity | core, observability, persistence |
   | billing | + identity, execution |
   | security (tool/cost gateway) | + identity, persistence, caching, billing, providers |
   | projects | + identity, persistence, storage, execution, caching, security |
   | rag | + providers, caching, persistence, security |
   | memory | + identity, persistence, rag, caching, execution, projects, security |
   | generation | + identity, persistence, providers, storage, caching, execution, billing, security, projects |
   | rendering | + persistence, storage, execution, generation, projects |
   | agents | + memory, security, projects, generation |
   | orchestration | + identity, persistence, execution, agents, memory, generation, rendering, billing, projects, security |

   ("+" means in addition to core and observability.) Consequences: agents reach providers and
   billing only through `security` (the permission/cost gateway); providers are leaf I/O adapters;
   only `billing` owns the ledger.
3. Third-party library ownership (`LIBRARY_OWNERS`): SQLAlchemy/psycopg/pgvector → persistence;
   redis → caching, execution; celery/kombu → execution; langgraph → orchestration; httpx →
   providers, billing, identity, storage; subprocess → rendering, security; fastapi/starlette/
   uvicorn/alembic → composition roots and migrations only; pickle/marshal/shelve → nobody.
4. Composition roots (`apps/api`, `apps/worker`) never import each other. The backend never
   imports either root.
5. Cross-module imports of `_private` names are forbidden.
6. `core.logging` receives its redactor by injection, so `core` stays dependency-free while
   `observability` owns redaction.

## Enforcement

`test_architecture.py` statically parses every import, including `TYPE_CHECKING` blocks, and fails on
any violation, on a new subpackage without an allowlist entry, and on a cycle in the allowlist
itself. It runs in `make test-unit` and in CI.

## Consequences

Adding an edge or a library owner is a reviewed change: update this ADR and the test together.
Some edges are provisional (for example `rendering → generation` for asset lookup) and may be
narrowed once the real interfaces exist (P08/P09).
