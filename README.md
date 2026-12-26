# PhimAI

Vietnamese web-first SaaS for producing 30–60 second AI short films. **Status: local development,
phases P00–P07 and the mock Studio UI (P10a); see the status file.** Everything runs locally with
deterministic mock providers by default; no backend is deployed and no paid API is called.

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

## Hosted database (optional, ADR 0003)

To run against a Supabase development project (Postgres only) instead of the local container,
follow [docs/runbooks/supabase.md](docs/runbooks/supabase.md): `PHIMAI_DB=external` in `.env`,
then `make migrate-external CONFIRM=<ref>`, `make db-roles-external CONFIRM=<ref>`,
`make db-check-external` and `make up`.

## Credits and payments (ADR 0013)

Top-ups use a signed **mock** payment provider locally (`PHIMAI_PAYMENT_MODE=mock`; refused in
production). Packages: 50,000 / 100,000 / 200,000 VND for 500 / 1,000 / 2,000 credits. To try one
with the test identity: create an order with `POST /v1/payments/orders` (an `Idempotency-Key`
header is required), then `POST /v1/payments/mock/orders/{id}/pay` and `GET /v1/credits/balance`.
Real payments (SePay) arrive in P11 with merchant approval.

## Self-hosted embeddings (optional, ADR 0012)

The default embedder and reranker are deterministic mocks. Rerank is always on; it must use
the same backend as the embedder. To use the pinned BGE-M3 and its reranker locally:

```bash
make models           # verify (sha256) and install the pinned files from the Hugging Face cache;
                      # add --download via `uv run python scripts/prepare_models.py --download`
# in .env: uncomment the embedder block (COMPOSE_PROFILES=embedder, PHIMAI_EMBEDDING_BACKEND=local, ...)
make up               # also starts the embedder (about 1 to 3.5 GB of RAM)
make eval-retrieval   # Vietnamese retrieval smoke evaluation against the running embedder
```

Switching the embedding model requires re-indexing existing projects (no back-fill job yet). Give
Docker Desktop about 8 GB of memory to run the embedder alongside ClamAV and the rest of the stack.

## Layout

```text
apps/api/           FastAPI composition root (routes only; no business rules)
apps/worker/        Celery composition root (task registration) and the outbox relay process
apps/embedder/      internal embedding and rerank service (self-hosted models, optional profile)
apps/web/           Next.js studio (Vietnamese UI)
packages/backend/   phimai: domain modules, one owner per concern (handouts §3)
packages/contracts/ OpenAPI schema + generated TypeScript types (make contracts)
migrations/         single Alembic history
infra/              compose stack, Dockerfiles and the pinned model lock (models.lock.json)
tests/e2e/          cross-service smoke tests
docs/               ADRs, implementation plan and status
```

## Safety defaults

- `PHIMAI_PROVIDER_MODE=mock`. Live providers are refused until approved adapters exist; mock mode
  is refused in production. Configuration is validated at startup and fails closed.
- Secrets exist only in the git-ignored `.env`, are generated per machine, and are redacted from logs.
- Cache Redis (`allkeys-lfu`, no persistence) and broker Redis (`noeviction`, AOF) are separate.
- Containers run as non-root with read-only root filesystems and all capabilities dropped.
