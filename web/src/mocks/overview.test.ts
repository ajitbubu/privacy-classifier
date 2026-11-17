import { describe, expect, it } from "vitest";

import { OVERVIEW } from "./overview";

const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);

describe("Overview sample data reconciles", () => {
  it("category totals equal the KPI figures", () => {
    expect(sum(OVERVIEW.categories.map((c) => c.found))).toBe(1_420_860);
    expect(sum(OVERVIEW.categories.map((c) => c.redacted))).toBe(1_337_029);
    expect(OVERVIEW.kpis.found).toBe(1_420_860);
    expect(OVERVIEW.kpis.redacted).toBe(1_337_029);
  });

  it("the weekly chart's found bars sum to the same total, within 5k for rounding", () => {
    // Found only: the redacted bars sum to 1,332k, 5,029 under the total
    // (the canvas rounds each week to a thousand).
    expect(Math.abs(sum(OVERVIEW.weeks.map((w) => w.found)) * 1000 - OVERVIEW.kpis.found)).toBeLessThanOrEqual(5000);
  });

  it("nothing is redacted that was not found, in any category or week", () => {
    for (const row of [...OVERVIEW.categories, ...OVERVIEW.weeks]) {
      expect(row.redacted).toBeLessThanOrEqual(row.found);
    }
    expect(Math.max(...OVERVIEW.weeks.map((w) => w.found))).toBeLessThanOrEqual(OVERVIEW.weeksMax);
  });

  it("the hotspots hold no more than what is still unredacted", () => {
    const left = OVERVIEW.kpis.found - OVERVIEW.kpis.redacted;
    expect(left).toBe(83_831);
    expect(sum(OVERVIEW.hotspots.map((h) => h.unredacted))).toBeLessThanOrEqual(left);
  });

  it("the default range is one of the ranges", () => {
    expect(OVERVIEW.ranges.map((r) => r.value)).toContain(OVERVIEW.defaultRange);
  });
});
