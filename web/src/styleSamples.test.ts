import { describe, expect, it } from "vitest";

import { exampleTypes, sample } from "./styleSamples";
import { CATALOG } from "./test/catalog";

const [person, phone] = CATALOG.data_types;

describe("style samples", () => {
  it("mirror the backend writers without showing a value", () => {
    expect(sample("blackout", person)).toBe("█".repeat(12));
    expect(sample("asterisks", person)).toBe("*".repeat(12));
    expect(sample("label", phone)).toBe("[PHONE NUMBER]");
    // Same result as redact.mask("+91 98765 43210", "PHONE", "partial") in tests/test_redact.py.
    expect(sample("partial", phone)).toBe("+** ***** *3210");
    // Kept characters of a name are shown as "·", never invented.
    expect(sample("partial", person)).toBe("***** **····");
  });

  it("builds the example sentence from selected types only", () => {
    expect(exampleTypes(CATALOG.data_types, ["EMAIL", "BANK_ACCOUNT"]).map((t) => t.id))
      .toEqual(["EMAIL", "BANK_ACCOUNT"]);
  });
});
