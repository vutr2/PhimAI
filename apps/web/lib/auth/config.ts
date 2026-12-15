// How the web app authenticates a visitor. Pure function over the environment so it is testable and
// identical in proxy.ts, server components and server actions.
//
// - "descope": a Descope project ID is configured. Every private page needs a valid Descope session,
//   in every environment.
// - "test": no project ID, and the server runs in local or test. A fixed test identity is used so
//   the Studio can be developed offline. It can never be selected in staging or production.
// - "disabled": anything else (production without Descope, or a malformed project ID). Private
//   pages are refused. Misconfiguration fails closed instead of falling back to the test identity.

export type AuthConfig =
  | { mode: "descope"; projectId: string; flowId: string; profileWidgetId: string }
  | { mode: "test" }
  | {
      mode: "disabled";
      reason: "not_configured" | "invalid_project_id" | "invalid_flow_id" | "invalid_widget_id";
    };

export interface AuthEnv {
  PHIMAI_ENV?: string;
  NEXT_PUBLIC_DESCOPE_PROJECT_ID?: string;
  NEXT_PUBLIC_DESCOPE_FLOW_ID?: string;
  NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID?: string;
}

// Owner-selected Descope flow (passwords or social sign-in, with sign-up).
export const DEFAULT_FLOW_ID = "sign-up-or-in-passwords-or-social";
// Owner-configured User Profile widget shown on the settings page (Descope Widget Editor).
export const DEFAULT_PROFILE_WIDGET_ID = "user-profile-widget";

const PROJECT_ID = /^[A-Za-z0-9]{8,64}$/;
const FLOW_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
const TEST_IDENTITY_ENVS = new Set(["local", "test"]);

export function resolveAuthConfig(env: AuthEnv): AuthConfig {
  const projectId = env.NEXT_PUBLIC_DESCOPE_PROJECT_ID?.trim() ?? "";
  if (projectId !== "") {
    if (!PROJECT_ID.test(projectId)) return { mode: "disabled", reason: "invalid_project_id" };
    const flowId = env.NEXT_PUBLIC_DESCOPE_FLOW_ID?.trim() || DEFAULT_FLOW_ID;
    if (!FLOW_ID.test(flowId)) return { mode: "disabled", reason: "invalid_flow_id" };
    const profileWidgetId =
      env.NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID?.trim() || DEFAULT_PROFILE_WIDGET_ID;
    if (!FLOW_ID.test(profileWidgetId)) return { mode: "disabled", reason: "invalid_widget_id" };
    return { mode: "descope", projectId, flowId, profileWidgetId };
  }
  if (TEST_IDENTITY_ENVS.has(env.PHIMAI_ENV ?? "")) return { mode: "test" };
  return { mode: "disabled", reason: "not_configured" };
}

export function currentAuthConfig(): AuthConfig {
  return resolveAuthConfig({
    PHIMAI_ENV: process.env.PHIMAI_ENV,
    NEXT_PUBLIC_DESCOPE_PROJECT_ID: process.env.NEXT_PUBLIC_DESCOPE_PROJECT_ID,
    NEXT_PUBLIC_DESCOPE_FLOW_ID: process.env.NEXT_PUBLIC_DESCOPE_FLOW_ID,
    NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID: process.env.NEXT_PUBLIC_DESCOPE_PROFILE_WIDGET_ID,
  });
}
