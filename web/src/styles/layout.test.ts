/**
 * Layout rules jsdom cannot see (it has no layout), found by QA in the browser and held here.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const APP = readFileSync(join(process.cwd(), "src/styles/app.css"), "utf8");

/** The declarations of every rule whose selector list is exactly `selector`, joined. */
function rules(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...APP.matchAll(new RegExp(`(?:^|\\n|\\})\\s*${escaped}\\s*\\{([^}]*)\\}`, "g"))].map((m) => m[1]).join(";");
}

// Configure's All / On / Off filter: the toolbar does not wrap (cf-types-head), so the group shrank
// and its own wrap put "Off" on a second row.
it("keeps Configure's All / On / Off filter on one row", () => {
  expect(rules(".types-tools .seg")).toMatch(/flex:\s*none/);
});

// web W102: the label numbering switch sits beside its text; `.style-opts label` stacks labels.
it("keeps the Redaction Style switch beside its text", () => {
  expect(rules(".style-opts .style-switch")).toMatch(/flex-direction:\s*row/);
});

// web W102's button groups have their own class: a second `.seg` rule inherited the filter's tray.
it("defines the segmented filter once", () => {
  expect(APP.match(/(?:^|\n|\})\s*\.seg\s*\{/g)).toHaveLength(1);
});
