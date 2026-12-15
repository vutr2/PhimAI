import "server-only";

// Identity for server components and server actions. Every private page and action calls
// requireViewer() itself, in addition to proxy.ts: a proxy can be misconfigured or bypassed, so
// it is never the only check.
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { cache } from "react";

import { currentAuthConfig } from "./config";
import { loginHref } from "./redirect";
import { SESSION_COOKIE, sessionVerifierFor } from "./verify";

export const TEST_USER_ID = "test-user";

export type Viewer = { mode: "descope"; userId: string } | { mode: "test"; userId: string };

// Memoised per request, so the layout, the page and the data source verify the token once.
export const getViewer = cache(async (): Promise<Viewer | null> => {
  const config = currentAuthConfig();
  if (config.mode === "test") return { mode: "test", userId: TEST_USER_ID };
  if (config.mode === "disabled") return null;
  const jwt = (await cookies()).get(SESSION_COOKIE)?.value;
  const claims = await sessionVerifierFor(config.projectId)(jwt);
  return claims ? { mode: "descope", userId: claims.userId } : null;
});

export async function requireViewer(nextPath?: string): Promise<Viewer> {
  const viewer = await getViewer();
  if (!viewer) redirect(loginHref(nextPath));
  return viewer;
}
