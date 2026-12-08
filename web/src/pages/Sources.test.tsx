import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { SourceView } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { SessionContext } from "../session/SessionGate";
import { mockFetch } from "../test/mockApi";
import { assetCount, CONNECTORS, jobFile, NOT_AVAILABLE, problemOf, queuedText, slug, Sources } from "./Sources";

function source(id: string, extra: Partial<SourceView> = {}): SourceView {
  return { id, name: `src-${id}`, kind: "fs", created_ms: 1, status: "ok",
           latest_run: { status: "completed", error_code: null, started_ms: Date.now(), finished_ms: Date.now(), kind: null },
           latest_test: null,
           last_completed_ms: Date.now(),
           schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7, at: null },
           next_run_ms: null, assets_scanned: 12, values: 31, top_category: "pi", risk: "high", packs: ["GDPR", "HIPAA"],
           folder_source: false, scan_requested: false, saved_source: false, job_file: false,
           scheduler_running: false, schedule_on: null, ...extra };
}

function renderPage(role: "viewer" | "reviewer" | "admin" | null = null) {
  const session = { actor: "alex", signed_in_with: "session" as const, role, csrf: null, expires_ms: null };
  return render(
    <SessionContext.Provider value={{ session, signOut: async () => {} }}>
      <MemoryRouter><AnnouncerProvider><Sources /></AnnouncerProvider></MemoryRouter>
    </SessionContext.Provider>);
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

/** web W88: the connected sources are on the page, first. */
async function connections() {
  return screen.findByRole("table", { name: "Connected sources" });
}

/** web W99: a row's "⋯" menu, opened. */
async function rowMenu(table: HTMLElement, name: string) {
  await userEvent.setup().click(within(table).getByRole("button", { name: `More actions for ${name}` }));
  return screen.getByRole("menu", { name: `More actions for ${name}` });
}

/** web W91: the connector catalog is on the page, below the connected sources. */
async function catalog() {
  await screen.findByRole("region", { name: "Available Connectors" });
}

afterEach(() => vi.unstubAllGlobals());

describe("Sources", () => {
  // web W22
  it("lists connected sources with their state and a way to their findings", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("a"), source("b", { status: "failing",
      latest_run: { status: "failed", error_code: "source_unreachable", started_ms: 1, finished_ms: 2, kind: null } })] } });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Connected Sources · 2" })).toBeTruthy();
    const table = await connections();
    const [, ok, bad] = within(table).getAllByRole("row");
    expect(ok.textContent).toContain("Connected");  // web W99: the canvas's words
    expect(ok.textContent).toContain("Every day");
    expect(bad.textContent).toContain("Can't reach");
    expect(within(await rowMenu(table, "src-a")).getByRole("menuitem", { name: "Findings" }).getAttribute("href"))
      .toBe("/findings?scope=sources&source=a");
    expect(screen.getByText("1 working normally. 1 needs you to fix a connection problem.")).toBeTruthy();
  });

  it("labels a partial latest run without calling it connected or failed", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("sap", { kind: "s4hana", status: "partial",
      latest_run: { status: "partial", error_code: null, started_ms: Date.now(), finished_ms: Date.now(), kind: "full" } })] } });
    render(<Sources />);
    const row = (await screen.findByRole("table", { name: "Connected sources" })).querySelector("tbody tr");
    expect(row?.textContent).toContain("Partial scan");
    expect(row?.textContent).not.toContain("Connected");
    expect(row?.textContent).not.toContain("failed");
  });

  it("shows the latest explicit connection probe with its time", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("sap", { kind: "s4hana",
      latest_test: { ok: false, created_ms: Date.now() - 60_000 } })] } });
    renderPage();
    const row = (await connections()).querySelector("tbody tr");
    expect(row?.textContent).toContain("Connection test failed");
    expect(row?.textContent).toContain("1 min ago");
  });

  it("shows the last fully completed scan when the latest run is partial", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("sap", { kind: "s4hana", status: "partial",
      latest_run: { status: "partial", error_code: null, started_ms: Date.now(), finished_ms: Date.now(), kind: "full" },
      last_completed_ms: Date.now() - 3_600_000 })] } });
    renderPage();
    const row = (await connections()).querySelector("tbody tr");
    expect(row?.textContent).toContain("Last completed scan");
    expect(row?.textContent).toContain("1 h ago");
  });

  // web K13: only connectors this release has; the rest are named as not available.
  // web W42: each a card with its category, what it reads, its state and one action.
  it("offers only the connectors that exist, as a catalog", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("p", { name: "payroll", kind: "sql" })] } });
    renderPage();
    await catalog();
    const section = await screen.findByRole("region", { name: "Available Connectors" });
    const cards = [...section.querySelectorAll<HTMLElement>(".src-cat-card")];
    expect(cards).toHaveLength(CONNECTORS.length);
    expect(within(section).getAllByRole("button", { name: /^(Set up|Configure|View job file for) / })).toHaveLength(CONNECTORS.length);
    const salesforce = cards.find((c) => c.textContent?.includes("Salesforce"))!;
    expect(salesforce.textContent).toContain("CRM");
    expect(salesforce.textContent).toContain("Available");
    for (const [name, category] of [["Outreach", "CRM"], ["Slack", "Chat"], ["Highspot", "Content"],
                                    ["Firebase", "Database"], ["SAP S/4HANA", "Database"],
                                    ["SAP SuccessFactors", "HR"], ["SAP ECC / S/4 tables (RFC)", "Database"]]) {  // gap T98-T103, T105
      const card = cards.find((c) => c.textContent?.includes(name))!;
      expect(card.textContent).toContain(category);
      expect(card.textContent).toContain("Available");
    }
    const hubspot = cards.find((c) => c.textContent?.includes("HubSpot"))!;  // gap T97
    expect(hubspot.textContent).toContain("CRM");
    expect(hubspot.textContent).toContain("Available");
    const sql =cards.find((c) => c.textContent?.includes("PostgreSQL"))!;
    expect(sql.textContent).toContain("payroll · Connected");  // its one connection and its state
    // gap T104: SAP HANA has its own card (the SAP logo), the SQL form with its engine chosen
    const hana = cards.find((c) => c.querySelector(".src-cat-name")?.textContent === "SAP HANA")!;
    expect(hana.textContent).toContain("Database");
    expect(hana.textContent).toContain("Available");
    expect(sql.textContent).not.toContain("SAP HANA");
    expect(within(section).getByRole("button", { name: /SQL database/ })).toBeTruthy();
    expect(NOT_AVAILABLE).not.toContain("MySQL"); // gap T57
    expect(NOT_AVAILABLE).not.toContain("OneDrive"); // gap T60
    expect(NOT_AVAILABLE).not.toContain("Oracle"); // gap T61
    expect(NOT_AVAILABLE).not.toContain("SQL Server"); // gap T62
    expect(NOT_AVAILABLE).not.toContain("Microsoft 365 Mail"); // gap T63
    expect(NOT_AVAILABLE).toEqual([]); // gap T64: every connector named is built
    expect(cards.find((c) => c.textContent?.includes("SharePoint Server (on-premises)"))!.textContent).toContain("Content");
    expect(cards.find((c) => c.textContent?.includes("Microsoft 365 Mail"))!.textContent).toContain("Email");
    expect(cards.find((c) => c.textContent?.includes("OneDrive"))!.textContent).toContain("Content");
    expect(section.textContent).not.toContain("Not available in this release");
  });

  // web W42: what is already connected is marked, first, with its connections named, and
  // its card leads to just those connections.
  it("marks the connectors already connected and leads to their connections", async () => {
    mockFetch({ "GET /v1/sources": { sources: [
      source("a", { name: "branch-share" }), source("b", { name: "white-paper", status: "failing" }),
      source("c", { name: "payroll", kind: "sql" })] } });
    renderPage();
    const user = userEvent.setup();
    await catalog();
    const section = await screen.findByRole("region", { name: "Available Connectors" });
    const cards = [...section.querySelectorAll<HTMLElement>(".src-cat-card")];
    expect(cards.slice(0, 2).map((c) => within(c).getByRole("heading").textContent))
      .toEqual(["Folder or file share", "SQL database"]);  // connected first
    expect(cards[0].textContent).toContain("Connected · 2");
    expect(cards[1].textContent).toContain("Connected");
    expect(cards[2].textContent).not.toContain("Connected");
    expect(cards[2].textContent).toContain("Available");
    const named = within(cards[0]).getByRole("list", { name: "Connections to Folder or file share" });
    expect(named.textContent).toContain("branch-share · Connected");
    expect(named.textContent).toContain("white-paper · Last run failed");
    await user.click(within(cards[0]).getByRole("button", { name: "View 2 connections" }));
    const table = screen.getByRole("table", { name: "Connected sources" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);  // header + the two folders
    expect(screen.getByText("Showing Folder or file share only")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show All" }));
    expect(within(screen.getByRole("table", { name: "Connected sources" })).getAllByRole("row")).toHaveLength(4);
  });

  // Anyone not an administrator gets the job file: no credential is typed into the page, and
  // the only field is the source's name (canvas 02b; web W42: from the catalog's card).
  it("gives a job file to connect a source, with no field for a secret", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage("reviewer");
    const user = userEvent.setup();
    await catalog();
    expect(await screen.findByText(/Sources are added by an administrator/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Set up/ })).toBeNull();
    await user.click(await screen.findByRole("button", { name: "View job file for SQL database" }));
    const drawer = screen.getByRole("dialog", { name: "Add SQL database With a Job File" });
    expect(drawer.textContent).toContain("Database connector");
    const name = within(drawer).getByRole("textbox", { name: "Source name" });
    expect(within(drawer).getAllByRole("textbox")).toEqual([name]);
    await user.clear(name);
    await user.type(name, "Finance DB");
    const yaml = within(drawer).getByLabelText("Job file for SQL database");
    expect(yaml.textContent).toContain('name: "Finance DB"');
    expect(yaml.textContent).toContain("kind: sql");
    expect(yaml.textContent).toContain("url_secret: /run/secrets/");
    expect(yaml.textContent).toContain("mysql://"); // gap T57
    expect(yaml.textContent).not.toContain("hana://"); // gap T104: on the SAP HANA card's own job file
    expect(drawer.textContent).toContain("Job file · finance-db.yaml");
    expect(drawer.textContent).toContain("privacy-scan sources test --job finance-db.yaml");
  });

  it("shows a connected source's job file template, and filters the list by name", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("a"), source("b", { name: "payroll", kind: "sql" })] } });
    renderPage();
    const user = userEvent.setup();
    await connections();
    await user.type(await screen.findByRole("searchbox", { name: "Search connected sources" }), "pay");
    const table = screen.getByRole("table", { name: "Connected sources" });
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    await user.click(within(await rowMenu(table, "payroll")).getByRole("menuitem", { name: "View Job File" }));
    const drawer = screen.getByRole("dialog", { name: "Job File for payroll" });
    expect(within(drawer).getByLabelText("Job file for SQL database").textContent).toContain('name: "payroll"');
    expect(within(drawer).queryAllByRole("textbox")).toHaveLength(0);
  });

  it("quotes any source name so the job file stays valid", () => {
    const sql = CONNECTORS.find((c) => c.kind === "sql")!;
    expect(jobFile(sql, 'a "b": c')).toContain('name: "a \\"b\\": c"');
    expect(slug("  Finance Share!! ")).toBe("finance-share");
  });

  // gap T59, web W44: an administrator sets a folder up in the same configuration panel as every
  // other connector, picking it on the scanning machine one level at a time; the connection's name
  // follows the folder until it is typed.
  it("sets a folder on this server up in the configuration panel", async () => {
    const listings = [
      { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      { path: "/srv", parent: null, supported_files: 0, truncated: false,
        folders: [{ name: "Finance Share", path: "/srv/Finance Share" }] },
      { path: "/srv/Finance Share", parent: "/srv", supported_files: 7, truncated: true, folders: [] },
    ];
    let created: Record<string, unknown> | null = null;
    const fetchMock = mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, FS_FORM] },
      "GET /v1/folders": () => listings.shift(),
      "POST /v1/saved-sources": (init: RequestInit) => { created = body(init); return {}; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Folder or file share" }));
    const panel = await screen.findByRole("dialog", { name: "Folder on this server configuration" });
    expect(screen.queryByRole("dialog", { name: "Scan a Folder on This Server" })).toBeNull();  // the old dialog is gone
    expect(within(panel).getByRole("heading", { name: "Sign In" })).toBeTruthy();
    expect(panel.textContent).toContain("Read access · the scanner's own account");
    await user.click(await within(panel).findByRole("button", { name: "/srv" }));
    await user.click(await within(panel).findByRole("button", { name: "Finance Share" }));
    expect(await within(panel).findByText(/7 files here of a type the scanner reads/)).toBeTruthy();
    expect(panel.textContent).toContain("not every subfolder is shown");
    expect(panel.textContent).toContain("No subfolders here.");
    expect((within(panel).getByLabelText(/^Connection name/) as HTMLInputElement).value).toBe("finance-share");
    const urls = fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/v1/folders"));
    expect(urls).toEqual(["/api/v1/folders", "/api/v1/folders?path=%2Fsrv", "/api/v1/folders?path=%2Fsrv%2FFinance+Share"]);
    await user.click(within(panel).getByRole("button", { name: "Save Configuration" }));
    await vi.waitFor(() => expect(created).not.toBeNull());
    // web W93: nothing is scanned unless the person asks: "Scan it once saved" starts unticked
    expect(created).toMatchObject({ name: "finance-share", kind: "fs", scan_now: false,
                                    interval_minutes: null, schedule: null,
                                    settings: { root: "/srv/Finance Share", auth_method: "server_account" } });
  });

  it("keeps a typed name when the folder changes", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, FS_FORM] },
      "GET /v1/folders": { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Folder or file share" }));
    const panel = await screen.findByRole("dialog", { name: "Folder on this server configuration" });
    await user.type(within(panel).getByLabelText(/^Connection name/), "payroll");
    await user.click(await within(panel).findByRole("button", { name: "/srv" }));
    expect((within(panel).getByLabelText(/^Connection name/) as HTMLInputElement).value).toBe("payroll");
  });

  // web W44 (generated by /ship step 7)
  // Value: protects=a folder the server refuses shows its error and fix in the panel, and Starting
  // Folders recovers; fails_when=FolderPicker's catch/alert or reset is dropped; why_new=no test
  // hit the picker's error path; seam=none; no_claim=real server codes (mocked fetch; unit only)
  it("says why a folder can't be listed, and goes back to the starting folders", async () => {
    const listings: unknown[] = [
      { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      json(403, { detail: "folder_outside_roots" }),
      { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
    ];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, FS_FORM] },
      "GET /v1/folders": () => listings.shift(),
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Folder or file share" }));
    const panel = await screen.findByRole("dialog", { name: "Folder on this server configuration" });
    await user.click(await within(panel).findByRole("button", { name: "/srv" }));
    const alert = await within(panel).findByRole("alert");
    expect(alert.textContent).toContain("outside the ones this server allows");
    expect(alert.textContent).toContain("PII_SCAN_ROOTS");
    await user.click(within(panel).getByRole("button", { name: "Starting Folders" }));
    expect(await within(panel).findByRole("button", { name: "/srv" })).toBeTruthy();
    expect(within(panel).queryByRole("alert")).toBeNull();
  });

  // web W44 (generated by /ship step 7)
  // Value: protects=Up goes to the listing's parent folder; fails_when=onChange(parent) is replaced
  // by '' or Up stops using listing.parent; why_new=no test clicked Up; seam=none;
  // no_claim=server listing (mocked fetch; unit only)
  it("goes up one folder to the listing's parent", async () => {
    const listings = [
      { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      { path: "/srv", parent: null, supported_files: 0, truncated: false, folders: [{ name: "Share", path: "/srv/Share" }] },
      { path: "/srv/Share", parent: "/srv", supported_files: 0, truncated: false, folders: [] },
      { path: "/srv", parent: null, supported_files: 0, truncated: false, folders: [{ name: "Share", path: "/srv/Share" }] },
    ];
    const fetchMock = mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, FS_FORM] },
      "GET /v1/folders": () => listings.shift(),
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Folder or file share" }));
    const panel = await screen.findByRole("dialog", { name: "Folder on this server configuration" });
    await user.click(await within(panel).findByRole("button", { name: "/srv" }));
    await user.click(await within(panel).findByRole("button", { name: "Share" }));
    await within(panel).findByText("No subfolders here.");
    await user.click(within(panel).getByRole("button", { name: "Up" }));
    expect(await within(panel).findByRole("button", { name: "Share" })).toBeTruthy();
    const urls = fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/v1/folders"));
    expect(urls.at(-1)).toBe("/api/v1/folders?path=%2Fsrv");
  });

  // web W44 (generated by /ship step 7)
  // Value: protects=409 source_name_taken is shown with its fix in the folder panel; fails_when=the
  // save error is not surfaced for fs; why_new=the old dialog's test was removed; seam=none;
  // no_claim=real API conflict rules (mocked fetch; unit only)
  it("says a folder connection's name is taken", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, FS_FORM] },
      "GET /v1/folders": { path: null, parent: null, supported_files: 0, truncated: false, folders: [{ name: "/srv", path: "/srv" }] },
      "POST /v1/saved-sources": () => json(409, { detail: "source_name_taken" }),
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Folder or file share" }));
    const panel = await screen.findByRole("dialog", { name: "Folder on this server configuration" });
    await user.click(await within(panel).findByRole("button", { name: "/srv" }));
    await user.click(within(panel).getByRole("button", { name: "Save Configuration" }));
    const alert = await within(panel).findByRole("alert");
    expect(alert.textContent).toContain("A source already has that name.");
    expect(alert.textContent).toContain("Choose another name.");
  });

  // gap T59: Scan Now on a folder source (not on a job-file source), off while one is asked for;
  // web W24: through the saved-source route, which every source added in this app shares.
  it("asks for a folder source to be scanned now", async () => {
    let asked = 0;
    mockFetch({
      "GET /v1/sources": { sources: [source("f", { folder_source: true }), source("r", { folder_source: true, scan_requested: true }),
                                     source("j")] },
      "POST /v1/saved-sources/src-f/scan": () => { asked += 1; return { requested: true }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    const table = await connections();
    await user.click(within(table).getByRole("button", { name: "Scan src-f now" }));
    expect(asked).toBe(1);
    // web W99: a queued source offers View Scan, not a second Scan Now
    expect(within(table).queryByRole("button", { name: "Scan src-r now" })).toBeNull();
    expect(within(table).getByRole("link", { name: "View scan of src-r" }).getAttribute("href")).toBe("/scans");
    expect(within(table).getByText("Queued")).toBeTruthy();
    expect(within(await rowMenu(table, "src-f")).queryByRole("menuitem", { name: "View Job File" })).toBeNull();
    expect(within(await rowMenu(table, "src-j")).getByRole("menuitem", { name: "View Job File" })).toBeTruthy();
    expect(table.textContent).toContain("added in this app");
  });

  // web W23: a job file's source gets Scan Now while its scheduler runs (the scheduler runs it),
  // none when no scheduler would pick the request up; it stays read-only (its job file).
  it("asks the scheduler to scan a job file's source now, while it runs", async () => {
    let asked = 0;
    mockFetch({
      "GET /v1/sources": { sources: [source("j", { job_file: true, scheduler_running: true }),
                                     source("c", { job_file: true, scheduler_running: false })] },
      "POST /v1/sources/src-j/scan": () => { asked += 1; return { requested: true }; },
    });
    renderPage("admin");
    const table = await connections();
    await userEvent.setup().click(within(table).getByRole("button", { name: "Scan src-j now" }));
    expect(asked).toBe(1);
    expect(within(table).queryByRole("button", { name: "Scan src-c now" })).toBeNull();
    expect(within(await rowMenu(table, "src-j")).getByRole("menuitem", { name: "View Job File" })).toBeTruthy();
    expect(within(table).queryByRole("switch", { name: "Run src-j on its schedule" })).toBeNull();
  });

  // web W23: the on/off switch of a source added in this app; an admin's
  it("switches a saved source's schedule off and on", async () => {
    const switched: boolean[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [source("s", { saved_source: true, schedule_on: true }),
                                     source("o", { saved_source: true, schedule_on: false })] },
      "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { kinds: [] },
      "PUT /v1/saved-sources/src-s/schedule": (init: RequestInit) => {
        switched.push(JSON.parse(String(init.body)).on);
        return { on: false };
      },
    });
    renderPage("admin");
    const table = await connections();
    const on = within(table).getByRole("switch", { name: "Run src-s on its schedule" });
    expect(on.getAttribute("aria-checked")).toBe("true");
    await userEvent.setup().click(on);
    expect(switched).toEqual([false]);
    expect(within(table).getByRole("switch", { name: "Run src-o on its schedule" })
      .getAttribute("aria-checked")).toBe("false");
    expect(table.textContent).toContain("Schedule off");
  });

  it("shows the schedule switch to other roles without letting them change it", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("s", { saved_source: true, schedule_on: true })] } });
    renderPage("reviewer");
    const table = await connections();
    expect(within(table).getByRole("switch", { name: "Run src-s on its schedule" })
      .hasAttribute("disabled")).toBe(true);
  });

  // web W49: MongoDB, Google Drive, Salesforce, S3, Microsoft 365 Mail, HubSpot, Outreach, Slack and
  // Highspot show their own logos;
  // the rest keep an icon.
  it("shows the logo of a connector that has one, as decoration", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage();
    await catalog();
    const section = await screen.findByRole("region", { name: "Available Connectors" });
    const cards = [...section.querySelectorAll<HTMLElement>(".src-cat-card")];
    const card = (name: string) => cards.find((c) => c.querySelector(".src-cat-name")?.textContent === name)!;
    for (const [name, file] of [["MongoDB", "mongodb"], ["Google Drive", "gdrive"], ["Salesforce", "salesforce"],
                              ["Amazon S3 and compatible stores", "s3"],
                              ["Microsoft 365 Mail", "m365mail"],
                              ["HubSpot", "hubspot"], ["Outreach", "outreach"], ["Slack", "slack"], ["Highspot", "highspot"],
                              ["Firebase", "firebase"], ["SAP S/4HANA", "sap"], ["SAP SuccessFactors", "sap"],
                              ["SAP HANA", "sap"], ["SAP ECC / S/4 tables (RFC)", "sap"]]) {
      const img = card(name).querySelector<HTMLImageElement>(".src-cat-icon img")!;
      expect(img.getAttribute("src")).toContain(file);
      expect(img.getAttribute("alt")).toBe("");  // the name is next to it
    }
    expect(card("SQL database").querySelector(".src-cat-icon img")).toBeNull();
    expect(card("SQL database").querySelector(".src-cat-icon svg")).toBeTruthy();
  });

  it("offers folder scanning to an administrator only", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("f", { folder_source: true })] } });
    renderPage("reviewer");
    await catalog();
    expect(await screen.findByRole("button", { name: "View job file for Folder or file share" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set up Folder or file share" })).toBeNull();
    const table = await connections();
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

// web W24: an administrator connects a source with its credentials, tests it and saves it.
const FIELD = { options: null, required: false, default: null, hint: "", bound: false, host: false, multiline: false };
const FORMS = {
  key_configured: true, hosts_limited: false,
  kinds: [
    { kind: "sql", label: "SQL database", credentials_optional: false,
      fields: [
        { ...FIELD, name: "engine", label: "Database", type: "select", options: ["postgresql", "mysql", "mariadb", "hana"], required: true, bound: true, default: "postgresql",
          option_labels: { postgresql: "PostgreSQL", mysql: "MySQL", mariadb: "MariaDB", hana: "SAP HANA" }, section: "connection" },
        { ...FIELD, name: "host", label: "Host", type: "text", required: true, bound: true, host: true, section: "connection" },
        { ...FIELD, name: "port", label: "Port", type: "number", bound: true, section: "connection" },
        { ...FIELD, name: "database", label: "Database name", type: "text", required: true, section: "connection" },
        { ...FIELD, name: "username", label: "User", type: "text", required: true, bound: true, section: "auth" },
        { ...FIELD, name: "include", label: "Include", type: "list", default: ["*"], section: "scan" },
      ],
      credentials: [{ ...FIELD, name: "password", label: "Password", type: "secret", required: true }],
      methods: [{ id: "password", label: "Database user · password", fields: ["username"], credentials: ["password"],
                  setup: ["A user with read (SELECT) access to the tables to scan, and nothing more."] }] },
    { kind: "sftp", label: "SFTP", credentials_optional: false,
      fields: [
        { ...FIELD, name: "host", label: "Host", type: "text", required: true, bound: true, host: true, section: "connection" },
        { ...FIELD, name: "username", label: "User", type: "text", required: true, bound: true, section: "auth" },
        { ...FIELD, name: "host_key", label: "Host key", type: "text", bound: true, section: "connection" },
      ],
      credentials: [{ ...FIELD, name: "password", label: "Password", type: "secret" },
                    { ...FIELD, name: "private_key", label: "Private key", type: "secret", multiline: true }],
      methods: [
        { id: "ssh_key", label: "SSH key", fields: ["username"], credentials: ["private_key"], setup: ["A user and a private key."] },
        { id: "password", label: "Password", fields: ["username"], credentials: ["password"], setup: ["A user and its password."] },
      ] },
  ],
};
// web W44: the folder connector's form, as /v1/source-forms gives it
const FS_FORM = { kind: "fs", label: "Folder on this server", credentials_optional: true,
  fields: [{ ...FIELD, name: "root", label: "Folder", type: "text", required: true, section: "connection" },
           { ...FIELD, name: "include", label: "Include", type: "list", default: ["**"], section: "scan" }],
  credentials: [],
  methods: [{ id: "server_account", label: "Read access · the scanner's own account", fields: [], credentials: [],
              setup: ["The folder is on this server, or an SMB or NFS share mounted on it."] }] };
const body = (init: RequestInit) => JSON.parse(String(init.body));

describe("Sources: connect with credentials (web W24)", () => {
  it("tests a database's connection and saves it, the password never shown again", async () => {
    const sent: Record<string, unknown>[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "POST /v1/source-tests": (init: RequestInit) => { sent.push(body(init)); return { ok: true, assets: 3, more: true, code: null }; },
      "POST /v1/saved-sources": (init: RequestInit) => { sent.push(body(init)); return {}; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const dialog = await screen.findByRole("dialog", { name: "SQL database configuration" });
    expect(dialog.textContent).toContain("Database connector");
    expect(within(dialog).getByRole("heading", { name: "Connection Details" })).toBeTruthy();
    expect(dialog.textContent).toContain("Database user · password");
    expect(within(dialog).getByText("Setup requirements")).toBeTruthy();
    await user.type(within(dialog).getByLabelText(/^Connection name/), "crm-db");
    await user.type(within(dialog).getByLabelText(/^Host/), "db.internal");
    await user.type(within(dialog).getByLabelText(/^Port/), "5432");
    await user.type(within(dialog).getByLabelText(/^Database name/), "crm");
    await user.type(within(dialog).getByLabelText(/^User/), "scanner");
    expect(dialog.textContent).toContain("Port · optional");  // may be empty
    expect(dialog.textContent).not.toContain("Include · optional");  // has a value already
    const password = within(dialog).getByLabelText(/^Password/) as HTMLInputElement;
    expect(password.type).toBe("password");
    await user.type(password, "pw-not-real");
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    expect(await within(dialog).findByText(/Connected\. Found 3\+ items/)).toBeTruthy();
    expect(sent[0]).toEqual({ kind: "sql", credentials: { password: "pw-not-real" },
      settings: { auth_method: "password", engine: "postgresql", host: "db.internal", port: 5432, database: "crm", username: "scanner", include: ["*"] } });
    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));
    // web W93: a new source has no schedule and is not scanned until the person asks
    expect(dialog.textContent).toContain("Only when asked");
    expect(within(dialog).getByText("Scan it once saved").closest("label")!
      .querySelector('[role="checkbox"]')!.getAttribute("aria-checked")).toBe("false");
    expect(sent[1]).toMatchObject({ name: "crm-db", kind: "sql", scan_now: false, interval_minutes: null,
                                    schedule: null, credentials: { password: "pw-not-real" } });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says why a test failed, with its fix", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "POST /v1/source-tests": { ok: false, code: "sql_connect_failed" },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const dialog = await screen.findByRole("dialog", { name: "SQL database configuration" });
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("The database refused the connection");
  });

  // web W24: an SFTP host key is shown with its fingerprint and pinned only when trusted.
  it("pins an SFTP host key only when the administrator trusts it", async () => {
    const tests: Record<string, unknown>[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "POST /v1/source-tests": (init: RequestInit) => {
        tests.push(body(init));
        return tests.length === 1
          ? { ok: false, code: "sftp_host_key_unconfirmed", host_key: "ssh-ed25519 AAAAkey", fingerprint: "SHA256:abc" }
          : { ok: true, assets: 1, more: false, code: null };
      },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SFTP" }));
    const dialog = await screen.findByRole("dialog", { name: "SFTP configuration" });
    expect(within(dialog).queryByLabelText(/^Host key/)).toBeNull();  // never typed
    await user.type(within(dialog).getByLabelText(/^Host/), "files.internal");
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("SHA256:abc");
    await user.click(within(dialog).getByRole("button", { name: "Trust This Host Key" }));
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    expect(await within(dialog).findByText(/Connected\. Found 1 item/)).toBeTruthy();
    expect((tests[0].settings as Record<string, unknown>).host_key).toBeNull();
    expect((tests[1].settings as Record<string, unknown>).host_key).toBe("ssh-ed25519 AAAAkey");
    await user.type(within(dialog).getByLabelText(/^Host/), "x");  // another host: trust again
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    expect((tests[2].settings as Record<string, unknown>).host_key).toBeNull();
  });

  // gap T104: the SAP HANA card opens the SQL form with SAP HANA chosen; a saved HANA source is
  // that card's connection, not the SQL database card's.
  it("sets SAP HANA up from its own card", async () => {
    const sent: Record<string, unknown>[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "POST /v1/source-tests": (init: RequestInit) => { sent.push(body(init)); return { ok: true, assets: 1, more: false, code: null }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SAP HANA" }));
    const dialog = await screen.findByRole("dialog", { name: "SAP HANA configuration" });
    await user.type(within(dialog).getByLabelText(/^Connection name/), "erp-hana");
    await user.type(within(dialog).getByLabelText(/^Host/), "hana.internal");
    await user.type(within(dialog).getByLabelText(/^Database name/), "SAPABAP1");
    await user.type(within(dialog).getByLabelText(/^User/), "scanner");
    await user.type(within(dialog).getByLabelText(/^Password/), "pw-not-real");
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect((sent[0].settings as Record<string, unknown>).engine).toBe("hana");
  });

  it("counts a saved SAP HANA source on the SAP HANA card", async () => {
    const saved = { name: "erp-hana", kind: "sql", interval_minutes: null, created_by: "alex", created_ms: 1, scan_requested: false,
                    settings: { engine: "hana", host: "hana.internal", port: 30015, database: "SAPABAP1", username: "scanner", include: ["*"] },
                    credentials: { set: true, set_by: "alex", set_ms: 1_700_000_000_000 } };
    mockFetch({
      "GET /v1/sources": { sources: [source("x", { name: "erp-hana", kind: "sql", saved_source: true })] },
      "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [saved] },
    });
    renderPage("admin");
    await catalog();
    const section = await screen.findByRole("region", { name: "Available Connectors" });
    await vi.waitFor(() => {
      const cards = [...section.querySelectorAll<HTMLElement>(".src-cat-card")];
      const card = (name: string) => cards.find((c) => c.querySelector(".src-cat-name")?.textContent === name)!;
      expect(card("SAP HANA").textContent).toContain("erp-hana");
      expect(card("SQL database").textContent).not.toContain("erp-hana");
    });
  });

  // web W24: credentials are write-only; blank keeps them, and where they go is marked.
  it("edits a saved source without showing or resending its credentials", async () => {
    let change: Record<string, unknown> | null = null;
    const saved = { name: "crm-db", kind: "sql", interval_minutes: 60, created_by: "alex", created_ms: 1, scan_requested: false,
                    settings: { engine: "mysql", host: "db.internal", port: 3306, database: "crm", username: "scanner", include: ["crm.*"] },
                    credentials: { set: true, set_by: "alex", set_ms: 1_700_000_000_000 } };
    mockFetch({
      "GET /v1/sources": { sources: [source("x", { name: "crm-db", kind: "sql", saved_source: true })] },
      "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [saved] },
      "PUT /v1/saved-sources/crm-db": (init: RequestInit) => { change = body(init); return saved; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    // web W42: its catalog card offers Configure, as its row does
    const region = await screen.findByRole("region", { name: "Available Connectors" });
    expect(await within(region).findByRole("button", { name: "Configure crm-db" })).toBeTruthy();
    const table = await connections();
    await within(table).findByText("crm-db");
    await vi.waitFor(async () => {  // web W99: the row's menu, once the saved sources are in
      await user.click(within(table).getByRole("button", { name: "More actions for crm-db" }));
      await user.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Configure" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "crm-db configuration" });
    expect(dialog.textContent).toContain("Saved by alex");
    expect(dialog.textContent).toContain("Leave blank to keep them.");
    expect(dialog.textContent).toContain("Changing this needs the credentials again.");
    expect((within(dialog).getByLabelText(/^Password/) as HTMLInputElement).value).toBe("");
    expect((within(dialog).getByLabelText(/^Include/) as HTMLInputElement).value).toBe("crm.*");
    await user.clear(within(dialog).getByLabelText(/^Database name/));
    await user.type(within(dialog).getByLabelText(/^Database name/), "hr");
    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));
    expect(change).toEqual({ credentials: null, interval_minutes: 60, schedule: null, settings: { auth_method: "password",
      engine: "mysql", host: "db.internal", port: 3306, database: "hr", username: "scanner", include: ["crm.*"] } });
  });

  // web W43a: the panel is organised around how the connector signs in: the method's box, its
  // fields and secrets under it, where to connect, then What to Scan closed; options in words.
  it("puts the sign-in method first, with its own fields and secrets", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] } });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const dialog = await screen.findByRole("dialog", { name: "SQL database configuration" });
    const text = dialog.textContent ?? "";
    expect(within(dialog).getAllByRole("heading", { level: 3 }).map((h) => h.textContent))
      .toEqual(["Connection Details", "Sign In", "Connection"]);
    const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    const where = within(dialog).getByRole("heading", { name: "Connection" });
    expect(before(within(dialog).getByText("Database user · password"), within(dialog).getByLabelText(/^User/))).toBe(true);
    expect(before(within(dialog).getByLabelText(/^Password/), where)).toBe(true);  // the secret with its method
    expect(before(where, within(dialog).getByLabelText(/^Host/))).toBe(true);
    expect(within(dialog).queryByRole("radiogroup")).toBeNull();  // one way in: no chooser
    const scan = within(dialog).getByText("What to Scan").closest("details")!;
    expect(scan.open).toBe(false);
    expect(within(scan).getByLabelText(/^Include/)).toBeTruthy();
    expect(text).toContain("PostgreSQL");  // the option in words
  });

  // web W43a: a connector with two ways in offers a choice; only the chosen method's secret is sent.
  it("offers a choice of methods and sends only the chosen one's secret", async () => {
    const sent: Record<string, unknown>[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "POST /v1/source-tests": (init: RequestInit) => { sent.push(body(init)); return { ok: true, assets: 1, more: false, code: null }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SFTP" }));
    const dialog = await screen.findByRole("dialog", { name: "SFTP configuration" });
    const methods = within(dialog).getByRole("radiogroup", { name: "How it signs in" });
    expect((within(methods).getByRole("radio", { name: "SSH key" }) as HTMLInputElement).checked).toBe(true);
    expect(within(dialog).getByLabelText("Private key")).toBeTruthy();
    expect(within(dialog).queryByLabelText(/^Password/, { selector: "input[type=password]" })).toBeNull();
    await user.type(within(dialog).getByLabelText("Private key"), "key-not-real");
    await user.click(within(methods).getByRole("radio", { name: "Password" }));
    expect(within(dialog).queryByLabelText("Private key")).toBeNull();
    expect(dialog.textContent).toContain("A user and its password.");
    await user.type(within(dialog).getByLabelText(/^Password/, { selector: "input[type=password]" }), "pw-not-real");
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    await within(dialog).findByText(/Connected/);
    expect(sent[0]).toMatchObject({ credentials: { password: "pw-not-real" }, settings: { auth_method: "password" } });
  });

  // web W43b: a secret named on the server instead of typed: sent as a name, never as a credential,
  // and possible without a source key.
  it("names a secret on the server instead of typing it", async () => {
    const sent: Record<string, unknown>[] = [];
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, key_configured: false, secret_refs: { env_prefix: "SCANNER_", dir: "/run/secrets" } },
      "POST /v1/source-tests": (init: RequestInit) => { sent.push(body(init)); return { ok: true, assets: 1, more: false, code: null }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const dialog = await screen.findByRole("dialog", { name: "SQL database configuration" });
    expect(within(dialog).getByRole("button", { name: "Test Connection" }).hasAttribute("disabled")).toBe(true);  // no key: typing is out
    await user.click(within(dialog).getByRole("radio", { name: "A secret on the server" }));
    expect(within(dialog).getByRole("button", { name: "Test Connection" }).hasAttribute("disabled")).toBe(false);
    await user.type(within(dialog).getByLabelText(/^Password reference/), "SCANNER_DB_PW");
    expect(dialog.textContent).toContain("must start with SCANNER_");
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    await within(dialog).findByText(/Connected/);
    expect(sent[0]).toMatchObject({ credentials: null, settings: { auth_method: "password", secret_refs: { password: "env:SCANNER_DB_PW" } } });
    expect(dialog.textContent).toContain("Nothing typed is kept");
  });

  // web W43c: a method a person signs in with shows the callback URL to register and the scopes;
  // Sign In opens the provider's page; once the server says it finished, Test sends the grant,
  // never a token.
  it("signs in to Salesforce in a window of its own and tests with the grant", async () => {
    const sent: Record<string, unknown>[] = [];
    const salesforce = {
      kind: "salesforce", label: "Salesforce", credentials_optional: false,
      fields: [
        { ...FIELD, name: "login_url", label: "My Domain URL", type: "text", required: true, bound: true, host: true, section: "auth" },
        { ...FIELD, name: "client_id", label: "Consumer key", type: "text", required: true, bound: true, section: "auth" },
      ],
      credentials: [{ ...FIELD, name: "client_secret", label: "Consumer secret", type: "secret", required: true },
                    { ...FIELD, name: "refresh_token", label: "Signed-in session", type: "secret", obtained: true }],
      methods: [
        { id: "client_credentials", label: "OAuth 2.0 · client credentials flow (Connected App)", fields: ["login_url", "client_id"],
          credentials: ["client_secret"], setup: ["A Connected App."], sign_in: null, scopes: [] },
        { id: "web_server", label: "OAuth 2.0 · sign in (web server flow)", fields: ["login_url", "client_id"],
          credentials: ["client_secret", "refresh_token"], setup: ["Register the callback URL."], sign_in: "salesforce",
          scopes: ["api", "refresh_token"] },
      ] };
    let polls = 0;
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, salesforce] },
      "POST /v1/oauth/sign-ins": (init: RequestInit) => { sent.push(body(init)); return { state: "st-1", authorize_url: "https://acme.my.salesforce.com/services/oauth2/authorize?x" }; },
      "GET /v1/oauth/sign-ins/st-1": () => (++polls < 2 ? { done: false } : { done: true, ok: true, username: "integration@acme.example" }),
      "POST /v1/source-tests": (init: RequestInit) => { sent.push(body(init)); return { ok: true, assets: 2, more: false, code: null }; },
    });
    const popup = { location: { href: "" }, close: vi.fn() };
    vi.stubGlobal("open", vi.fn(() => popup));
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Salesforce" }));
    const dialog = await screen.findByRole("dialog", { name: "Salesforce configuration" });
    await user.click(within(dialog).getByRole("radio", { name: "OAuth 2.0 · sign in (web server flow)" }));
    expect((within(dialog).getByLabelText("Registered callback URL") as HTMLInputElement).value)
      .toBe(`${window.location.origin}/oauth/callback`);
    expect((within(dialog).getByLabelText("OAuth scopes") as HTMLInputElement).value).toBe("api refresh_token");
    expect(within(dialog).queryByLabelText(/Signed-in session/)).toBeNull();  // never typed
    expect(within(dialog).getByRole("button", { name: "Test Connection" }).hasAttribute("disabled")).toBe(true);
    await user.type(within(dialog).getByLabelText(/^My Domain URL/), "https://acme.my.salesforce.com");
    await user.type(within(dialog).getByLabelText(/^Consumer key/), "3MVG-key");
    await user.type(within(dialog).getByLabelText(/^Consumer secret/), "secret-not-real");
    await user.click(within(dialog).getByRole("button", { name: "Sign In with Salesforce" }));
    expect(await within(dialog).findByText(/Signed in as integration@acme\.example/, {}, { timeout: 5000 })).toBeTruthy();
    expect(popup.location.href).toBe("https://acme.my.salesforce.com/services/oauth2/authorize?x");
    expect(sent[0]).toMatchObject({ kind: "salesforce", redirect_uri: `${window.location.origin}/oauth/callback`,
                                    credentials: { client_secret: "secret-not-real" }, settings: { auth_method: "web_server" } });
    await user.click(within(dialog).getByRole("button", { name: "Test Connection" }));
    await within(dialog).findByText(/Connected\. Found 2 items/);
    expect(sent[1]).toMatchObject({ credentials: { client_secret: "secret-not-real", refresh_token: "grant:st-1" } });
    vi.unstubAllGlobals();
  }, 15000);

  // gap T98: Outreach signs in the same way; its callback URL is this page's, never typed, and
  // is kept with the settings (Outreach renews the session with it).
  it("signs in to Outreach and keeps this page's callback URL", async () => {
    const sent: Record<string, unknown>[] = [];
    const outreach = {
      kind: "outreach", label: "Outreach", credentials_optional: false,
      fields: [
        { ...FIELD, name: "client_id", label: "Client ID", type: "text", required: true, bound: true, section: "auth" },
        { ...FIELD, name: "redirect_uri", label: "Callback URL", type: "text", required: true, section: "auth" },
      ],
      credentials: [{ ...FIELD, name: "client_secret", label: "Client secret", type: "secret", required: true },
                    { ...FIELD, name: "refresh_token", label: "Signed-in session", type: "secret", obtained: true }],
      methods: [{ id: "web_server", label: "OAuth 2.0 · sign in", fields: ["client_id", "redirect_uri"],
                  credentials: ["client_secret", "refresh_token"], setup: ["Create an app."], sign_in: "outreach",
                  scopes: ["prospects.read"] }] };
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
      "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, outreach] },
      "POST /v1/oauth/sign-ins": (init: RequestInit) => { sent.push(body(init)); return { state: "st-9", authorize_url: "https://api.outreach.io/oauth/authorize?x" }; },
      "GET /v1/oauth/sign-ins/st-9": { done: true, ok: true, username: "rep@example.com" },
    });
    const popup = { location: { href: "" }, close: vi.fn() };
    vi.stubGlobal("open", vi.fn(() => popup));
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up Outreach" }));
    const dialog = await screen.findByRole("dialog", { name: "Outreach configuration" });
    expect(within(dialog).queryByLabelText(/^Callback URL/)).toBeNull();  // never typed
    await user.type(within(dialog).getByLabelText(/^Client ID/), "app-id");
    await user.type(within(dialog).getByLabelText(/^Client secret/), "secret-not-real");
    await user.click(within(dialog).getByRole("button", { name: "Sign In with Outreach" }));
    expect(await within(dialog).findByText(/Signed in as rep@example\.com/, {}, { timeout: 5000 })).toBeTruthy();
    expect(sent[0]).toMatchObject({ kind: "outreach", settings: {
      client_id: "app-id", redirect_uri: `${window.location.origin}/oauth/callback` } });
    vi.unstubAllGlobals();
  }, 15000);

  // web W43c: SharePoint Online and OneDrive sign in with Microsoft, its delegated scopes shown.
  it("offers Microsoft sign-in for SharePoint Online", async () => {
    const sharepoint = {
      kind: "sharepoint", label: "SharePoint Online", credentials_optional: false,
      fields: [{ ...FIELD, name: "tenant_id", label: "Tenant ID", type: "text", required: true, bound: true, section: "auth" },
               { ...FIELD, name: "client_id", label: "Client ID", type: "text", required: true, bound: true, section: "auth" },
               { ...FIELD, name: "site_hostname", label: "Site host", type: "text", required: true, section: "connection" }],
      credentials: [{ ...FIELD, name: "client_secret", label: "Client secret", type: "secret", required: true },
                    { ...FIELD, name: "refresh_token", label: "Signed-in session", type: "secret", obtained: true }],
      methods: [
        { id: "client_secret", label: "OAuth 2.0 · client credentials (app registration)", fields: ["tenant_id", "client_id"],
          credentials: ["client_secret"], setup: ["Register an app."], sign_in: null, scopes: [] },
        { id: "sign_in", label: "OAuth 2.0 · sign in with Microsoft (delegated)", fields: ["tenant_id", "client_id"],
          credentials: ["client_secret", "refresh_token"], setup: ["Add the redirect URI."], sign_in: "microsoft",
          scopes: ["offline_access", "User.Read", "Sites.Read.All", "Files.Read.All"] },
      ] };
    mockFetch({ "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/source-forms": { ...FORMS, kinds: [...FORMS.kinds, sharepoint] } });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SharePoint Online" }));
    const dialog = await screen.findByRole("dialog", { name: "SharePoint Online configuration" });
    await user.click(within(dialog).getByRole("radio", { name: "OAuth 2.0 · sign in with Microsoft (delegated)" }));
    expect(within(dialog).getByRole("button", { name: "Sign In with Microsoft" })).toBeTruthy();
    expect((within(dialog).getByLabelText("OAuth scopes") as HTMLInputElement).value)
      .toBe("offline_access User.Read Sites.Read.All Files.Read.All");
  });

  it("says so when the server cannot keep credentials", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [] }, "GET /v1/source-forms": { ...FORMS, key_configured: false },
      "GET /v1/saved-sources": { saved_sources: [] },
    });
    renderPage("admin");
    const user = userEvent.setup();
    await catalog();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const dialog = await screen.findByRole("dialog", { name: "SQL database configuration" });
    expect(within(dialog).getByRole("alert").textContent).toContain("PII_SOURCE_KEY_FILE");
    expect(within(dialog).getByRole("button", { name: "Test Connection" }).hasAttribute("disabled")).toBe(true);
    expect(within(dialog).getByRole("button", { name: "Save Configuration" }).hasAttribute("disabled")).toBe(true);
    await user.click(within(dialog).getByRole("button", { name: "Use a Job File Instead" }));
    expect(await screen.findByRole("dialog", { name: "Add SQL database With a Job File" })).toBeTruthy();
  });
});

// web W48: a queued scan says what it waits for (the worker scans one source at a time)
describe("queuedText", () => {
  it("names the source being scanned, unless it is this one or there is none", () => {
    expect(queuedText("mongo", "my-drive")).toBe("Scan queued · waits for my-drive to finish");
    expect(queuedText("mongo", undefined)).toBe("Scan queued");
    expect(queuedText("mongo", "mongo")).toBe("Scan queued");
  });

  // web W88: connected sources first, the canvas's columns; web W91 (asked 2026-11-30): every
  // connector on the page itself, full width, by kind and searchable; no catalog drawer
  it("lays out the Sources page with the catalog on it, by kind and searchable", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("p", { name: "payroll", kind: "sql" })] } });
    renderPage();
    const table = await connections();
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["Source", "Connector Type", "Status", "Files or Records", "Sensitive Found", "Last Scan", "Actions"]);
    expect(within(table).getAllByRole("row")[1].textContent).toContain("Database");
    const region = screen.getByRole("region", { name: "Available Connectors" });
    expect(region.querySelectorAll(".src-cat-card").length).toBe(CONNECTORS.length);
    expect(region.closest("[role=dialog]")).toBeNull();
    await user.click(within(region).getByRole("tab", { name: /^Database/ }));
    const cards = [...region.querySelectorAll<HTMLElement>(".src-cat-card")];
    expect(cards.every((c) => c.textContent?.includes("Database"))).toBe(true);
    expect(cards.length).toBe(CONNECTORS.filter((c) => c.category === "Database").length);
    await user.type(within(region).getByRole("searchbox", { name: "Search connectors" }), "mongo");
    expect([...region.querySelectorAll(".src-cat-card h3")].map((h) => h.textContent)).toEqual(["MongoDB"]);
  });
});



// web W93: a saved source's schedule, with a date and time, set from its row
describe("Scan schedules", () => {
  const at = { start: "2026-12-02T02:00", repeat: "days" as const, every: 1, days: null, tz: "America/New_York" };
  const crm = (extra: Partial<SourceView> = {}) => source("x", {
    name: "crm-db", kind: "sql", saved_source: true, schedule_on: true, next_run_ms: Date.UTC(2026, 11, 2, 7, 0),
    schedule: { interval_minutes: null, hint: null, watch: false, full_rescan_every: null, at }, ...extra });

  it("lists a dated schedule and the next scan, and an admin changes it", async () => {
    let put: Record<string, unknown> | null = null;
    mockFetch({
      "GET /v1/sources": { sources: [crm()] }, "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [] },
      "PUT /v1/saved-sources/crm-db/scan-schedule": (init: RequestInit) => {
        const sent = body(init);
        put = sent;
        return { schedule: sent.schedule, interval_minutes: null, next_scan_ms: Date.UTC(2026, 11, 7, 7, 0) };
      },
    });
    renderPage("admin");
    const user = userEvent.setup();
    const table = await connections();
    const row = (await within(table).findByText("crm-db")).closest("tr")!;
    expect(row.textContent).toContain("Every day at 02:00, from 2 Dec 2026");
    expect(row.textContent).toContain("next ");
    expect(within(row).getByRole("switch", { name: "Run crm-db on its schedule" })).toBeTruthy();
    await user.click(within(await rowMenu(row, "crm-db")).getByRole("menuitem", { name: "Schedule" }));
    const dialog = await screen.findByRole("dialog", { name: "Schedule for crm-db" });
    const scan = within(dialog).getByRole("group", { name: "Scan" });
    await user.click(within(scan).getByRole("button"));
    await user.click(within(scan).getByRole("option", { name: "Weekly, on chosen days" }));
    await user.click(within(dialog).getByRole("checkbox", { name: "Friday" }));
    await user.click(within(dialog).getByRole("button", { name: "Save Schedule" }));
    await vi.waitFor(() => expect(put).not.toBeNull());
    expect(put).toEqual({ interval_minutes: null,
                          schedule: { ...at, repeat: "weeks", days: [2, 4] } });  // 2 Dec 2026 is a Wednesday
    expect(await screen.findByText(/Schedule saved for crm-db\. Next scan/)).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Schedule for crm-db" })).toBeNull();
  });

  it("offers Schedule to an admin only", async () => {
    mockFetch({ "GET /v1/sources": { sources: [crm()] }, "GET /v1/source-forms": FORMS,
                "GET /v1/saved-sources": { saved_sources: [] } });
    renderPage("reviewer");
    const table = await connections();
    await within(table).findByText("crm-db");
    expect(within(await rowMenu(table, "crm-db")).queryByRole("menuitem", { name: "Schedule" })).toBeNull();
  });
});


// web W99 (canvas 00b): each row says its state as the design does, and offers the one action
// that state needs; the rest are under "⋯"
describe("Source rows by state", () => {
  const failed = (code: string) => ({ status: "failing" as const,
    latest_run: { status: "failed", error_code: code, started_ms: Date.now() - 3 * 86_400_000, finished_ms: null, kind: null } });

  it("names the problem: a sign-in refused or a source out of reach", () => {
    expect(problemOf("salesforce_auth_failed")).toBe("signin");
    expect(problemOf("token_expired")).toBe("signin");
    expect(problemOf("s3_unreachable")).toBe("unreachable");
    expect(problemOf("sql_connect_failed")).toBe("unreachable");
    expect(problemOf("tables_refused")).toBe("other");
    expect(problemOf(null)).toBe("other");
  });

  it("counts each source's assets in its own unit", () => {
    expect(assetCount("fs", 12480)).toBe("12,480 files");
    expect(assetCount("sql", 1)).toBe("1 table");
    expect(assetCount("salesforce", 8)).toBe("8 objects");
    expect(assetCount("m365mail", 2)).toBe("2 messages");
    expect(assetCount("slack", 3)).toBe("3 items");
  });

  it("offers Reconnect for a refused sign-in, Retry for a source out of reach", async () => {
    const saved = (name: string) => ({ name, kind: "sql", interval_minutes: null, created_by: "alex", created_ms: 1,
      scan_requested: false, settings: {}, credentials: { set: true, set_by: "alex", set_ms: 1 } });
    let asked = 0;
    mockFetch({
      "GET /v1/sources": { sources: [
        source("s", { name: "crm-db", kind: "sql", saved_source: true, ...failed("sql_auth_failed") }),
        source("u", { name: "share", folder_source: true, ...failed("source_unreachable") })] },
      "GET /v1/source-forms": FORMS, "GET /v1/saved-sources": { saved_sources: [saved("crm-db")] },
      "POST /v1/saved-sources/share/scan": () => { asked += 1; return { requested: true }; },
    });
    renderPage("admin");
    const user = userEvent.setup();
    const table = await connections();
    const signin = (await within(table).findByText("crm-db")).closest("tr")!;
    expect(signin.textContent).toContain("Sign-in failed");
    expect(signin.textContent).toContain("3 days ago");
    await user.click(await within(signin).findByRole("button", { name: "Reconnect crm-db" }));
    expect(await screen.findByRole("dialog", { name: "crm-db configuration" })).toBeTruthy();
    await user.keyboard("{Escape}");
    const away = within(table).getByText("share").closest("tr")!;
    expect(away.textContent).toContain("Can't reach");
    await user.click(within(away).getByRole("button", { name: "Retry share" }));
    expect(asked).toBe(1);
  });

  it("says Scanning now for the source being scanned, with View Scan", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [source("g", { name: "share", folder_source: true })] },
      "GET /v1/source-runs": { runs: [{ id: "r1", source: "share", status: "running" }], truncated: false },
    });
    renderPage("admin");
    const table = await connections();
    const row = (await within(table).findByText("share")).closest("tr")!;
    await vi.waitFor(() => expect(row.textContent).toContain("Scanning now"));
    expect(within(row).getByRole("link", { name: "View scan of share" }).getAttribute("href")).toBe("/scans");
  });

  it("moves through the ⋯ menu with the keyboard, and Escape returns to its button", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("a", { job_file: true })] } });
    renderPage();
    const user = userEvent.setup();
    const table = await connections();
    const button = within(table).getByRole("button", { name: "More actions for src-a" });
    expect(button.getAttribute("aria-haspopup")).toBe("menu");
    await user.click(button);
    const items = within(screen.getByRole("menu")).getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["View Job File", "Findings"]);
    expect(document.activeElement).toBe(items[0]);
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(items[1]);
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(items[0]);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
  });
});

// web W105 (canvas 00c, 00d): Add Source opens Add a Source; a connector chosen there is step 2
describe("Add a Source", () => {
  it("lists every connector by kind, searchable, with what is connected, and opens one as step 2", async () => {
    mockFetch({
      "GET /v1/sources": { sources: [source("p", { name: "payroll", kind: "sql" })] },
      "GET /v1/saved-sources": { saved_sources: [] }, "GET /v1/source-forms": FORMS,
    });
    renderPage("admin");
    const user = userEvent.setup();
    await connections();
    await user.click(screen.getAllByRole("button", { name: /Add Source/ })[0]);
    const step1 = await screen.findByRole("dialog", { name: "Add a Source" });
    expect(step1.textContent).toContain("Step 1 of 2");
    expect(within(step1).getByRole("list", { name: "Steps" }).textContent).toContain("2 · Connect and Schedule");
    const search = within(step1).getByRole("searchbox", { name: "Search connectors" });
    expect(document.activeElement).toBe(search);
    expect(within(step1).getAllByRole("button", { name: /^Connect / })).toHaveLength(CONNECTORS.length);
    // the SQL card has the payroll source; each kind under its own heading
    const sql = within(step1).getByRole("button", { name: "Connect SQL database" }).closest("li")!;
    expect(sql.textContent).toContain("1 connected");
    expect(sql.textContent).toContain("A read-only database user");
    expect(within(step1).getByRole("heading", { name: /Database · Tables and collections/ })).toBeTruthy();
    await user.type(search, "mongo");
    expect(within(step1).getAllByRole("button", { name: /^Connect / }).map((b) => b.getAttribute("aria-label")))
      .toEqual(["Connect MongoDB"]);
    await user.clear(search);
    await user.type(search, "nothing like it");
    expect(within(step1).getByRole("status").textContent).toContain("No connector matches");
    await user.clear(search);
    await user.click(within(step1).getByRole("button", { name: "Connect SQL database" }));
    const step2 = await screen.findByRole("dialog", { name: "Connect SQL database" });
    expect(screen.queryByRole("dialog", { name: "Add a Source" })).toBeNull();
    expect(step2.textContent).toContain("Step 2 of 2");
    expect(step2.textContent).toContain("Database · A read-only database user");
    expect(within(step2).getByRole("listitem", { current: "step" }).textContent).toBe("2 · Connect and Schedule");
    await user.click(within(step2).getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("dialog", { name: "Add a Source" })).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Connect SQL database" })).toBeNull();
  });

  it("gives anyone else the job file as step 2", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage("viewer");
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("button", { name: /Add Source/ }))[0]);
    const step1 = await screen.findByRole("dialog", { name: "Add a Source" });
    await user.click(within(step1).getByRole("button", { name: "View job file for MongoDB" }));
    const step2 = await screen.findByRole("dialog", { name: "Add MongoDB With a Job File" });
    expect(step2.textContent).toContain("Step 2 of 2");
    await user.click(within(step2).getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("dialog", { name: "Add a Source" })).toBeTruthy();
  });

  it("is not step 2 when a connector is set up from the catalog on the page", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] }, "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/source-forms": FORMS });
    renderPage("admin");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Set up SQL database" }));
    const panel = await screen.findByRole("dialog", { name: "SQL database configuration" });
    expect(panel.textContent).not.toContain("Step 2 of 2");
    expect(within(panel).queryByRole("button", { name: "Back" })).toBeNull();
  });
});
