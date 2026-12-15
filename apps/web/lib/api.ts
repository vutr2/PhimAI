// Server-side API access only. Never import this from a client component: the API base URL is a
// server-only setting (API_INTERNAL_URL), not a NEXT_PUBLIC_ variable.
import type { components } from "@phimai/contracts";

export type Readiness = components["schemas"]["ReadinessResponse"];

export type ApiStatus =
  | { kind: "ready"; readiness: Readiness }
  | { kind: "not_ready"; readiness: Readiness }
  | { kind: "unreachable" }
  | { kind: "unconfigured" };

type FetchLike = (input: URL, init: RequestInit) => Promise<Response>;

function isReadiness(value: unknown): value is Readiness {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as { status?: unknown; checks?: unknown };
  return (
    (candidate.status === "ready" || candidate.status === "not_ready") &&
    typeof candidate.checks === "object" &&
    candidate.checks !== null &&
    Object.values(candidate.checks).every((s) => s === "ok" || s === "unavailable")
  );
}

export async function fetchApiStatus(
  baseUrl: string | undefined,
  fetchImpl: FetchLike = fetch,
  timeoutMs = 2000,
): Promise<ApiStatus> {
  if (!baseUrl) return { kind: "unconfigured" };
  try {
    const response = await fetchImpl(new URL("/readyz", baseUrl), {
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status !== 200 && response.status !== 503) return { kind: "unreachable" };
    const body: unknown = await response.json();
    if (!isReadiness(body)) return { kind: "unreachable" };
    return body.status === "ready"
      ? { kind: "ready", readiness: body }
      : { kind: "not_ready", readiness: body };
  } catch {
    return { kind: "unreachable" };
  }
}

// ---- Account (P01): the signed-in user's backend account, read with their session token. ----

export type Account = components["schemas"]["MeResponse"];

export type AccountResult =
  | { kind: "ok"; account: Account }
  | { kind: "unauthenticated" } // API rejected the session (expired, wrong project or mode)
  | { kind: "forbidden" } // account disabled
  | { kind: "unavailable" } // API down, timed out, misbehaving, or identity not configured there
  | { kind: "unconfigured" }; // no API_INTERNAL_URL: mock-only deployment (e.g. the Vercel demo)

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
// Visible ASCII only, bounded: a token can never inject a header or carry arbitrary text.
const TOKEN = /^[\x21-\x7e]{1,8192}$/;

function isAccount(value: unknown): value is Account {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.user_id === "string" &&
    UUID.test(v.user_id) &&
    (v.identity_provider === "descope" || v.identity_provider === "test") &&
    (v.status === "active" || v.status === "disabled") &&
    typeof v.created_at === "string" &&
    !Number.isNaN(Date.parse(v.created_at))
  );
}

/**
 * Server-to-server call to `GET /v1/me` with the caller's own session token as a bearer token.
 * The API verifies the token again (it never trusts the web's check) and maps it to its user.
 * The token is sent only to API_INTERNAL_URL and never returned to the browser or logged.
 */
export async function fetchAccount(
  baseUrl: string | undefined,
  token: string,
  fetchImpl: FetchLike = fetch,
  timeoutMs = 3000,
): Promise<AccountResult> {
  if (!baseUrl) return { kind: "unconfigured" };
  if (!TOKEN.test(token)) return { kind: "unauthenticated" };
  try {
    const response = await fetchImpl(new URL("/v1/me", baseUrl), {
      cache: "no-store",
      // Never follow a redirect: it could forward the Authorization header elsewhere.
      redirect: "error",
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status === 401) return { kind: "unauthenticated" };
    if (response.status === 403) return { kind: "forbidden" };
    if (response.status !== 200) return { kind: "unavailable" };
    const body: unknown = await response.json();
    return isAccount(body) ? { kind: "ok", account: body } : { kind: "unavailable" };
  } catch {
    return { kind: "unavailable" };
  }
}
