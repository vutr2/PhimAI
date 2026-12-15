# PhimAI

Vietnamese web-first SaaS for producing 30–60 second AI short films. **Status: P00 (repository
bootstrap) only — no product features yet.** Everything runs locally with deterministic mock
providers; nothing is deployed and no paid API is called.

Authoritative documents: [handouts.md](handouts.md) (architecture and acceptance),
[Agent.md](Agent.md) (engineering rules), [skills.md](skills.md) (playbooks).
Progress and evidence: [docs/implementation-status.md](docs/implementation-status.md).
Plan: [docs/implementation-plan.md](docs/implementation-plan.md). Decisions: [docs/adr/](docs/adr/).

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.13+
- Node.js 24+ and npm
- Docker with Compose v2 (Docker Desktop on macOS)

## Quick start

```bash
make bootstrap        # create .env with generated local-only secrets, install locked deps
make up               # build images, start Postgres+pgvector, 2x Redis, ClamAV, migrate, API,
                      # worker, outbox relay, web
make ci               # lint + typecheck + unit tests (no services needed)
make test-integration test-e2e   # against the running stack
```

Then open http://localhost:3000 (Vietnamese status page) and http://localhost:8000/docs (API docs,
local only). `make help` lists every target. `make down` stops the stack; `make down-volumes` also
deletes local data.

Host ports are configurable in `.env` (`PHIMAI_HOST_PORT_*`). Postgres and Redis use 55432, 56379
and 56380 to avoid clashing with locally installed services. Every port binds to 127.0.0.1.

## Layout

```text
apps/api/           FastAPI composition root (routes only; no business rules)
apps/worker/        Celery composition root (task registration) and the outbox relay process
apps/web/           Next.js studio (Vietnamese UI)
packages/backend/   phimai: domain modules, one owner per concern (handouts §3)
packages/contracts/ OpenAPI schema + generated TypeScript types (make contracts)
migrations/         single Alembic history
infra/              compose stack and Dockerfiles
tests/e2e/          cross-service smoke tests
docs/               ADRs, implementation plan and status
```

## Safety defaults

- `PHIMAI_PROVIDER_MODE=mock`. Live providers are refused until approved adapters exist; mock mode
  is refused in production. Configuration is validated at startup and fails closed.
- Secrets exist only in the git-ignored `.env`, are generated per machine, and are redacted from logs.
- Cache Redis (`allkeys-lfu`, no persistence) and broker Redis (`noeviction`, AOF) are separate.
- Containers run as non-root with read-only root filesystems and all capabilities dropped.
