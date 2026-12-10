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
