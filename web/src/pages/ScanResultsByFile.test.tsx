// web W136: the By File table keeps its Verification column, and its reason, in view at every width.
// jsdom has no layout, so the widths themselves are checked in the browser (375, 768, 1024, 1440 px);
// here: the table sits in its own scroller on the By File panel, the columns are in the order the
// stylesheet's labels and minimums rely on, and the stylesheet's rules for it hide nothing.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import "../ds";
import type { Results, Scan } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { AsRole } from "../test/asRole";
import { CATALOG } from "../test/catalog";
import { ResultsView } from "./ScanResults";

const t0 = Date.UTC(2026, 11, 8, 10, 0);
const SCAN: Scan = { id: "s1", name: "Synthetic", state: "completed", control: null, created_by: "alex",
  created_ms: t0, started_ms: t0, finished_ms: t0 + 60_000, expires_ms: t0 + 7 * 86_400_000,
  files_total: 2, files_state: "present", error_code: null,
  config: { pack: "GDPR", mode: "balanced", style: "label" } };

const RESULTS: Results = {
  totals: { detected: 4, redacted: 2, not_redacted: 2, awaiting: 0 },
  by_type: [{ entity: "EMAIL", detected: 4, redacted: 2, not_redacted: 2, awaiting: 0 }],
  files: [
    { file_id: "a", name: "a.txt", coverage: "scanned", coverage_reasons: [], error_code: null,
      detected: 2, redacted: 2, not_redacted: 0, awaiting: 0, outcome: "verified", outcome_reason: null,
      downloadable: true },
    { file_id: "b", name: "b.doc", coverage: "scanned", coverage_reasons: [], error_code: null,
      detected: 2, redacted: 0, not_redacted: 2, awaiting: 0, outcome: "not_redacted",
      outcome_reason: "format_not_supported", downloadable: false },
  ],
  coverage: { scanned: 2, partial: 0, not_scanned: 0, failed: 0 }, not_redacted_reasons: [], run: null,
  files_state: "present", files_deleted_ms: null, expires_ms: SCAN.expires_ms, from_snapshot: false,
};

const APP = readFileSync(join(process.cwd(), "src/styles/app.css"), "utf8");

it("keeps the By File table in its own scroller with the Verification column and its reason", async () => {
  render(<AsRole role="reviewer"><MemoryRouter initialEntries={["/scans/s1/results"]}><AnnouncerProvider>
    <ResultsView scan={SCAN} results={RESULTS} catalog={CATALOG} onChanged={() => undefined} />
  </AnnouncerProvider></MemoryRouter></AsRole>);
  await userEvent.setup().click(screen.getByRole("tab", { name: /^By File/ }));

  const table = screen.getByRole("table", { name: "By File" });
  // the scroller the stylesheet's container query measures, inside the By File panel
  const scroller = table.parentElement!;
  expect(scroller.classList.contains("dsg-table-container")).toBe(true);
  expect(scroller.closest("#panel-files")).not.toBeNull();
  expect(scroller.closest(".table-scroll")).not.toBeNull();

  // app.css labels cells 2 and 3 and sizes cells 4 and 5 by position (web W136)
  const heads = within(table).getAllByRole("columnheader").map((th) => th.textContent);
  expect(heads.slice(0, 5)).toEqual(["File", "Detected", "Redacted", "Detected vs Redacted", "Verification"]);

  const row = within(table).getAllByRole("row")[2];
  const verification = within(row).getAllByRole("cell")[4];
  expect(verification.textContent).toContain("Not redacted");
  expect(verification.textContent).toContain("Redaction for this file type isn't available yet");
});

it("lays the By File table out by its card's width and hides none of it", () => {
  expect(APP).toMatch(/#panel-files \.dsg-table-container\s*\{\s*container-type:\s*inline-size;\s*\}/);
  const narrow = APP.match(/@container \(max-width: 879px\) \{([\s\S]*?)\n\}/);
  expect(narrow).not.toBeNull();
  expect(narrow![1]).toMatch(/#panel-files table, #panel-files thead, #panel-files tbody, #panel-files tr, #panel-files td \{\s*display: block;/);
  // every #panel-files rule: nothing is removed from view (the header row is clipped, still read out)
  const rules = [...APP.matchAll(/(#panel-files[^{]*)\{([^}]*)\}/g)].map((m) => m[2]);
  expect(rules.length).toBeGreaterThan(4);
  for (const body of rules) expect(body).not.toMatch(/display:\s*none|visibility:\s*hidden/);
});
