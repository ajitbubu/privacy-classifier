import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { SourceView } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { SessionContext } from "../session/SessionGate";
import { mockFetch } from "../test/mockApi";
import { CONNECTORS, jobFile, NOT_AVAILABLE, slug, Sources } from "./Sources";

function source(id: string, extra: Partial<SourceView> = {}): SourceView {
  return { id, name: `src-${id}`, kind: "fs", created_ms: 1, status: "ok",
           latest_run: { status: "completed", error_code: null, started_ms: Date.now(), finished_ms: Date.now(), kind: null },
           schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7 },
           next_run_ms: null, assets_scanned: 12, values: 31, top_category: "pi", risk: "high", packs: ["GDPR", "HIPAA"],
           folder_source: false, scan_requested: false, ...extra };
}

function renderPage(role: "viewer" | "reviewer" | "admin" | null = null) {
  const session = { actor: "alex", signed_in_with: "session" as const, role, csrf: null, expires_ms: null };
  return render(
    <SessionContext.Provider value={{ session, signOut: async () => {} }}>
      <MemoryRouter><AnnouncerProvider><Sources /></AnnouncerProvider></MemoryRouter>
    </SessionContext.Provider>);
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

afterEach(() => vi.unstubAllGlobals());

describe("Sources", () => {
  // web W22
  it("lists connected sources with their state and a way to their findings", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("a"), source("b", { status: "failing",
      latest_run: { status: "failed", error_code: "source_unreachable", started_ms: 1, finished_ms: 2, kind: null } })] } });
    renderPage();
    const table = await screen.findByRole("table", { name: "Connected sources" });
    const [, ok, bad] = within(table).getAllByRole("row");
    expect(ok.textContent).toContain("Working");
    expect(ok.textContent).toContain("Every day");
    expect(bad.textContent).toContain("Last run failed");
    expect(within(ok).getByRole("link", { name: "Findings in src-a" }).getAttribute("href"))
      .toBe("/findings?scope=sources&source=a");
    expect(screen.getByText("1 working normally. 1 needs you to fix a connection problem.")).toBeTruthy();
  });

  // web K13: only connectors this release has; the rest are named as not available.
  it("offers only the connectors that exist", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage();
    const section = await screen.findByRole("region", { name: /Connect Another Source/ });
    expect(within(section).getAllByRole("button")).toHaveLength(CONNECTORS.length);
    expect(within(section).getByRole("button", { name: /PostgreSQL, MySQL or MariaDB/ })).toBeTruthy();
    expect(NOT_AVAILABLE).not.toContain("MySQL"); // gap T57
    expect(section.textContent).toContain(`Not available in this release: ${NOT_AVAILABLE.join(", ")}.`);
  });

  // web W24 waits for its security review: no credential is typed into the page; the only
  // field is the source's name (canvas 02b: Add Source With a Job File, two steps).
  it("gives a job file to connect a source, with no field for a secret", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add Source" }));
    const drawer = await screen.findByRole("dialog", { name: "Add a Source" });
    expect(drawer.textContent).toContain("Step 1 of 2");
    await user.click(within(drawer).getByRole("button", { name: "Connect PostgreSQL, MySQL or MariaDB" }));
    expect(screen.getByRole("dialog", { name: "Add PostgreSQL, MySQL or MariaDB With a Job File" }).textContent).toContain("Step 2 of 2");
    const name = within(drawer).getByRole("textbox", { name: "Source name" });
    expect(within(drawer).getAllByRole("textbox")).toEqual([name]);
    await user.clear(name);
    await user.type(name, "Finance DB");
    const yaml = within(drawer).getByLabelText("Job file for PostgreSQL, MySQL or MariaDB");
    expect(yaml.textContent).toContain('name: "Finance DB"');
    expect(yaml.textContent).toContain("kind: sql");
    expect(yaml.textContent).toContain("url_secret: /run/secrets/");
    expect(yaml.textContent).toContain("mysql://"); // gap T57
    expect(drawer.textContent).toContain("Job file · finance-db.yaml");
    expect(drawer.textContent).toContain("privacy-scan sources test --job finance-db.yaml");
    await user.click(within(drawer).getByRole("button", { name: "Back" }));
    expect(screen.getByRole("dialog", { name: "Add a Source" })).toBeTruthy();
  });

  it("shows a connected source's job file template, and filters the list by name", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("a"), source("b", { name: "payroll", kind: "sql" })] } });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByRole("searchbox", { name: "Search connected sources" }), "pay");
    const table = screen.getByRole("table", { name: "Connected sources" });
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    await user.click(within(table).getByRole("button", { name: "View job file for payroll" }));
    const drawer = screen.getByRole("dialog", { name: "Job File for payroll" });
    expect(within(drawer).getByLabelText("Job file for PostgreSQL, MySQL or MariaDB").textContent).toContain('name: "payroll"');
    expect(within(drawer).queryAllByRole("textbox")).toHaveLength(0);
  });

  it("quotes any source name so the job file stays valid", () => {
    const sql = CONNECTORS.find((c) => c.kind === "sql")!;
    expect(jobFile(sql, 'a "b": c')).toContain('name: "a \\"b\\": c"');
    expect(slug("  Finance Share!! ")).toBe("finance-share");
  });

  // gap T59: an administrator picks a folder on the scanning machine, one level at a time,
  // and scans it in place; the name follows the folder until it is typed.
  it("scans a folder on this server where it is", async () => {
    const listings = [
      { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      { path: "/srv", parent: null, supported_files: 0, truncated: false,
        folders: [{ name: "Finance Share", path: "/srv/Finance Share" }] },
      { path: "/srv/Finance Share", parent: "/srv", supported_files: 7, truncated: true, folders: [] },
    ];
    let created: unknown = null;
    const fetchMock = mockFetch({
      "GET /v1/sources": { sources: [] },
      "GET /v1/folders": () => listings.shift(),
      "POST /v1/folder-sources": (init: RequestInit) => { created = JSON.parse(String(init.body)); return { ...(created as object) }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Scan a Folder" }));
    const drawer = await screen.findByRole("dialog", { name: "Scan a Folder on This Server" });
    const scan = within(drawer).getByRole("button", { name: "Scan This Folder" });
    expect(scan.hasAttribute("disabled")).toBe(true);  // no folder chosen yet
    await user.click(await within(drawer).findByRole("button", { name: "/srv" }));
    await user.click(await within(drawer).findByRole("button", { name: "Finance Share" }));
    expect(await within(drawer).findByText(/7 files here of a type the scanner reads/)).toBeTruthy();
    expect(drawer.textContent).toContain("not every subfolder is shown");
    expect(drawer.textContent).toContain("No subfolders here.");
    expect((within(drawer).getByRole("textbox", { name: "Source name" }) as HTMLInputElement).value).toBe("finance-share");
    const urls = fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/v1/folders"));
    expect(urls).toEqual(["/api/v1/folders", "/api/v1/folders?path=%2Fsrv", "/api/v1/folders?path=%2Fsrv%2FFinance+Share"]);
    await user.click(within(drawer).getByRole("button", { name: "Scan This Folder" }));
    expect(created).toEqual({ name: "finance-share", path: "/srv/Finance Share", scan_now: true, interval_minutes: null });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says why a folder can't be scanned, with its fix", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [] },
      "GET /v1/folders": { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      "POST /v1/folder-sources": () => json(409, { detail: "source_name_taken" }),
    });
    renderPage("admin");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Scan a Folder" }));
    const drawer = await screen.findByRole("dialog", { name: "Scan a Folder on This Server" });
    await user.click(await within(drawer).findByRole("button", { name: "/srv" }));
    const name = within(drawer).getByRole("textbox", { name: "Source name" });
    await user.clear(name);
    await user.type(name, "has space");
    expect(within(drawer).getByRole("button", { name: "Scan This Folder" }).hasAttribute("disabled")).toBe(true);
    await user.clear(name);
    await user.type(name, "srv");
    await user.click(within(drawer).getByRole("button", { name: "Scan This Folder" }));
    expect((await within(drawer).findByRole("alert")).textContent).toContain("A source already has that name.");
  });

  // gap T59: Scan Now on a folder source (not on a job-file source), off while one is asked for.
  it("asks for a folder source to be scanned now", async () => {
    let asked = 0;
    mockFetch({
      "GET /v1/sources": { sources: [source("f", { folder_source: true }), source("r", { folder_source: true, scan_requested: true }),
                                     source("j")] },
      "POST /v1/folder-sources/src-f/scan": () => { asked += 1; return { requested: true }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    const table = await screen.findByRole("table", { name: "Connected sources" });
    await user.click(within(table).getByRole("button", { name: "Scan src-f now" }));
    expect(asked).toBe(1);
    expect(within(table).getByRole("button", { name: "Scan src-r now" }).hasAttribute("disabled")).toBe(true);
    expect(within(table).getByText("Scan requested")).toBeTruthy();
    expect(within(table).queryByRole("button", { name: "View job file for src-f" })).toBeNull();
    expect(within(table).getByRole("button", { name: "View job file for src-j" })).toBeTruthy();
    expect(table.textContent).toContain("chosen in this app");
  });

  it("offers folder scanning to an administrator only", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("f", { folder_source: true })] } });
    renderPage("reviewer");
    const button = await screen.findByRole("button", { name: "Scan a Folder" });
    expect(button.hasAttribute("disabled")).toBe(true);
    expect(screen.getByText("Scanning a folder on this server needs an administrator.")).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Connected sources" });
    expect(within(table).getByRole("button", { name: "Scan src-f now" }).hasAttribute("disabled")).toBe(true);
  });

  it("writes every template as a job the scanner accepts: version, name, source kind", () => {
    for (const c of CONNECTORS) {
      expect(c.template.startsWith("version: 1\nname: ")).toBe(true);
      expect(c.template).toContain(`  kind: ${c.kind}\n`);
      expect(c.template).not.toMatch(/password:|secret: [^/]/);  // secrets are file paths only
    }
  });
});
