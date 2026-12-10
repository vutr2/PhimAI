import { describe, expect, it } from "vitest";

import { isValidId, projectHref, stageForStatus } from "@/lib/studio/routes";

describe("project routing", () => {
  it("lands each status on the stage that needs attention", () => {
    expect(stageForStatus("preproduction")).toBe("tien-ky");
    expect(stageForStatus("awaiting_approval")).toBe("ke-hoach");
    expect(stageForStatus("needs_review")).toBe("san-xuat");
    expect(stageForStatus("completed")).toBe("ket-qua");
    expect(projectHref({ id: "abc-1", status: "producing" })).toBe("/du-an/abc-1/san-xuat");
  });

  it.each(["../etc", "a/b", "", "x".repeat(65), "a b", "%2e%2e", 42, null])(
    "rejects id %s",
    (value) => expect(isValidId(value)).toBe(false),
  );

  it("accepts opaque ids", () => {
    expect(isValidId("du-an-banh-mi")).toBe(true);
    expect(isValidId("6f1c2c1e-0f7a-4a53-9a43-5d0b8d3c9e21")).toBe(true);
  });
});
