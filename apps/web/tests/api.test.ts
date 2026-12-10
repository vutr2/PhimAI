import { describe, expect, it } from "vitest";
import { fetchApiStatus } from "../lib/api";

const jsonResponse = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("fetchApiStatus", () => {
  it("reports unconfigured without a base URL", async () => {
    expect(await fetchApiStatus(undefined)).toEqual({ kind: "unconfigured" });
  });

  it("parses a ready response and requests /readyz without caching", async () => {
    let seen: { url: string; cache?: RequestCache } | undefined;
    const body = { status: "ready", checks: { postgres: "ok", redis_cache: "ok", redis_broker: "ok" } };
    const status = await fetchApiStatus("http://api.internal:8000", async (url, init) => {
      seen = { url: url.toString(), cache: init.cache };
      return jsonResponse(200, body);
    });
    expect(seen).toEqual({ url: "http://api.internal:8000/readyz", cache: "no-store" });
    expect(status).toEqual({ kind: "ready", readiness: body });
  });

  it("reports not_ready on 503 with a valid body", async () => {
    const body = { status: "not_ready", checks: { postgres: "unavailable" } };
    const status = await fetchApiStatus("http://api", async () => jsonResponse(503, body));
    expect(status.kind).toBe("not_ready");
  });

  it("treats network errors, unexpected statuses and malformed bodies as unreachable", async () => {
    const failing = async (): Promise<Response> => {
      throw new TypeError("fetch failed");
    };
    expect(await fetchApiStatus("http://api", failing)).toEqual({ kind: "unreachable" });
    expect(await fetchApiStatus("http://api", async () => jsonResponse(500, {}))).toEqual({
      kind: "unreachable",
    });
    expect(
      await fetchApiStatus("http://api", async () => jsonResponse(200, { status: "ready", checks: { x: "<script>" } })),
    ).toEqual({ kind: "unreachable" });
  });
});
