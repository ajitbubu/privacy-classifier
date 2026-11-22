import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import "../ds";
import { AsRole } from "../test/asRole";
import { Rail } from "./Rail";

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

describe("Rail", () => {
  // PRD V4
  it("links Scans, marks it current, and announces the active count", () => {
    render(<MemoryRouter initialEntries={["/scans/abc"]}><Rail activeCount={3} /></MemoryRouter>);
    const scans = screen.getByRole("link", { name: /^Scans\s*, 3 active$/ });
    expect(scans.getAttribute("aria-current")).toBe("page");
    expect(scans.getAttribute("href")).toBe("/scans");
  });

  it("shows no count when nothing is active", () => {
    render(<MemoryRouter><Rail activeCount={0} /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Scans" })).toBeTruthy();
  });

  // web W26: Overview is a page now, at the app's root.
  it("links Overview at the root and marks it current only there", () => {
    render(<MemoryRouter initialEntries={["/"]}><Rail activeCount={0} /></MemoryRouter>);
    const overview = screen.getByRole("link", { name: "Overview" });
    expect(overview.getAttribute("href")).toBe("/");
    expect(overview.getAttribute("aria-current")).toBe("page");
  });

  it("shows the items without a page yet without pretending they are links", () => {
    render(<MemoryRouter><Rail activeCount={0} /></MemoryRouter>);
    expect(screen.getAllByRole("link")).toHaveLength(2);
    for (const label of ["Sources", "Findings", "Policies", "Redaction", "Reports"]) {
      const item = screen.getByText(label).closest("[aria-disabled='true']");
      expect(item).not.toBeNull();
      expect(item!.textContent).toContain("not available in this release");
    }
  });

  it("is the design system's Sidebar: a labelled landmark with the product name", () => {
    render(<MemoryRouter><Rail activeCount={0} /></MemoryRouter>);
    const rail = screen.getByRole("complementary", { name: "AI Data Discovery" });
    expect(rail.className).toContain("dsg-sidebar");
    expect(rail.textContent).toContain("ID-PRIVACY®");
    expect(screen.getByRole("navigation", { name: "Primary" })).toBeTruthy();
  });

  it("moves inside the app on a click, without reloading the page", async () => {
    render(
      <MemoryRouter initialEntries={["/somewhere"]}>
        <Rail activeCount={0} />
        <Routes><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>);
    await userEvent.setup().click(screen.getByRole("link", { name: "Scans" }));
    expect(screen.getByTestId("where").textContent).toBe("/scans");
  });

  it("shows who is signed in and a Sign Out button for a browser session", () => {
    render(<AsRole role={null}><MemoryRouter><Rail activeCount={0} /></MemoryRouter></AsRole>);
    expect(screen.getByText("asha")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign Out" })).toBeTruthy();
  });
});
