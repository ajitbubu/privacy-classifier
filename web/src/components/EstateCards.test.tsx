import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import "../ds";
import { overviewData } from "../test/overview";
import { bySize, EstateCards, redactedPct, share } from "./EstateCards";

function renderCards(extra = {}) {
  return render(<MemoryRouter><EstateCards data={overviewData(extra)} /></MemoryRouter>);
}

async function pickShape() {
  const user = userEvent.setup();
  await user.click(within(screen.getByRole("group", { name: "Group objects by" })).getByRole("button"));
  await user.click(await screen.findByRole("option", { name: "By shape" }));
}

const rows = (label: string) =>
  within(screen.getByRole("list", { name: label })).getAllByRole("listitem").map((li) => li.textContent);

// web W111: the user's dashboard picture, with only what the app records
describe("EstateCards", () => {
  it("lists connected sources by type with counts and shares", () => {
    renderCards();
    const card = screen.getByRole("region", { name: "Data Sources" });
    expect(card.textContent).toMatch(/Connected Sources2/);
    expect(card.textContent).toMatch(/Source Types2/);
    expect(rows("Connected sources by type")).toEqual(["Relational Databases150%", "File Storage & Content150%"]);
    expect(within(card).getByRole("link", { name: "View Data Sources" }).getAttribute("href")).toBe("/sources");
  });

  it("never lists a source type that has nothing connected", () => {
    renderCards({ source_families: [] });
    expect(screen.getByText("No source is connected yet. Uploads are counted in the other cards.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Data Lake|Warehouse|Streaming/);
  });

  // web W117 (08a): objects by type by default, by shape on request
  it("groups objects by type, or by shape, and says how many came from sources and uploads", async () => {
    renderCards();
    const card = screen.getByRole("region", { name: "Data Objects" });
    expect(rows("Objects by type")).toEqual(["Tables3067%", "Files1329%", "Mailboxes24%"]);
    expect(card.textContent).toMatch(/Objects45Types3/);
    expect(within(card).getByRole("link", { name: "View Data Objects" }).getAttribute("href")).toBe("/inventory?tab=objects");
    await pickShape();
    expect(card.textContent).toMatch(/Objects45Shapes3/);
    // web W116: largest first, not in the shapes' own order
    expect(rows("Objects by shape")).toEqual(["Structured3067%", "Unstructured1022%", "Semi-Structured511%"]);
    expect(card.textContent).toContain("40 in connected sources (tables, collections, files, mailboxes), 5 uploaded files.");
  });

  it("counts categories in uploads or in sources, never both added (web K15)", async () => {
    renderCards();
    // web W117 (08a): in uploads, found with the share of it redacted
    expect(rows("Found by category, items in uploads").slice(0, 3))
      .toEqual(["PI · Personal1080% redacted", "PFI · Financial250% redacted", "PHI · Health0—"]);
    expect(screen.getByRole("region", { name: "Sensitive Data by Category" }).textContent)
      .toMatch(/Items Found12Redacted75%Awaiting Review2/);
    await userEvent.setup().click(screen.getByRole("tab", { name: "Connected Sources" }));
    expect(rows("Found by category, values in connected sources").slice(0, 3))
      .toEqual(["PI · Personal2065%", "PFI · Financial1032%", "Credentials13%"]);
    const card = screen.getByRole("region", { name: "Sensitive Data by Category" });
    expect(card.textContent).toMatch(/Values Found31/);  // 20 + 10 + 1, not 31 + 12
    expect(within(card).getByRole("link", { name: "View All Types" }).getAttribute("href")).toBe("/findings?scope=sources");
  });

  it("shows how far objects were read, sampled apart from read in full", () => {
    renderCards();
    const card = screen.getByRole("region", { name: "Discovery Coverage" });
    expect(card.textContent).toMatch(/Read in Full80%/);  // 36 of 45
    expect(rows("Objects by how far they were read")).toEqual([
      "Read in full3680%", "Sampled49%", "Partly read or column names only37%",
      "Not read (failed or not scanned)24%"]);
    expect(card.textContent).toContain('Not read in full is never "no personal data".');
  });

  // web W116 (data display): bars, not rings or a gauge; a bar as long as its share of the total
  it("draws every part as a bar as long as its share, and coverage as one split bar", async () => {
    const { container } = renderCards();
    await pickShape();
    expect(container.querySelector("svg circle, svg path.es-gauge-part")).toBeNull();
    const bars = (label: string) => [...within(screen.getByRole("list", { name: label }))
      .getAllByRole("listitem")].map((li) => li.querySelector<HTMLElement>(".es-bar > span")!.style.width);
    expect(bars("Objects by shape")).toEqual([`${(30 * 100) / 45}%`, `${(10 * 100) / 45}%`, `${(5 * 100) / 45}%`]);
    expect(bars("Connected sources by type")).toEqual(["50%", "50%"]);
    const split = [...container.querySelectorAll<HTMLElement>(".es-split > span")].map((s) => s.style.width);
    expect(split).toEqual([`${3600 / 45}%`, `${400 / 45}%`, `${300 / 45}%`, `${200 / 45}%`]);
  });

  // web W117: found and redacted on one scale, both shares of everything found
  it("draws a category's found and redacted as two bars on one scale", () => {
    renderCards();
    const pi = within(screen.getByRole("list", { name: "Found by category, items in uploads" })).getAllByRole("listitem")[0];
    expect([...pi.querySelectorAll<HTMLElement>(".es-bar--two > span")].map((b) => b.style.width))
      .toEqual([`${1000 / 12}%`, `${800 / 12}%`]);
    expect(within(screen.getByRole("region", { name: "Discovery Coverage" })).getByRole("link", { name: "View Scans" })
      .getAttribute("href")).toBe("/scans");
  });

  it("rounds the share redacted down, never to 100% while one item is left", () => {
    expect([redactedPct(0, 0), redactedPct(1000, 999), redactedPct(10_000, 9_999), redactedPct(3, 3), redactedPct(3, 1)])
      .toEqual(["—", "99.9%", "99.9%", "100%", "33.3%"]);
  });

  // web W118: each bar's value and share on hover, the same as written beside it
  it("shows each bar's value on hover, and opens a tip at the right end leftwards", () => {
    const { container } = renderCards();
    const tips = (label: string) => [...within(screen.getByRole("list", { name: label })).getAllByRole("listitem")]
      .map((li) => li.getAttribute("data-tip"));
    expect(tips("Connected sources by type")).toEqual(["Relational Databases: 1 · 50%", "File Storage & Content: 1 · 50%"]);
    expect(tips("Found by category, items in uploads")[0]).toBe("PI · Personal: 10 found, 8 redacted (80%)");
    const parts = [...container.querySelectorAll<HTMLElement>(".es-split > span")];
    expect(parts.map((p) => [p.getAttribute("data-tip"), p.className])).toEqual([
      ["Read in full: 36 · 80%", "tip-start"], ["Sampled: 4 · 9%", "tip-end"],
      ["Partly read or column names only: 3 · 7%", "tip-end"], ["Not read (failed or not scanned): 2 · 4%", "tip-end"]]);
  });

  it("sorts largest first and keeps the given order for a tie", () => {
    expect(bySize([{ k: "a", count: 1 }, { k: "b", count: 3 }, { k: "c", count: 1 }]).map((r) => r.k)).toEqual(["b", "a", "c"]);
  });

  it("writes small shares as <1%, never 0% for some", () => {
    expect([share(0, 10), share(1, 1000), share(1, 3), share(5, 0)]).toEqual(["0%", "<1%", "33%", "0%"]);
  });
});
