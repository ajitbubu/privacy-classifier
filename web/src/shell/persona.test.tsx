/** web W67, W69: personas. "/" opens the persona's home; the sidebar takes its order; nothing is
 *  hidden and no permission changes. */
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AsRole } from "../test/asRole";
import { homeOf, PERSONAS, reloadPersona, setPersona } from "./persona";
import { SECTIONS } from "./sections";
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

describe("personas (web W67, W69)", () => {
  // the canvas's Sentinel homes, mapped to this app's sections
  it.each([["cpo", "/overview"], ["dpo", "/findings"], ["steward", "/inventory"], ["engineer", "/sources"],
           ["auditor", "/reports"]] as const)("%s: / opens %s", (id, home) => {
    act(() => setPersona(id));
    expect(openRoot()).toBe(home);
  });

  it("orders every section once for each persona, Lookup (admins only) never first", () => {
    for (const p of PERSONAS) {
      expect([...p.order].sort()).toEqual(SECTIONS.map((s) => s.key).sort());
      expect(p.order[0]).not.toBe("lookup");
    }
  });

  it("with no persona, / opens the Overview", () => {
    expect(openRoot()).toBe("/overview");
    expect(homeOf(null)).toBe("/overview");
  });

  it("is kept in this browser and survives a reload; storage that throws means no persona", () => {
    act(() => setPersona("auditor"));
    expect(window.localStorage.getItem("pii-persona")).toBe("auditor");
    act(() => reloadPersona());
    expect(openRoot()).toBe("/reports");
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); } });
    act(() => reloadPersona());
    expect(openRoot()).toBe("/overview");
  });

  it("ignores an unknown stored value, one from before web W69 too", () => {
    window.localStorage.setItem("pii-persona", "legal");
    act(() => reloadPersona());
    expect(openRoot()).toBe("/overview");
  });

  it("never adds or hides a section, and Lookup stays an admin's under every persona", () => {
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
      expect(links("admin").sort()).toEqual([...admin].sort());
      expect(links("viewer").sort()).toEqual([...viewer].sort());
    }
  });

  it("choosing a persona in the top bar opens its home and keeps the choice", async () => {
    render(<AsRole role="viewer"><MemoryRouter initialEntries={["/scans"]}>
      <TopBar menuOpen={false} onMenu={() => {}} onSearch={() => {}} />
      <Routes><Route path="*" element={<Where />} /></Routes>
    </MemoryRouter></AsRole>);
    await userEvent.click(within(screen.getByRole("group", { name: "Viewing as" })).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "Data / Platform Engineer" }));
    expect(screen.getByTestId("where").textContent).toBe("/sources");
    expect(window.localStorage.getItem("pii-persona")).toBe("engineer");
  });
});
