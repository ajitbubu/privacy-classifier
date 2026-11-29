import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AsRole } from "../test/asRole";
import { SECTIONS } from "./sections";
import { Sidebar } from "./Sidebar";

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

const show = (path = "/", activeCount = 0, onNavigate = () => {}) => render(
  <MemoryRouter initialEntries={[path]}>
    <Sidebar activeCount={activeCount} open={false} onNavigate={onNavigate} />
    <Routes><Route path="*" element={<Where />} /></Routes>
  </MemoryRouter>);

// web W52 (replaces the Rail; its behaviors kept)
describe("Sidebar", () => {
  // PRD V4
  it("links Scans, marks it current, and announces the active count", () => {
    show("/scans/abc", 3);
    const scans = screen.getByRole("link", { name: /^Scans\s*, 3 active$/ });
    expect(scans.getAttribute("aria-current")).toBe("page");
    expect(scans.getAttribute("href")).toBe("/scans");
  });

  it("shows no count when nothing is active", () => {
    show("/", 0);
    expect(screen.getByRole("link", { name: "Scans" })).toBeTruthy();
  });

  // web W67: the Overview has its own address; "/" opens the persona's home
  it("links Overview at /overview and marks it current only there", () => {
    show("/overview");
    expect(screen.getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Sources" }).getAttribute("aria-current")).toBeNull();
  });

  it("links every section, in the shared order", () => {
    show();
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    // web W64: Overview, the Detection group, the Redaction group, then the rest
    expect(links).toEqual(["/overview", "/detection", "/inventory", "/findings", "/sources", "/scans", "/redaction", "/policies", "/reports", "/lookup"]);
    expect(links).toEqual(SECTIONS.map((s) => s.to));  // one list, shared with the palette (web W57)
  });

  // web W64: detection and redaction kept apart, each list named by its heading
  it("groups detection and redaction sections under their headings", () => {
    show();
    const detection = screen.getByRole("list", { name: "Detection" });
    const redaction = screen.getByRole("list", { name: "Redaction" });
    const hrefs = (list: HTMLElement) =>
      [...list.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(hrefs(detection)).toEqual(["/detection", "/inventory", "/findings", "/sources", "/scans"]);
    expect(hrefs(redaction)).toEqual(["/redaction"]);
  });

  // web W63: a viewer sees Inventory, and still not Lookup
  it("shows Inventory to a viewer, without Lookup", () => {
    render(<AsRole role="viewer"><MemoryRouter>
      <Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
    expect(screen.getByRole("link", { name: "Inventory" }).getAttribute("href")).toBe("/inventory");
    expect(screen.queryByRole("link", { name: "Lookup" })).toBeNull();
  });

  // web W56: Lookup is an admin's, as the API
  it("shows Lookup to an admin only", () => {
    const { unmount } = render(<AsRole role="reviewer"><MemoryRouter>
      <Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
    expect(screen.queryByRole("link", { name: "Lookup" })).toBeNull();
    unmount();
    render(<AsRole role="admin"><MemoryRouter>
      <Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
    expect(screen.getByRole("link", { name: "Lookup" }).getAttribute("href")).toBe("/lookup");
  });

  it("is the main navigation landmark, with the product name", () => {
    show();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(nav.textContent).toContain("ID-PRIVACY®");
    expect(nav.textContent).toContain("AI Data Discovery");
  });

  it("moves inside the app on a click, and tells the shell (which closes the phone menu)", async () => {
    const onNavigate = vi.fn();
    show("/somewhere", 0, onNavigate);
    await userEvent.setup().click(screen.getByRole("link", { name: "Scans" }));
    expect(screen.getByTestId("where").textContent).toBe("/scans");
    expect(onNavigate).toHaveBeenCalledOnce();
  });
});
