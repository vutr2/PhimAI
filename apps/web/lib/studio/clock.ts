import "server-only";

import { connection } from "next/server";

/**
 * The server's clock for this request. Awaiting connection() marks the page as per-request, so the
 * value is never baked into a prerender; countdowns start from it to avoid hydration drift.
 */
export async function requestTime(): Promise<number> {
  await connection();
  return Date.now();
}
