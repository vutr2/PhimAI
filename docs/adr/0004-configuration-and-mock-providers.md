# ADR 0004 — Fail-closed configuration and mock-first providers

- Status: Accepted
- Date: 2026-12-06
- Phase: P00

## Decision

### Configuration (`phimai.core.config.Settings`)

- Read only from process environment variables (`PHIMAI_` prefix); no implicit `.env` loading.
  Host tools get `.env` exported by the Makefile; containers get variables from Compose.
- `env`, `database_url`, `redis_cache_url` and `redis_broker_url` are required. Startup raises
  `ConfigurationError` and the process exits. Error text names fields only; values are never echoed.
- Secrets are `SecretStr` and never appear in `repr`, dumps or logs.
- Always enforced: the `postgresql+psycopg` driver; `redis://` or `rediss://`; no wildcard or
  path-bearing CORS origins; cache and broker on different host:port.
- Production additionally requires: live provider mode (mock forbidden), explicit https CORS origins,
  non-DEBUG logging, `rediss://` for both Redis instances, and `sslmode=require` or stricter for
  Postgres. Staging may use mocks (handouts §15: "Staging with mock providers").
- API docs (`/docs`, `/openapi.json`) are served only in `local` and `test`.

### Providers

- Typed Pydantic request/response contracts and `Protocol` ports in `phimai.providers.contracts`
  for LLM, embeddings, image, video (async submit/poll/reconcile-by-operation), speech and sound.
- `operation_id` (the durable operation record created before a call) travels with every request
  as the idempotency key. Mock outputs depend only on request content, so identical requests give
  byte-identical results.
- Mocks produce structurally valid media (PNG, mono 16-bit WAV). The mock video provider returns a
  JSON descriptor (`application/vnd.phimai.mock-video+json`), not an MP4; real container output comes
  from the FFmpeg render pipeline (P09).
- `build_providers` returns mocks in `mock` mode, refuses mocks in production (defence in depth),
  and raises `ProviderNotEnabledError` for `live` mode, since no live adapter exists. Live adapters
  require owner approval and verified vendor contracts (P08 media, P11 payments).
- Readiness (`/readyz`) checks only essential dependencies (Postgres with pgvector, cache Redis,
  broker Redis), never AI providers (skills S01).

## Consequences

The API and worker refuse to start in an unsafe configuration instead of degrading silently. Tests
build `Settings` explicitly, so a developer's `.env` never leaks into unit tests.
