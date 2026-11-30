import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AsRole } from "../test/asRole";
import { setPersona } from "./persona";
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

function memoryStorage(): Storage {
  const items = new Map<string, string>();
  return { get length() { return items.size; }, clear: () => items.clear(), key: (i) => [...items.keys()][i] ?? null,
           getItem: (k) => items.get(k) ?? null, setItem: (k, v) => { items.set(k, String(v)); },
           removeItem: (k) => { items.delete(k); } };
}
beforeEach(() => vi.stubGlobal("localStorage", memoryStorage()));
afterEach(() => { act(() => setPersona(null)); vi.unstubAllGlobals(); });

/** The sections' links (the list; New Scan sits under it). */
const sectionLinks = () => [...document.querySelectorAll<HTMLAnchorElement>(".sidebar-list a")];
const hrefs = () => sectionLinks().map((a) => a.getAttribute("href"));

// web W52, W68 (the design system's rail; the Rail's behaviors kept)
describe("Sidebar", () => {
  // PRD V4
  it("links Discovery Scans, marks it current, and announces the active count", () => {
    show("/scans/abc", 3);
    const scans = screen.getByRole("link", { name: /^Discovery Scans\s*, 3 active$/ });
    expect(scans.getAttribute("aria-current")).toBe("page");
    expect(scans.getAttribute("href")).toBe("/scans");
  });

  it("shows no count when nothing is active", () => {
    show("/", 0);
    expect(screen.getByRole("link", { name: "Discovery Scans" })).toBeTruthy();
  });

  // web W67: the Overview has its own address; "/" opens the persona's home
  it("links Overview at /overview and marks it current only there", () => {
    show("/overview");
    expect(screen.getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Sources" }).getAttribute("aria-current")).toBeNull();
  });

  // web W70: the canvas's section names
  it("links every section by the canvas's names, in the shared order with no persona", () => {
    show();
    expect(hrefs()).toEqual(SECTIONS.map((s) => s.to));  // one list, shared with the palette (web W57)
    expect(sectionLinks().map((a) => a.textContent)).toEqual([
      "Overview", "Detection", "Data Catalog", "Findings & Review", "Sources", "Discovery Scans",
      "Protection Studio", "Policies", "Audit & Compliance", "Lookup"]);
  });

  // web W69: a persona orders the rail, home first and marked; nothing added or hidden
  it("puts the persona's home first, marked, and keeps every section", () => {
    act(() => setPersona("engineer"));
    show();
    expect(hrefs()).toEqual(["/sources", "/scans", "/redaction", "/inventory", "/detection", "/overview",
      "/findings", "/reports", "/policies", "/lookup"]);
    expect(screen.getByRole("link", { name: "Sources , your home" })).toBeTruthy();
    expect([...hrefs()].sort()).toEqual(SECTIONS.map((s) => s.to).sort());
  });

  // web W63: a viewer sees the Data Catalog, and still not Lookup
  it("shows the Data Catalog to a viewer, without Lookup", () => {
    render(<AsRole role="viewer"><MemoryRouter>
      <Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
    expect(screen.getByRole("link", { name: "Data Catalog" }).getAttribute("href")).toBe("/inventory");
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

  // web W73: the Sentinel sidebar: the role over the sections, New Scan at the foot
  it("is the primary navigation: the role, the sections, then New Scan", () => {
    act(() => setPersona("dpo"));
    render(<AsRole role="reviewer"><MemoryRouter><Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
    const nav = screen.getByRole("navigation", { name: "Primary" });
    expect(nav.textContent?.startsWith("DPO / Privacy Analyst")).toBe(true);
    expect(within(nav).getByRole("link", { name: "New Scan" }).getAttribute("href")).toBe("/scans/new");
  });

  it("moves inside the app on a click, and tells the shell (which closes the phone menu)", async () => {
    const onNavigate = vi.fn();
    show("/somewhere", 0, onNavigate);
    await userEvent.setup().click(screen.getByRole("link", { name: "Discovery Scans" }));
    expect(screen.getByTestId("where").textContent).toBe("/scans");
    expect(onNavigate).toHaveBeenCalledOnce();
  });
});
