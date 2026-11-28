import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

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

  it("links Overview at the root and marks it current only there", () => {
    show("/");
    expect(screen.getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Sources" }).getAttribute("aria-current")).toBeNull();
  });

  it("links every section, in the shared order", () => {
    show();
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual(["/", "/sources", "/scans", "/findings", "/policies", "/redaction", "/reports"]);
    expect(links).toEqual(SECTIONS.map((s) => s.to));  // one list, shared with the palette (web W57)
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
