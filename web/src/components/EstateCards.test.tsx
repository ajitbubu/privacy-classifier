import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import "../ds";
import { overviewData } from "../test/overview";
import { EstateCards, share } from "./EstateCards";

function renderCards(extra = {}) {
  return render(<MemoryRouter><EstateCards data={overviewData(extra)} /></MemoryRouter>);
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

  it("shapes objects and says how many came from sources and uploads", () => {
    renderCards();
    const card = screen.getByRole("region", { name: "Data Objects" });
    expect(rows("Objects by shape")).toEqual(["Structured3067%", "Semi-Structured511%", "Unstructured1022%"]);
    expect(card.textContent).toContain("67%Structured");
    expect(card.textContent).toContain("40 in connected sources (tables, collections, files, mailboxes), 5 uploaded files.");
  });

  it("counts categories in uploads or in sources, never both added (web K15)", async () => {
    renderCards();
    expect(rows("Found by category, items in uploads")[0]).toBe("PI · Personal1083%");
    expect(screen.getByRole("region", { name: "Sensitive Data by Category" }).textContent).toMatch(/Items Found12/);
    await userEvent.setup().click(screen.getByRole("tab", { name: "Connected Sources" }));
    expect(rows("Found by category, values in connected sources").slice(0, 3))
      .toEqual(["PI · Personal2065%", "PHI · Health00%", "PFI · Financial1032%"]);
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

  it("writes small shares as <1%, never 0% for some", () => {
    expect([share(0, 10), share(1, 1000), share(1, 3), share(5, 0)]).toEqual(["0%", "<1%", "33%", "0%"]);
  });
});
