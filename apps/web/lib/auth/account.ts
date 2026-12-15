import "server-only";

// The signed-in user's backend account. Memoised per request so the layout and the page share one
// API call. The session token stays on the server: it is read from the verified cookie (Descope
// mode) or is the fixed local test identity (test mode, local/test only), and goes only to the API.
import { cookies } from "next/headers";
import { cache } from "react";

import { fetchAccount, type AccountResult } from "../api";
import { currentAuthConfig } from "./config";
import { getViewer, TEST_USER_ID } from "./session";
import { SESSION_COOKIE } from "./verify";

async function sessionTokenForApi(): Promise<string | null> {
  const viewer = await getViewer();
  if (!viewer) return null;
  if (viewer.mode === "test") return `test.${TEST_USER_ID}`;
  // Same cookie getViewer() just verified in this request.
  return (await cookies()).get(SESSION_COOKIE)?.value ?? null;
}

export const getAccount = cache(async (): Promise<AccountResult> => {
  if (currentAuthConfig().mode === "disabled") return { kind: "unauthenticated" };
  const token = await sessionTokenForApi();
  if (!token) return { kind: "unauthenticated" };
  const result = await fetchAccount(process.env.API_INTERNAL_URL, token);
  if (result.kind !== "ok" && result.kind !== "unconfigured") {
    // Outcome only: never the token or the user's identifiers.
    console.warn(`[auth] API account check: ${result.kind}`);
  }
  return result;
});
