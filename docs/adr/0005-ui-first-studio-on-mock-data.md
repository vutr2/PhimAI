# ADR 0005 — UI-first Studio on a fail-closed mock data source (P10a)

- Status: Accepted (owner-directed reorder, 2026-12-09)
- Date: 2026-12-09
- Phase: P10a (UI slice of P10, brought forward)

## Context

The plan in docs/implementation-plan.md builds the Studio UI (P10) after the backend and LangGraph
phases (P01–P09). On 2026-12-09 the owner asked for this order instead:

1. Finish the UI for the whole web app first.
2. Use the colours of the Figma Make file, direction B, "Màn chiếu giờ xanh".
3. Only then build the backend and LangGraph.

The architecture, stack, ownership boundaries and payment model do not change. This is a sequencing
change: the screens are built against typed view models and a mock data source, and P01–P09 later
wire real services behind the same interface.

## Decision

### Phase split

- **P10a, this ADR:** every Studio screen and state, in Vietnamese, on deterministic mock data.
  Covers the design tokens, server components, server actions, the SSE route and unit tests.
- **P10b, after P09:** the original P10 work.
  - Replace the mock with the real API client, using the generated OpenAPI types.
  - Descope login.
  - Nonce-based CSP.
  - Playwright end-to-end flows.

  P10 acceptance in handouts §17 still applies to P10b. P10a does not claim it.

### Data access boundary

- **Interface:** `apps/web/lib/studio/source.ts` defines `StudioDataSource`, which has reads and
  mutations. Pages and actions use only this interface and the view models in `lib/studio/types.ts`.
  View models are UI shapes, not API contracts. In P10b they are mapped from generated OpenAPI types
  in one adapter, so there is no second schema.
- **Mock gating, fail closed:** the mock is returned only when `PHIMAI_ENV` ∈ {`local`, `test`} AND
  `PHIMAI_WEB_DATA_SOURCE=mock`. In every other combination, `getStudioDataSource()` returns
  `null` and the Studio renders an "unavailable" page. Production therefore cannot serve mock data,
  test identity or the simulated IPN button, as Agent.md constraint 9 requires.
- **Server-only:** the module imports `server-only`, so the mock store and its data never ship
  to the browser.
- **What the mock enforces:** the invariants the real backend must keep, so the UI is designed
  against the real behaviour.
  - A quote is bound to its quote id and plan version and lasts 15 minutes.
  - The credit hold is atomic, approve is idempotent, settlement happens once and the unused
    remainder is released.
  - A payment is credited only by the IPN. The "I transferred" button never credits.
  - Orders expire after 15 minutes. Deletion leaves a tombstone.
  - Revisions are re-quoted on the server with dependency impact, per handouts §10.

  The frontend never computes authoritative cost or permission. Every amount shown comes from
  the data source.
- **Simulated time:** progress comes from an injectable clock. Unit tests use a fake clock, with
  no sleeps.

### Live progress

- `GET /api/du-an/{projectId}/su-kien?loai=tien-ky|san-xuat` is an SSE route handler.
  - It sends snapshots, heartbeats and a bounded 120 s lifetime.
  - The client reconnects and shows "reconnecting" and "recovered" states.
- In P10b this handler becomes an authenticated proxy to the API's event stream, or is replaced
  by a direct stream. The decision is recorded then. Either way, no provider data or signed URL
  passes through it.

### Visual system

- The tokens come from the owner-chosen Make file, direction B:
  - **Canvas and surfaces:** #0A0D14, #121826, #1B2233.
  - **Primary accent:** #FF7A45.
  - **AI running:** #5EE6D0.
  - **Agent colours:** Director #B39BFF, Producer #FFB45E, Verifier #74D3FF.

  They are defined once as CSS custom properties in `app/globals.css`.
- **Typography:** Fraunces for titles, Inter for UI, IBM Plex Mono for figures. All are
  self-hosted through `next/font` with the `vietnamese` subset.
- **Mode and styling:** dark mode only for now. CSS Modules, with no new runtime dependencies.

## Consequences

- **Testing:** UI work and owner review can happen now, before any backend exists. The mock
  doubles as a living specification of the states the backend must produce.
- **Risk of drift between mock and real behaviour.** Mitigations:
  - The view models are narrow.
  - The mock encodes the handouts invariants.
  - P10b must delete the mock path from production builds, or keep it fail-closed and tested.
- **Colour pairs:** two Make palette pairs are close in hue: primary #FF7A45 with error #FF6B78,
  and producer #FFB45E with warning #F6C453. Each status therefore always carries an icon and a
  text label, never colour alone. The owner kept the palette. Revisit if usability testing shows
  confusion.
- **Routes:** the old status page moved from `/` to `/trang-thai`, and the e2e smoke test was
  updated.

## Open items

- **Light mode:** not designed yet.
- **CSP:** still allows `'unsafe-inline'` scripts and styles. A nonce-based CSP is a P10b
  requirement. A few pages still use inline `style` attributes, which must move to modules first.
- **Mock prices:** pricing values in `lib/studio/pricing.ts` are labelled sample prices
  (`2026.12-mau`) until P06 sets the real catalogue.
