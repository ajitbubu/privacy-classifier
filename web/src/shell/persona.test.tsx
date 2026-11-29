/** web W67: persona homes. "/" opens the persona's home; a persona changes nothing else. */
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AsRole } from "../test/asRole";
import { homeOf, PERSONAS, reloadPersona, setPersona } from "./persona";
import { PersonaHome } from "./PersonaHome";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

function openRoot() {
  render(<MemoryRouter initialEntries={["/"]}>
    <Routes><Route path="/" element={<PersonaHome />} /><Route path="*" element={<Where />} /></Routes>
  </MemoryRouter>);
  return screen.getAllByTestId("where").at(-1)?.textContent;
}

// Node's own localStorage global (Node 22+) has no store without a flag: an in-memory one
function memoryStorage(): Storage {
  const items = new Map<string, string>();
  return { get length() { return items.size; }, clear: () => items.clear(), key: (i) => [...items.keys()][i] ?? null,
           getItem: (k) => items.get(k) ?? null, setItem: (k, v) => { items.set(k, String(v)); },
           removeItem: (k) => { items.delete(k); } };
}
beforeEach(() => vi.stubGlobal("localStorage", memoryStorage()));
afterEach(() => { act(() => setPersona(null)); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("persona homes (web W67)", () => {
  it.each(PERSONAS.map((p) => [p.label, p.id, p.home] as const))("%s: / opens %s's home", (_, id, home) => {
    act(() => setPersona(id));
    expect(openRoot()).toBe(home);
  });

  it("with no persona, / opens the Overview", () => {
    expect(openRoot()).toBe("/overview");
    expect(homeOf(null)).toBe("/overview");
  });

  it("is kept in this browser and survives a reload; storage that throws means no persona", () => {
    act(() => setPersona("legal"));
    expect(window.localStorage.getItem("pii-persona")).toBe("legal");
    act(() => reloadPersona());
    expect(openRoot()).toBe("/redaction");
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); } });
    act(() => reloadPersona());
    expect(openRoot()).toBe("/overview");
  });

  it("ignores an unknown stored value", () => {
    window.localStorage.setItem("pii-persona", "ceo");
    act(() => reloadPersona());
    expect(openRoot()).toBe("/overview");
  });

  it("never changes the sidebar's sections, and Lookup stays an admin's under every persona", () => {
    const links = (role: "admin" | "viewer") => {
      const { unmount } = render(<AsRole role={role}><MemoryRouter>
        <Sidebar activeCount={0} open={false} onNavigate={() => {}} /></MemoryRouter></AsRole>);
      const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
      unmount();
      return hrefs;
    };
    const [admin, viewer] = [links("admin"), links("viewer")];
    expect(viewer).not.toContain("/lookup");
    for (const p of PERSONAS) {
      act(() => setPersona(p.id));
      expect(links("admin")).toEqual(admin);
      expect(links("viewer")).toEqual(viewer);
    }
  });

  it("choosing a persona in the top bar opens its home and keeps the choice", async () => {
    render(<AsRole role="viewer"><MemoryRouter initialEntries={["/scans"]}>
      <TopBar menuOpen={false} onMenu={() => {}} onSearch={() => {}} />
      <Routes><Route path="*" element={<Where />} /></Routes>
    </MemoryRouter></AsRole>);
    await userEvent.click(within(screen.getByRole("group", { name: "Viewing as" })).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "Security" }));
    expect(screen.getByTestId("where").textContent).toBe("/detection");
    expect(window.localStorage.getItem("pii-persona")).toBe("security");
  });
});
