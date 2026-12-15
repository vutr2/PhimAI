import "server-only";

// The only way pages, layouts, actions and routes obtain Studio data: identity is checked first,
// by the web (requireViewer) and then by the API (getAccount), which is the authority. Checks live
// here and not only in the layout: Next.js renders a page even when its layout does not show it,
// so a layout-only check would still serialize the page's data into the response.
// With the API data source (P10b) the returned source will be scoped to this viewer's session.
import { getAccount } from "@/lib/auth/account";
import { requireViewer } from "@/lib/auth/session";

import { getStudioDataSource, type StudioDataSource } from "./source";

/** True when the API has refused this session (rejected token or disabled account). */
export async function isAccountBlocked(): Promise<boolean> {
  const account = await getAccount();
  return account.kind === "unauthenticated" || account.kind === "forbidden";
}

export async function getAuthorizedDataSource(): Promise<StudioDataSource | null> {
  await requireViewer();
  if (await isAccountBlocked()) return null;
  return getStudioDataSource();
}
