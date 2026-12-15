# ADR 0008: The web server forwards the user's session to the API

- Status: Accepted for development
- Date: 2026-12-11
- Phase: P01, connecting the web part (ADR 0006) to the API part (ADR 0007). The owner asked
  for this.

## Decision

### How the session reaches the API

- **The call.** On each Studio request, the Next.js server calls `GET {API_INTERNAL_URL}/v1/me`
  with `Authorization: Bearer <token>` (`lib/api.ts` `fetchAccount`, `lib/auth/account.ts`).
  The call runs server to server only, with `cache: no-store` and `redirect: "error"`, so the
  header is never forwarded elsewhere. It times out after 3 s.
- **The token sent:**
  - In Descope mode: the `DS` session cookie, which the web has just verified.
  - In test mode: `test.test-user`. Test mode is local/test only, on both web and API.
  - The token must be visible ASCII and at most 8 KB; anything else is refused before the call.
- **What the browser sees.** The token is never rendered, logged or returned to the browser.
  Only the outcome kind is logged.

### The API decides

The API checks the token itself and is the authority for the account.

| API answer | Web behaviour |
|---|---|
| 200 | The account is shown in Settings (account ID, creation time, "Đã kết nối") |
| 401 | **Blocked:** "Máy chủ chưa chấp nhận phiên đăng nhập", with a sign-out button |
| 403 | **Blocked:** "Tài khoản đang bị tạm khóa" |
| 503, a timeout or an invalid body | A warning banner; the sample data stays visible |
| `API_INTERNAL_URL` not set | Nothing changes. This is the Vercel demo, which has no backend |

### Where the block is enforced

- **In the data access path:** `getAuthorizedDataSource()`, which all pages and server actions use,
  and in the SSE route on every reconnect.
- **Not only in the layout.** Next.js renders a page even when its layout does not display it,
  and a layout-only block was observed to serialize the page's content into the HTML. It was moved
  before acceptance.

## Consequences

- **One API call per Studio request.** React `cache` lets the layout and the page share it. The
  cost is not measured.
- **Web and API must use the same mode.** If the web uses Descope, the API needs
  `PHIMAI_AUTH_MODE=descope` with the same project ID. A mismatch fails closed (blocked).
- **The local compose stack uses test mode on both sides.** To try a real Descope sign-in
  locally, set `PHIMAI_AUTH_MODE=descope` for the API and run the web on the host with
  `NEXT_PUBLIC_DESCOPE_PROJECT_ID` and `API_INTERNAL_URL`. The compose web at :3000 is then blocked
  by design.
- **Production** needs the API reachable from the web host, private or behind TLS, with the
  same Descope project. The hosting decision is ADR 0003.
