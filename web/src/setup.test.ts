import { describe, expect, it } from "vitest";

import { defaultSetup, modification, policyFromSetup, scanConfig } from "./setup";
import { DEFAULT_STYLE_OPTIONS } from "./styleSamples";
import { CATALOG } from "./test/catalog";

describe("scan setup", () => {
  // web W53 (redesign R5): every built-in data type, not a regulation
  it("starts from every built-in data type, Balanced, Label", () => {
    expect(defaultSetup(CATALOG)).toEqual({ pack: "EVERYTHING", selected: ["PERSON", "PHONE", "EMAIL", "BANK_ACCOUNT"],
                                             mode: "balanced", style: "label", overrides: {},
                                             options: DEFAULT_STYLE_OPTIONS });
  });

  it("sends data_types only when the selection differs from the pack", () => {
    const setup = { ...defaultSetup(CATALOG), pack: "GDPR", selected: ["PERSON", "PHONE", "EMAIL"] };
    expect(scanConfig(CATALOG, setup).data_types).toBeNull();
    expect(scanConfig(CATALOG, defaultSetup(CATALOG))).toMatchObject({ pack: "EVERYTHING", data_types: null });
    const changed = { ...setup, selected: ["PERSON", "EMAIL", "BANK_ACCOUNT"] };
    expect(modification(CATALOG, changed)).toEqual({ off: 1, on: 1 });
    expect(scanConfig(CATALOG, changed)).toEqual({ pack: "GDPR", mode: "balanced", style: "label",
                                                   style_options: DEFAULT_STYLE_OPTIONS, type_styles: {},
                                                   data_types: ["BANK_ACCOUNT", "EMAIL", "PERSON"] });
    // Review of PR #9: per-type styles go with the configuration, for types that are on.
    const styled = { ...changed, overrides: { EMAIL: "partial" as const, PHONE: "blackout" as const } };
    expect(scanConfig(CATALOG, styled).type_styles).toEqual({ EMAIL: "partial" });
  });

  it("saves the selection, settings and only the styles of types that are on", () => {
    const setup = { ...defaultSetup(CATALOG), pack: "GDPR", selected: ["PHONE", "EMAIL"], mode: "strict" as const,
                    overrides: { EMAIL: "label" as const, PERSON: "blackout" as const } };
    expect(policyFromSetup("HR records", setup)).toEqual({
      name: "HR records", pack: "GDPR", data_types: ["EMAIL", "PHONE"], mode: "strict", style: "label",
      style_options: DEFAULT_STYLE_OPTIONS, overrides: { EMAIL: "label" } });
  });
});
