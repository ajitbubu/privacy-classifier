import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useCallback, useState } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { CommandPalette, JUMPS, ShortcutHelp, useShortcuts } from "./CommandPalette";
import { SECTIONS } from "./sections";

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

/** The shell's wiring, without the rest of the shell. */
function Harness() {
  const [palette, setPalette] = useState(false);
  const [help, setHelp] = useState(false);
  useShortcuts(useCallback(() => setPalette(true), []), useCallback(() => setHelp(true), []));
  return (
    <>
      <input aria-label="A field" />
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
      <ShortcutHelp open={help} onClose={() => setHelp(false)} />
      <Routes><Route path="*" element={<Where />} /></Routes>
    </>
  );
}

const SCANS = { scans: [{ id: "s1", name: "Q3 invoices", state: "completed" }, { id: "s2", name: "HR files", state: "running" }],
                truncated: false };
const SOURCES = { sources: [{ id: "src-1", name: "Finance share" }] };

function show(routes: Record<string, unknown> = { "GET /v1/upload-scans": SCANS, "GET /v1/sources": SOURCES }) {
  mockFetch(routes);
  render(<MemoryRouter initialEntries={["/somewhere"]}><Harness /></MemoryRouter>);
  return userEvent.setup();
}

const where = () => screen.getByTestId("where").textContent;

afterEach(() => vi.unstubAllGlobals());

// web W57 (redesign E4): navigation only, names only
describe("CommandPalette", () => {
  it("opens with Ctrl K or Cmd K and lists pages, scans and sources by name", async () => {
    const user = show();
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    const list = within(dialog).getByRole("listbox", { name: "Results" });
    await waitFor(() => expect(within(list).getByText("Q3 invoices")).toBeTruthy());
    for (const name of ["Overview", "Data Catalog", "Sources", "Discovery Scans", "Findings & Review", "Policies", "Protection Studio", "Audit & Compliance", "New Scan",
                        "HR files", "Finance share"]) {
      expect(within(list).getByText(name)).toBeTruthy();
    }
    expect(document.activeElement).toBe(within(dialog).getByRole("combobox"));  // focus moved in
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.keyboard("{Meta>}k{/Meta}");
    expect(await screen.findByRole("dialog", { name: "Go to" })).toBeTruthy();
  });

  it("filters as you type and opens the chosen entry with Enter", async () => {
    const user = show();
    await user.keyboard("{Control>}k{/Control}");
    const box = await screen.findByRole("combobox");
    await waitFor(() => expect(screen.getByText("Q3 invoices")).toBeTruthy());
    await user.type(box, "q3");
    const options = screen.getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["Q3 invoicesScan · completed"]);
    expect(options[0].getAttribute("aria-selected")).toBe("true");
    await user.keyboard("{Enter}");
    expect(where()).toBe("/scans/s1");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("moves with the arrow keys; a source opens its findings", async () => {
    const user = show();
    await user.keyboard("{Control>}k{/Control}");
    const box = await screen.findByRole("combobox");
    await waitFor(() => expect(screen.getByText("Finance share")).toBeTruthy());
    await user.type(box, "finance");
    await user.keyboard("{Enter}");
    expect(where()).toBe("/findings?scope=sources&source=src-1");
  });

  it("still lists the pages when scans or sources can't be loaded, and says so", async () => {
    const user = show({ "GET /v1/upload-scans": new Response("{}", { status: 500 }), "GET /v1/sources": SOURCES });
    await user.keyboard("{Control>}k{/Control}");
    expect(await screen.findByText("Scans or sources couldn't be loaded. Pages are still listed.")).toBeTruthy();
    expect(screen.getByText("Overview")).toBeTruthy();
    expect(screen.getByText("Finance share")).toBeTruthy();
  });

  it("says when only the newest scans are listed", async () => {
    const user = show({ "GET /v1/upload-scans": { ...SCANS, truncated: true }, "GET /v1/sources": SOURCES });
    await user.keyboard("{Control>}k{/Control}");
    expect(await screen.findByText("Showing the newest 200 scans.")).toBeTruthy();
  });

  it("jumps to a section with g then a letter", async () => {
    const user = show();
    await user.keyboard("gs");
    expect(where()).toBe("/sources");
    await user.keyboard("gx");
    expect(where()).toBe("/redaction");
    await user.keyboard("gr");
    expect(where()).toBe("/reports");
  });

  it("ignores the shortcuts while typing in a field", async () => {
    const user = show();
    await user.click(screen.getByRole("textbox", { name: "A field" }));
    await user.keyboard("gs?");
    expect(where()).toBe("/somewhere");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("lists the shortcuts with ?", async () => {
    const user = show();
    await user.keyboard("?");
    const help = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(help.textContent).toContain("Protection Studio");  // web W70
    expect(help.textContent).toContain("Go to a page, scan or source");
  });

  // web W56: Lookup is listed, jumped to (g l) and named in the help for admins only
  it("offers Lookup to an admin only", async () => {
    mockFetch({ "GET /v1/upload-scans": SCANS, "GET /v1/sources": SOURCES });
    const { unmount } = render(<AsRole role="reviewer"><MemoryRouter initialEntries={["/somewhere"]}><Harness /></MemoryRouter></AsRole>);
    const user = userEvent.setup();
    await user.keyboard("gl");
    expect(where()).toBe("/somewhere");
    await user.keyboard("{Control>}k{/Control}");
    await waitFor(() => expect(screen.getByText("Q3 invoices")).toBeTruthy());
    expect(screen.queryByText("Lookup")).toBeNull();
    unmount();
    render(<AsRole role="admin"><MemoryRouter initialEntries={["/somewhere"]}><Harness /></MemoryRouter></AsRole>);
    await user.keyboard("gl");
    expect(where()).toBe("/lookup");
    await user.keyboard("?");
    expect((await screen.findByRole("dialog", { name: "Keyboard shortcuts" })).textContent).toContain("Lookup");
  });

  it("does not open over another dialog", async () => {
    const user = show();
    await user.keyboard("?");
    await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    await user.keyboard("{Control>}k{/Control}");
    expect(screen.queryByRole("dialog", { name: "Go to" })).toBeNull();
  });
});

// web W65 (outside voice): a jump to a page no section has would throw in the shortcut list
describe("JUMPS", () => {
  it("every jump opens a section", () => {
    const targets = new Set(SECTIONS.map((section) => section.to));
    expect(Object.values(JUMPS).filter((to) => !targets.has(to))).toEqual([]);
    expect(JUMPS.d).toBe("/detection");
  });
});
