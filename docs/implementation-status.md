# Implementation status

| Phase | Status | Date | Evidence |
|---|---|---|---|
| P00 Bootstrap | **PASS** (local) | 2026-12-06 | Below |
| P10a Studio UI on mock data | **PASS** (local, pending owner visual review) | 2026-12-09 | Below; ADR 0005 |
| P10b, P01–P09, P11–P13 | Not started | — | Order changed by owner on 2026-12-09: UI first (ADR 0005) |

Nothing is deployed. No paid API, payment provider or cloud resource has been used. All providers
are deterministic mocks.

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
3. Confirm or amend ADR 0003 (hosting/region). Not needed until P12.
