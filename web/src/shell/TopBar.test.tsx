import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AsRole } from "../test/asRole";
import { setPersona } from "./persona";
import { applyTheme, readChoice } from "./theme";
import { TopBar } from "./TopBar";

// Node's own localStorage global has no store without a flag: an in-memory one (as Notices.test).
function memoryStorage(): Storage {
  const items = new Map<string, string>();
  return { get length() { return items.size; }, clear: () => items.clear(), key: (i) => [...items.keys()][i] ?? null,
           getItem: (k) => items.get(k) ?? null, setItem: (k, v) => { items.set(k, String(v)); },
           removeItem: (k) => { items.delete(k); } };
}

function systemPrefersDark(dark: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: dark && query.includes("dark"), media: query,
    addEventListener: () => {}, removeEventListener: () => {},
  }));
}

const show = (path = "/scans/abc", menuOpen = false, onMenu = () => {}, onSearch = () => {}) => render(
  <AsRole role={null}><MemoryRouter initialEntries={[path]}>
    <TopBar menuOpen={menuOpen} onMenu={onMenu} onSearch={onSearch} />
  </MemoryRouter></AsRole>);

beforeEach(() => {
  vi.stubGlobal("localStorage", memoryStorage());
  systemPrefersDark(false);
  delete document.documentElement.dataset.theme;
});
afterEach(() => vi.unstubAllGlobals());

// web W52, W58
describe("TopBar", () => {
  // web W69: the persona's action, except on its own page
  it("offers the persona's action, and not on the page it opens", () => {
    act(() => setPersona("dpo"));
    const { unmount } = show("/scans");
    expect(screen.getByRole("link", { name: "Review Findings" }).getAttribute("href")).toBe("/findings");
    unmount();
    show("/findings");
    expect(screen.queryByRole("link", { name: "Review Findings" })).toBeNull();
    act(() => setPersona(null));
  });

  it("switches the theme on the design system's attribute and keeps the choice", async () => {
    show();
    const user = userEvent.setup();
    const group = screen.getByRole("group", { name: "Theme" });
    expect(screen.getByRole("button", { name: "System" }).getAttribute("aria-pressed")).toBe("true");
    await user.click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.getByRole("button", { name: "Dark" }).getAttribute("aria-pressed")).toBe("true");
    expect(window.localStorage.getItem("pii-theme")).toBe("dark");
    await user.click(screen.getByRole("button", { name: "Light" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(group).toBeTruthy();
  });

  it("follows the system under System", () => {
    systemPrefersDark(true);
    applyTheme(readChoice());
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("still works when storage throws (a private window): the system's choice, no error", async () => {
    const throwing = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
    vi.stubGlobal("localStorage", throwing);
    expect(readChoice()).toBe("system");
    show();
    await userEvent.setup().click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("shows who is signed in, with Sign Out, for a browser session", () => {
    show();
    expect(screen.getByText("asha")).toBeTruthy();  // the design system's UserPill
    expect(screen.getByRole("button", { name: "Sign Out" })).toBeTruthy();
  });

  // web W57
  it("opens the command palette from its search button", async () => {
    const onSearch = vi.fn();
    show("/", false, () => {}, onSearch);
    const search = screen.getByRole("button", { name: /^Search/ });
    expect(search.getAttribute("aria-keyshortcuts")).toBe("Control+K Meta+K");
    await userEvent.setup().click(search);
    expect(onSearch).toHaveBeenCalledOnce();
  });

  it("opens the sidebar from the menu button on a phone", async () => {
    const onMenu = vi.fn();
    show("/", false, onMenu);
    const menu = screen.getByRole("button", { name: "Menu" });
    expect(menu.getAttribute("aria-expanded")).toBe("false");
    expect(menu.getAttribute("aria-controls")).toBe("app-sidebar");
    await userEvent.setup().click(menu);
    expect(onMenu).toHaveBeenCalledOnce();
  });
});
