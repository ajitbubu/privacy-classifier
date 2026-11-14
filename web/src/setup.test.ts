import { describe, expect, it } from "vitest";

import { defaultSetup, modification, scanConfig } from "./setup";
import { CATALOG } from "./test/catalog";

describe("scan setup", () => {
  it("starts from GDPR, Balanced, Label", () => {
    expect(defaultSetup(CATALOG)).toEqual({ pack: "GDPR", selected: ["PERSON", "PHONE", "EMAIL"],
                                             mode: "balanced", style: "label", overrides: {} });
  });

  it("sends data_types only when the selection differs from the pack", () => {
    const setup = defaultSetup(CATALOG);
    expect(scanConfig(CATALOG, setup).data_types).toBeNull();
    const changed = { ...setup, selected: ["PERSON", "EMAIL", "BANK_ACCOUNT"] };
    expect(modification(CATALOG, changed)).toEqual({ off: 1, on: 1 });
    expect(scanConfig(CATALOG, changed)).toEqual({ pack: "GDPR", mode: "balanced", style: "label",
                                                   data_types: ["BANK_ACCOUNT", "EMAIL", "PERSON"] });
  });
});
