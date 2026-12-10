import { describe, expect, it } from "vitest";

import { resolveDataSourceConfig } from "@/lib/studio/source";

describe("resolveDataSourceConfig (fail closed)", () => {
  it.each(["local", "test"])("serves mock data in %s", (env) => {
    expect(resolveDataSourceConfig({ PHIMAI_ENV: env, PHIMAI_WEB_DATA_SOURCE: "mock" })).toEqual({
      kind: "mock",
    });
  });

  it.each(["production", "staging", "", undefined, "LOCAL", "local "])(
    "refuses mock data when PHIMAI_ENV=%s",
    (env) => {
      expect(resolveDataSourceConfig({ PHIMAI_ENV: env, PHIMAI_WEB_DATA_SOURCE: "mock" })).toEqual({
        kind: "unavailable",
        reason: "mock_forbidden",
      });
    },
  );

  it.each([undefined, "", "api", "MOCK"])("is unavailable when the source is %s", (value) => {
    expect(resolveDataSourceConfig({ PHIMAI_ENV: "local", PHIMAI_WEB_DATA_SOURCE: value })).toEqual({
      kind: "unavailable",
      reason: "not_configured",
    });
  });
});
