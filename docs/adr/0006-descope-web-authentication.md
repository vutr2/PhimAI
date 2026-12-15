# ADR 0006 — Descope sign-in for the web app (P01, web part)

- Status: Accepted for development; production prerequisites listed below
- Date: 2026-12-11
- Phase: P01 (web part first, owner-directed; backend token verification and RLS follow)

## Context

The owner made these choices for P01:

- **Tenant model:** one personal account per user. There are no workspaces.
- **Descope project:** "PhimAI Dev", project ID `P39ZF0vfd4TjTT9G4REenamgwx9V`. A project ID is
  not a secret.
- **Flow:** `sign-up-or-in-passwords-or-social`.
- **Order of work:** the web part first.

The Studio still renders sample data (ADR 0005). Sign-in is real, but every signed-in user sees the
same sample data until P10b connects the API.

Sources were checked on 2026-12-11:

- The official Descope docs: Next.js quickstart, session validation, token claims, session token
  storage, custom domain, and CSP.
- The installed SDK source: `@descope/nextjs-sdk` 1.0.3, `@descope/node-sdk` 3.1.0, and
  `@descope/web-component` 4.10.0.

## Decision

### Packages (pinned exactly)

- `@descope/nextjs-sdk@1.0.3`. Its peer dependencies are next ≥13 and react ≥18, so the repo's
  Next 16.5 and React 19.3 are within range.
- `jose@6.2.19`, as a dev dependency only. Tests use it to sign tokens with a local key.

### Modes (`apps/web/lib/auth/config.ts`)

| Condition | Mode | Behaviour |
|---|---|---|
| A valid `NEXT_PUBLIC_DESCOPE_PROJECT_ID` is set | `descope` | Every private page needs a valid Descope session, in every environment |
| No project ID, and `PHIMAI_ENV` ∈ {local, test} | `test` | The fixed test identity is used, for offline development |
| Anything else, including a malformed project or flow ID | `disabled` | Private pages are refused (fail closed) |

### Token verification (`lib/auth/verify.ts`)

- Verification uses the SDK's `validateSession`.
  - It checks the signature against the project's keys, `exp` (with a 5 s leeway), and that `iss`
    is the project.
  - It also checks that the token is a **session** token: `drn = "DS"`.
- **We do not use the SDK's `session()` helper or `authMiddleware`.** Both use `validateJwt`, which
  accepts a refresh token placed in the session cookie. `authMiddleware` also drops the return path,
  and it treats a valid refresh token cookie as authenticated.
- Identity is the `sub` claim, which is the Descope user ID. Email is never used as identity.

### Where identity is checked (defence in depth)

1. **`proxy.ts`** (Next 16, Node runtime).
   - Applies to `/studio`, `/du-an`, `/credit`, `/cai-dat` and `/api/du-an`.
   - Pages without a session redirect to `/dang-nhap?tiep=<path>`. API routes return 401.
2. **`requireViewer()`** runs in the Studio layout. Every page and every server action calls it
   through `getAuthorizedDataSource()`. The SSE route checks the viewer on every reconnect.
   - The proxy is never the only check. A Next.js middleware bypass (CVE-2025-29927) is a known
     class of failure, and this second check covers it.
3. **The return path is untrusted.** `safeNextPath` accepts only same-origin private paths up to
   512 characters. It rejects `//host`, absolute URLs, backslashes and control characters; anything
   else falls back to `/studio`.

### Token storage (no Descope custom domain yet)

- **Console setting:** Descope's docs say "Manage in cookies" requires a custom domain. The project
  therefore uses **"Manage in response body"**, which is Descope's default.
- **Refresh token:** the browser SDK keeps it in localStorage.
- **Session token:** `AuthProvider` with `sessionTokenViaCookie={{ sameSite: "Lax", secure: true }}`
  writes it to a first-party cookie, `DS`, so server code can verify it.
  - This cookie is **readable by JavaScript**, because it is not HttpOnly.
- **Refresh:** `SessionKeeper` keeps the session refreshed while a Studio tab is open.
  - If only the refresh token is still valid, the proxy sends the user to `/dang-nhap`. There, the
    SDK refreshes the session and returns the user to their page.

### CSP

- Added the hosts Descope documents for projects without a custom domain:
  - `script-src`: `descopecdn.com`, `static.descope.com`, `cdn.jsdelivr.net`
  - `connect-src`: `api.descope.com`, `static.descope.com`
  - `img-src`: `static.descope.com`
  - `font-src`: `fonts.gstatic.com`, `descopecdn.com`, `data:`
  - `style-src`: `fonts.googleapis.com`
- **Verified:** in headless Chromium, the owner's flow loaded and rendered with no CSP violations
  logged.

## Consequences

- Sign-in works locally and on Vercel once `NEXT_PUBLIC_DESCOPE_PROJECT_ID` is set there.
- **Remaining XSS exposure:** an XSS bug could read the session cookie and the refresh token in
  localStorage. Today's CSP still allows `'unsafe-inline'` scripts and `cdn.jsdelivr.net`, so it
  does not fully mitigate this.
- **The browser is not trusted for identity.** The API will verify the same token again before
  touching data (P01 backend).

## Production prerequisites (release blockers)

1. **Descope custom domain:** CNAME `auth.<domain>`, `baseUrl` set to it, and "Manage in cookies"
   (HttpOnly, Secure) for both tokens.
2. **Nonce-based strict CSP (P10b):** remove `'unsafe-inline'` scripts and narrow script hosts.
3. **Separate Descope project for production.** Configure Approved Domains with "Apply Trusted
   Domains on Flow Execution", and require MFA for Console admins.
4. **Localize the flow:** the flow text is in English. Edit it in the Descope flow editor, and point
   its privacy and terms links to PhimAI's published documents.

## Open items

- **Backend (P01):** FastAPI verification of the same token, `sub` → user UUID mapping, `users` and
  `audit_events` tables, non-owner NOBYPASSRLS runtime role, and RLS tests. These need Postgres,
  which means Docker.
- **Not exercised:** Apple, GitHub and Google sign-in and password reset need the owner's real
  accounts, so they were not tested here.
