import { describe, expect, it } from "vitest";
import { errorCopy } from "./errors";

// sap R18: a revoked source's name answers 410 source_revoked, and a run stopped because its
// source was deleted ends with source_deleted; both read as sentences, never the bare code.
describe("source revocation and deletion copy", () => {
  it("explains a revoked name", () => {
    const copy = errorCopy("source_revoked");
    expect(copy.title).toBe("A source with this name was revoked, so the name can't be used again.");
    expect(copy.fix).not.toContain("source_revoked");
  });

  // review m3: a deleted source that ran keeps its name, so the copy never says to add it again
  it("explains a run stopped by a delete", () => {
    const copy = errorCopy("source_deleted");
    expect(copy.title).toBe("The scan stopped because its source was deleted.");
    expect(copy.fix).not.toMatch(/add .* again/i);
    expect(copy.fix).not.toContain("source_deleted");
  });

  // sap R18 (user decision 2026-12-07): the name of a deleted source that ran stays taken
  it("explains a name held by a deleted source's history", () => {
    const copy = errorCopy("source_name_has_history");
    expect(copy.title).toContain("deleted source");
    expect(copy.fix).toContain("Choose another name");
    expect(copy.fix).not.toContain("source_name_has_history");
  });
});
