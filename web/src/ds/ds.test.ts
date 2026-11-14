import { describe, expect, it } from "vitest";

import { demoKitErrors, has, loadErrors, USED } from ".";

describe("design system bundle", () => {
  it("loads every component without errors", () => {
    expect(loadErrors()).toEqual([]);
    expect(USED.filter((name) => !has(name))).toEqual([]);
  });

  it("never lets the bundled demo portal mount over the app", () => {
    // The demo needs a global ReactDOM; setup.ts guarantees there is none.
    expect("ReactDOM" in globalThis).toBe(false);
    expect(demoKitErrors().map((e) => e.error)).toEqual(["ReactDOM is not defined"]);
  });
});
