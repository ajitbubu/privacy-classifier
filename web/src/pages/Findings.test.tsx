import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { FindingRow, FindingsPage } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { Findings, tabCount } from "./Findings";

function row(id: string, extra: Partial<FindingRow> = {}): FindingRow {
  return { id, kind: "upload", entity: "EMAIL", type_name: "Email address", category: "pi",
           shape: "XXXXX.XXXXXX@XXXXXXX.XXX", shape_is_example: false, score: null,
           validation: "format_checked", detectors: ["rules"], status: "awaiting", reason: null,
           style: null, source_id: "scan-1", source_name: "Q3 records", source_kind: "upload",
           location: "notes.txt", locus: "txt/line/1", file_id: "file-1", found_ms: Date.now(),
           packs: ["GDPR"], ...extra };
}

function page(extra: Partial<FindingsPage> = {}): FindingsPage {
  return { scope: "uploads", unit: "items",
           status_counts: { awaiting: 2, not_redacted: 1, redacted: 5 },
           category_counts: [{ id: "pi", awaiting: 2, not_redacted: 1, redacted: 5 }],
           sources: [{ id: "scan-1", name: "Q3 records" }],
           packs: [{ id: "GDPR", label: "GDPR" }],
           total: 3, offset: 0, limit: 50,
           rows: [row("o1"), row("o2"), row("o3", { status: "not_redacted", reason: "kept_by_reviewer" })],
           truncated: false, ...extra };
}

function renderPage(path = "/findings", role: "viewer" | "reviewer" = "reviewer") {
  return render(
    <AsRole role={role}><MemoryRouter initialEntries={[path]}><AnnouncerProvider><Findings /></AnnouncerProvider></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Findings", () => {
  // web W25, web K15
  it("lists upload items needing action with their shapes and counts", async () => {
    const fetchMock = mockFetch({ "GET /v1/findings": page() });
    renderPage();
    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).getAllByText("XXXXX.XXXXXX@XXXXXXX.XXX")).toHaveLength(3);
    expect(screen.getByRole("tab", { name: /Needs Action 3/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Redacted 5/ })).toBeTruthy();
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/findings?scope=uploads&status=needs_action");
    const totals = screen.getByRole("region", { name: "Totals" });
    expect(totals.textContent).toContain("8");  // 2 + 1 + 5 items
    expect(totals.textContent).toContain("Awaiting Review");
  });

  // gap T132 (infra T10): pages by row: Next asks for the rows after the page's last row
  it("pages by the last row seen, and back", async () => {
    const fetchMock = mockFetch({
      "GET /v1/findings": (init: RequestInit) => init && page({ total: 120, next_after: "o3" }),
    });
    renderPage();
    const user = userEvent.setup();
    await screen.findByRole("table");
    expect(screen.getByRole("button", { name: "Previous page" })).toHaveProperty("disabled", true);
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).toContain("after=o3"));
    expect(String(fetchMock.mock.lastCall![0])).not.toContain("offset");
    await waitFor(() => expect(document.querySelector(".fd-pages")!.textContent).toContain("51–53"));
    expect(screen.getByRole("button", { name: "Page 2" }).getAttribute("aria-current")).toBe("page");
    await user.click(screen.getByRole("button", { name: "Previous page" }));
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).not.toContain("after="));
  });

  it("starts again at the first page when the row it paged after is gone", async () => {
    let calls = 0;
    const fetchMock = mockFetch({
      "GET /v1/findings": (init: RequestInit) => {
        calls += 1;
        if (calls === 2) return new Response(JSON.stringify({ detail: "after_not_found" }), { status: 400 });
        return init && page({ total: 120, next_after: "o3" });
      },
    });
    renderPage();
    await screen.findByRole("table");
    await userEvent.setup().click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(calls).toBeGreaterThanOrEqual(3));
    expect(String(fetchMock.mock.lastCall![0])).not.toContain("after=");
    // review fix (gap T132): the restart is said, not silent
    expect((await screen.findByText(/list starts again at the first page/)).getAttribute("role")).toBe("status");
  });

  // review fix (gap T132): Next follows next_after, and a later page emptied meanwhile offers the way back
  it("goes on while the server names a next row, and an emptied page leads back", async () => {
    let calls = 0;
    const fetchMock = mockFetch({
      "GET /v1/findings": (init: RequestInit) => {
        calls += 1;
        // the total says one page, but the server still names a row after it
        return init && (calls === 1 ? page({ total: 3, limit: 3, next_after: "o3" })
                                    : page({ total: 3, offset: null, rows: [], next_after: null }));
      },
    });
    renderPage();
    const user = userEvent.setup();
    await screen.findByRole("table");
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).toContain("after=o3"));
    expect(await screen.findByText("No more findings")).toBeTruthy();
    expect(screen.queryByText("No findings match these filters")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Previous Page" }));
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).not.toContain("after="));
  });

  it("switches to connected sources, a separate scope counted in values", async () => {
    const fetchMock = mockFetch({
      "GET /v1/findings": (init: RequestInit) => init && page({ scope: "sources", unit: "values",
        status_counts: { open: 4, not_sensitive: 1 }, category_counts: [{ id: "cred", open: 4, not_sensitive: 1 }],
        rows: [row("f1", { kind: "source", status: "open", reason: "report_only_source", shape_is_example: true,
                           source_kind: "fs", source_name: "share" })], total: 1 }),
    });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Connected Sources" }));
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).toContain("scope=sources"));
    expect(await screen.findByRole("tab", { name: /Not Sensitive 1/ })).toBeTruthy();
    expect(document.querySelector(".fd-pages")!.textContent).toContain("of 1 values");
    expect(screen.getByText("(example shape of the data type)", { exact: false })).toBeTruthy();
  });

  it("filters by category and asks the API with it", async () => {
    const fetchMock = mockFetch({ "GET /v1/findings": page() });
    renderPage();
    const pi = await screen.findByRole("button", { name: /PI · Personal|^PI/ });
    await userEvent.setup().click(pi);
    expect(pi.getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(String(fetchMock.mock.lastCall![0])).toContain("category=pi"));
  });

  it("opens a status tab from a link (Redaction's Review)", async () => {
    const fetchMock = mockFetch({ "GET /v1/findings": page() });
    renderPage("/findings?status=awaiting&category=phi");
    await screen.findByRole("table");
    expect(String(fetchMock.mock.calls[0][0])).toContain("status=awaiting");
    expect(String(fetchMock.mock.calls[0][0])).toContain("category=phi");
  });

  it("opens the page already filtered from a link", async () => {
    const fetchMock = mockFetch({ "GET /v1/findings": page() });
    renderPage("/findings?scope=sources&category=cred");
    await screen.findByRole("table");
    expect(String(fetchMock.mock.calls[0][0])).toContain("scope=sources");
    expect(String(fetchMock.mock.calls[0][0])).toContain("category=cred");
  });

  it("shows a finding's detail with its reason and a way into the file", async () => {
    mockFetch({
      "GET /v1/findings": page(),
      "GET /v1/findings/uploads/o3": { ...row("o3", { status: "not_redacted", reason: "kept_by_reviewer", score: 0.71,
                                                      detectors: ["gliner2/2.2.0"] }),
                                       history: [{ what: "found", actor: null, at_ms: 1 },
                                                 { what: "decision_keep", actor: "alex", at_ms: 2 }] },
    });
    renderPage();
    const buttons = await screen.findAllByRole("button", { name: /Open finding: Email address in notes.txt/ });
    await userEvent.setup().click(buttons[2]);
    const detail = await screen.findByRole("complementary", { name: /XXXXX/ });
    expect(within(detail).getByText("Kept by reviewer")).toBeTruthy();
    expect(detail.textContent).toContain("71% · a model score, not calibrated");
    expect(within(detail).getByText("Set to Keep")).toBeTruthy();
    expect(within(detail).getByRole("link", { name: "Review in File" }).getAttribute("href"))
      .toBe("/scans/scan-1/detections?file=file-1");
  });

  it("lets a reviewer mark a source value not sensitive, with a reason", async () => {
    const detail = { ...row("f1", { kind: "source", status: "open", reason: "report_only_source",
                                    source_name: "share", source_kind: "fs" }),
                     history: [{ what: "found", actor: null, at_ms: 1 }] };
    const fetchMock = mockFetch({
      "GET /v1/findings": page({ scope: "sources", unit: "values", rows: [detail], total: 1,
                                 status_counts: { open: 1, not_sensitive: 0 } }),
      "GET /v1/findings/sources/f1": detail,
      "PUT /v1/findings/f1/suppression": { finding_id: "f1" },
    });
    renderPage("/findings?scope=sources");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Open finding/ }));
    const button = await screen.findByRole("button", { name: "Mark Not Sensitive" });
    await user.click(button);
    expect(await screen.findByRole("alert")).toBeTruthy();  // a reason is needed
    await user.type(screen.getByLabelText("Why it isn't personal data"), "Test fixture");
    await user.click(button);
    await waitFor(() => {
      const put = fetchMock.mock.calls.find(([, init]) => (init as RequestInit)?.method === "PUT");
      expect(JSON.parse(String((put![1] as RequestInit).body))).toEqual({ reason: "Test fixture" });
    });
  });

  it("offers no marking to a viewer", async () => {
    const detail = { ...row("f1", { kind: "source", status: "open" }), history: [] };
    mockFetch({ "GET /v1/findings": page({ scope: "sources", rows: [detail] }),
                "GET /v1/findings/sources/f1": detail });
    renderPage("/findings?scope=sources", "viewer");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Open finding/ }));
    await screen.findByText("History");
    expect(screen.queryByRole("button", { name: "Mark Not Sensitive" })).toBeNull();
  });

  it("says zero found is not the same as no personal data", async () => {
    mockFetch({ "GET /v1/findings": page({ status_counts: { awaiting: 0, not_redacted: 0, redacted: 0 },
                                           category_counts: [], rows: [], total: 0 }) });
    renderPage();
    expect(await screen.findByText(/Zero found doesn't mean the files hold no personal data/)).toBeTruthy();
  });

  it("exports what the filters show, as a download link", async () => {
    mockFetch({ "GET /v1/findings": page() });
    renderPage();
    const link = await screen.findByRole("link", { name: "Export CSV" });
    expect(link.getAttribute("href")).toBe("/api/v1/findings/export?scope=uploads&status=needs_action");
  });

  // canvas 04a: the first finding is open until another is chosen; an item no approval
  // covers says why it isn't redacted yet
  it("opens the first finding, and says why an awaiting item isn't redacted", async () => {
    mockFetch({ "GET /v1/findings": page(), "GET /v1/findings/uploads/o1": { ...row("o1"), history: [] } });
    renderPage();
    const detail = await screen.findByRole("complementary", { name: /XXXXX/ });
    expect(detail.textContent).toContain("Waiting for a reviewer to approve its redaction");
    expect(within(detail).getByRole("link", { name: "Review and Redact" }).getAttribute("href")).toBe("/scans/scan-1/redaction");
    expect(screen.getAllByRole("button", { name: /Open finding/ })[0].getAttribute("aria-current")).toBe("true");
  });

  it("counts tabs from the status counts", () => {
    const counts = { awaiting: 2, not_redacted: 1, redacted: 5 };
    expect(tabCount("uploads", "needs_action", counts)).toBe(3);
    expect(tabCount("uploads", "all", counts)).toBe(8);
    expect(tabCount("sources", "needs_action", { open: 4, not_sensitive: 1 })).toBe(4);
  });

  // web W39: the data types needing the most action, beside the categories
  it("lists the top data types that need action", async () => {
    mockFetch({ "GET /v1/findings": page({ type_counts: [
      { entity: "EMAIL", name: "Email address", category: "pi", count: 2 },
      { entity: "PHONE", name: "Phone number", category: "pi", count: 1 }] }) });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Breakdown" }));  // web W74
    const card = (await screen.findByRole("heading", { name: "Top Data Types" })).closest("section")!;
    const rows = within(card).getAllByRole("listitem").map((li) => li.textContent);
    expect(rows).toEqual(["Email address2", "Phone number1"]);
  });

  // An older server sends no type_counts: say nothing rather than "nothing needs action".
  it("leaves the top data types out when the server does not send them", async () => {
    mockFetch({ "GET /v1/findings": page() });
    renderPage();
    await screen.findByRole("heading", { name: "Needs action by category" });
    await userEvent.setup().click(screen.getByRole("tab", { name: "Breakdown" }));
    expect(screen.queryByRole("heading", { name: "Top Data Types" })).toBeNull();
    expect(screen.queryByText("No data type in this view needs action.")).toBeNull();
  });

  // An empty list under the page's filters is said for this view only, never as an all-clear.
  it("says no data type in this view needs action when the list is empty", async () => {
    mockFetch({ "GET /v1/findings": page({ type_counts: [] }) });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Breakdown" }));
    const card = (await screen.findByRole("heading", { name: "Top Data Types" })).closest("section")!;
    expect(within(card).getByText("No data type in this view needs action.")).toBeTruthy();
    expect(within(card).queryByRole("listitem")).toBeNull();
  });

  // web W74 (the canvas's S2): the breakdown per category keeps uploads and sources apart, and
  // the redaction log lists redaction jobs; sources are never redacted in place
  it("breaks findings down by category and lists the redaction jobs", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/findings": page(), "GET /v1/redaction": { totals: { redacted: 0, awaiting: 0, files_written: 0, files_not_redacted: 0 },
      styles: [], waiting: [], jobs: [{ scan_id: "u1", scan_name: "Q3 records", run_id: "r1", state: "completed", approved_by: "asha",
        approved_ms: 1, finished_ms: 2, items_redacted: 5, files_total: 2, files_done: 2, files_written: 2, files_not_redacted: 0,
        reasons: [], downloadable: true, files_state: "present" }] } });
    renderPage();
    await user.click(await screen.findByRole("tab", { name: "Breakdown" }));
    expect(screen.getByRole("region", { name: "By category" }).textContent).toMatch(/redacted · \d+ open/);
    await user.click(screen.getByRole("tab", { name: "Redaction Log" }));
    const log = await screen.findByRole("table", { name: "Redaction Log" });
    expect(log.textContent).toContain("Q3 records");
    expect(within(log).getByRole("link", { name: "Open Log" }).getAttribute("href")).toBe("/scans/u1/results?tab=redacted");
  });
});
