import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { mockFetch } from "../test/mockApi";
import { overviewData } from "../test/overview";
import { AsRole } from "../test/asRole";
import { attentionCopy, greeting, Overview } from "./Overview";

function renderPage(path = "/") {
  return render(<AsRole role="reviewer"><MemoryRouter initialEntries={[path]}><Overview /></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Overview", () => {
  // web W26 (PRD V4), web K15
  it("shows upload items and source values apart, never added together", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Connected Sources" });
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    // web W129 (08a): source values and upload items in their own cards, each saying which
    const values = within(kpis).getByRole("region", { name: "Sensitive Values" });
    expect(values.textContent).toContain("31+27 this weekIn connected sources");
    const redacted = within(kpis).getByRole("region", { name: "Redacted" });
    expect(redacted.textContent).toContain("75%2 awaiting review");  // 9 of 12 upload items
    expect(redacted.textContent).toContain("Items in uploads; a scan never changes a source");
    expect(kpis.textContent).not.toContain("43");  // web K15: never 12 + 31
    expect(screen.getByText(/in 5 files scanned\./)).toBeTruthy();
  });

  it("greets the signed-in person by name, not the canvas's sample name", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    // web W83: the greeting above the title, the canvas's line under it
    expect(await screen.findByText(/^Good (morning|afternoon|evening), asha$/)).toBeTruthy();
    expect(screen.getByText("Where sensitive data lives across your sources, and how much of it is protected.")).toBeTruthy();
    expect(screen.queryByText(/Priya/)).toBeNull();
    expect([greeting(9), greeting(14), greeting(20)]).toEqual(
      ["Good morning", "Good afternoon", "Good evening"]);
  });

  it("lists what needs attention, each linking to where it is fixed", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const section = await screen.findByRole("region", { name: /Needs Your Attention/ });
    const review = within(section).getByRole("link", { name: /2 items awaiting review/ });
    expect(review.getAttribute("href")).toBe("/scans/u1/preview");  // web W83: the canvas's Review
    expect(within(section).getByText("crm-db couldn't be scanned")).toBeTruthy();
    expect(within(section).getByRole("link", { name: /crm-db couldn't be scanned/ }).getAttribute("href"))
      .toBe("/sources");  // web W22
  });

  it("says when nothing is waiting, without calling the data safe", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ attention: [] }) });
    renderPage();
    expect(await screen.findByText("No reviews, failures or secrets are waiting.")).toBeTruthy();
    // "how much of it is protected" is the canvas's line about the share redacted
    expect(document.body.textContent?.replace("how much of it is protected", "")).not.toMatch(/\bsafe\b|compliant|protected/i);
  });

  // web K16
  it("ranks hotspots with their unit and risk", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("share");
    expect(rows[0].textContent).toContain("31 values");
    expect(rows[0].textContent).toContain("High");
    expect(rows[1].textContent).toContain("3 items");
    expect(within(rows[1]).getByRole("link", { name: "Q3 records" }).getAttribute("href"))
      .toBe("/scans/u1/results");
  });

  // web W98: every connector is named, not only the first ten
  it("names each hotspot's source kind as the Sources page does", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ hotspots: [
      { kind: "source", id: "s9", name: "crm", source_kind: "salesforce", unit: "values", unredacted: 4,
        top_category: "pi", risk: "medium" }] }) });
    renderPage();
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Salesforce")).toBeTruthy();
    expect(within(table).queryByText("salesforce")).toBeNull();
  });

  // web W98: the percent the scan's own page shows (bytes), not files finished of all
  it("shows active scans with the scan page's progress", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const bar = await screen.findByRole("progressbar", { name: "HR forms progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("37");
    expect(screen.getByRole("link", { name: "View All 1" }).getAttribute("href")).toBe("/scans");
  });

  // web W100 (canvas 00a): a connected source's scan is listed with its kind and assets
  it("lists a source's scan among the active scans", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ active_scans: { count: 2, scans: [
      { kind: "upload", id: "u2", name: "HR forms", state: "running", files_finished: 1, files_total: 4, percent: 37 },
      { kind: "source", id: "r1", name: "claims-archive", source_kind: "s3", state: "paused",
        files_finished: 3, files_total: 10, percent: 30 }] } }) });
    renderPage();
    const bar = await screen.findByRole("progressbar", { name: "claims-archive progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("30");
    const link = bar.closest("a")!;
    expect(link.getAttribute("href")).toBe("/scans");
    expect(link.textContent).toContain("Amazon S3 and compatible stores · 10 files");
  });

  // web K12, W72: Policies in Use is the packs the API sends whose data types were found
  // web W117 (08a): each pack a row, its connected sources as a bar, most sources first
  it("shows the packs in use as rows, most sources first, each with its share of upload items redacted", async () => {
    const data = overviewData();
    mockFetch({ "GET /v1/overview": { ...data, regulations: [
      { id: "GDPR", label: "GDPR", found: 0, redacted: 0, upload_scans: 3, sources: 1 },
      ...data.regulations] } });
    renderPage();
    const packs = await screen.findByRole("region", { name: "Policies in Use" });
    const rows = within(packs).getAllByRole("listitem");
    expect(rows.map((li) => li.textContent)).toEqual([
      "DPDP Act 202375% of upload items redacted2 sources1 upload", "GDPRNo upload items1 source3 uploads"]);
    expect(rows.map((li) => li.querySelector<HTMLElement>(".ov-reg-bar > span")!.style.width)).toEqual(["100%", "50%"]);
    expect(within(packs).queryByText("HIPAA")).toBeNull();  // nothing of it found
    expect(screen.queryByText("PCI DSS")).toBeNull();
  });

  it("asks for the chosen period", async () => {
    const fetchMock = mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Key numbers" });
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/overview?weeks=8");
    // web W83: the canvas's date range, as weeks of the chart
    const period = screen.getByRole("group", { name: "Date range" });
    expect(within(period).getByRole("button").textContent).toContain("Last 8 weeks");
    await userEvent.setup().click(within(period).getByRole("button"));
    await userEvent.setup().click(await screen.findByRole("option", { name: "Last 90 days" }));
    await waitFor(() => expect(fetchMock.mock.calls.map(([u]) => String(u)))
      .toContain("/api/v1/overview?weeks=13"));
    expect(screen.getByText("Items in uploads, last 90 days.")).toBeTruthy();
  });

  // web W72 (the canvas's 00a Overview): stat cards with icons; the weekly chart and the packs on
  // the page, nothing folded away
  it("lays out the canvas's cards, nothing folded", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Connected Sources" });
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    expect(kpis.querySelectorAll(".kpi-card .kpi-icon svg")).toHaveLength(4);  // web W129
    expect(document.querySelector("details")).toBeNull();
    for (const name of ["Data Sources", "Data Objects", "Sensitive Data by Category", "Discovery Coverage",
                        "Found and Redacted, by Week", "Risk Hotspots", "Active Scans", "Policies in Use"]) {
      expect(screen.getByRole("heading", { name })).toBeTruthy();
    }
  });

  // web W112: the person flow starts from the Overview, for an admin only (as the lookup API)
  it("offers Find a Person to an admin only", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Data Sources" });
    expect(screen.queryByRole("link", { name: "Find a Person" })).toBeNull();
    render(<AsRole role="admin"><MemoryRouter><Overview /></MemoryRouter></AsRole>);
    expect((await screen.findByRole("link", { name: "Find a Person" })).getAttribute("href")).toBe("/lookup");
  });

  it("words every kind of attention item", () => {
    expect(attentionCopy({ kind: "secrets", tone: "warning", items: 2, values: 1 }).fix)
      .toBe("2 items in uploads not redacted, 1 value in connected sources. Review them and rotate them.");
    expect(attentionCopy({ kind: "scan_failed", tone: "destructive", scan_id: "x", scan_name: "Q" }))
      .toMatchObject({ title: "Q failed", to: "/scans/x/results" });
    expect(attentionCopy({ kind: "awaiting_review", tone: "warning", count: 5, scans: 3,
                           scan_id: "x", scan_name: "Q" }).fix).toBe("In 3 scans. Q has the most.");
    // web W117 (08a): a source nobody answers for; only an administrator can assign one
    expect(attentionCopy({ kind: "no_owner", tone: "warning", count: 1, source_name: "hr-share" }, true))
      .toEqual({ title: "hr-share has no owner",
                 fix: "An owner answers for a source's findings and decides what happens to them.",
                 cta: "Assign", to: "/inventory?view=ownership" });
    expect(attentionCopy({ kind: "no_owner", tone: "warning", count: 3, source_name: "archive" }))
      .toMatchObject({ title: "3 sources have no owner", cta: "View",
                       fix: "archive and 2 others. An owner answers for a source's findings and decides what happens to them." });
  });

  // web W117 (08a): when the last scan finished, or that nothing has been
  it("says when the last scan finished", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ last_scan_ms: Date.UTC(2026, 9, 16, 12) }) });
    renderPage();
    expect(await screen.findByText(/Last scan .*Oct 16, 2026/)).toBeTruthy();
  });

  it("says nothing has been scanned before the first scan", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ last_scan_ms: null }) });
    renderPage();
    expect(await screen.findByText(/Nothing has been scanned yet/)).toBeTruthy();
  });

  // web W83: Risk Hotspots' All Sources; each pack with its region; the Sentinel extras gone
  it("links All Sources, names each pack's region, and has no Sentinel extras", async () => {
    const data = overviewData();
    mockFetch({ "GET /v1/overview": { ...data, regulations: data.regulations.map((g) => ({ ...g, region: "India" })) } });
    renderPage();
    expect((await screen.findByRole("link", { name: "All Sources" })).getAttribute("href")).toBe("/sources");
    const packs = screen.getByRole("region", { name: "Policies in Use" });
    expect(within(packs).getByText(/^India · /)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Redaction Style Mix" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Riskiest Systems" })).toBeNull();
  });

  // web W120: the Overview by organization and department, and by application
  it("ranks hotspots by application, the sources in none among them", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("table", { name: "Risk hotspots" });
    const by = screen.getByRole("group", { name: "Hotspots by" });
    await userEvent.click(within(by).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "By application" }));
    const table = await screen.findByRole("table", { name: "Risk hotspots by application" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      "PayrollAcme India · HR21 valuesPIHigh", "No applicationSources in no application10 valuesPIMedium"]);
    expect(within(rows[1]).getByRole("link").getAttribute("href")).toBe("/inventory?application=none");
  });

  it("compares the applications' values by category on one scale, with an All row and a table", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const list = await screen.findByRole("list", { name: "Sensitive values by application" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => within(r).getAllByText(/./)[0].textContent)).toEqual(["All", "Payroll", "No application"]);
    const bars = rows.map((r) => within(r).getByRole("img"));
    expect(bars[1].getAttribute("aria-label")).toBe("Payroll: 21 values; PI 15, PFI 5, Credentials 1");
    const widths = bars.map((b) => (b.firstElementChild as HTMLElement).style.width);
    expect(widths[0]).toBe("100%");  // the All row sets the scale
    expect(parseFloat(widths[1])).toBeCloseTo(67.74, 1);  // 21 of 31
    expect(within(bars[1]).getByText("", { selector: "[data-tip='Payroll · PI: 15 · 71%']" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Show as Table" }));
    const table = screen.getByRole("table", { name: "Sensitive values by application" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["Application", "PI", "PFI", "Credentials", "Total", "Sources"]);
    expect(within(table).getAllByRole("row")[1].textContent).toBe("All20101312");
  });

  it("says how to group sources when none is in an application", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ by_application: [
      { id: null, name: null, organization: null, department: null, sources: 2, values: 4,
        categories: [{ id: "pi", count: 4 }], top_category: "pi", risk: "low" }] }) });
    renderPage();
    const list = await screen.findByRole("list", { name: "Sensitive values by application" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);  // no All row for one row
    expect(screen.getByRole("link", { name: "Data Ecosystem's Applications tab" }).getAttribute("href"))
      .toBe("/inventory?tab=applications");
  });

  it("narrows the source figures to an organization and says uploads are left out", async () => {
    const fetchMock = mockFetch({
      "GET /v1/overview": overviewData(),
      "GET /v1/applications": { applications: [
        { id: "app-1", name: "Payroll", organization: "Acme India", department: "HR", owner: null, sources: 1 },
        { id: "app-2", name: "Claims", organization: "Acme UK", department: "HR", owner: null, sources: 0 }] },
    });
    const { unmount } = renderPage();
    const scope = await screen.findByRole("group", { name: "Show data for" });
    await userEvent.click(within(within(scope).getByRole("group", { name: "Organization" })).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "Acme UK" }));
    await waitFor(() => expect(fetchMock.mock.calls.map(([u]) => String(u)))
      .toContain("/api/v1/overview?weeks=8&organization=Acme+UK"));
    unmount();

    mockFetch({
      "GET /v1/overview": overviewData({ scope: { organization: "Acme India", department: null, applications: 1, sources: 1 },
                                         uploads: { found: 0, redacted: 0, not_redacted: 0, awaiting: 0, files: 0 } }),
      "GET /v1/applications": { applications: [] },
    });
    renderPage("/?organization=Acme%20India");
    expect((await screen.findByRole("status")).textContent).toBe(
      "Showing the connected sources of 1 application in Acme India: 1 source. Uploaded files belong to no application, so they're left out.");
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    // web W129: the design's four cards; uploads belong to no application, so Redacted says so
    expect(within(kpis).getByRole("region", { name: "Sensitive Values" }).textContent).toContain("31");
    expect(within(kpis).getByRole("region", { name: "Redacted" }).textContent)
      .toBe("Redacted—Uploads belong to no application, so they're left out here.");
    expect(screen.getByText(/Every card shows Acme India · /)).toBeTruthy();
    expect(screen.queryByRole("tablist", { name: "Count found in" })).toBeNull();  // no Uploads tab
    expect(screen.getByText(/this chart is empty while showing Acme India/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show All" })).toBeTruthy();  // the scope is kept in the address
  });

  // --- web W129 (08a): the key numbers, untagged elements, and attention last -----------------
  it("counts data elements as columns in tables, rounded down, and says what isn't one", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ elements: { tables: 3, listed: 2000, read: 1999 } }) });
    renderPage();
    const card = await screen.findByRole("region", { name: "Data Elements Scanned" });
    expect(card.textContent).toContain("99.9%1 left");  // never 100% while one is left
    expect(within(card).getByRole("list", { name: "Data elements, columns in tables" }).textContent)
      .toBe("Read1,999Columns in 3 tables2,000");
    expect(card.textContent).toContain("An element is a column. Collections, files and mailboxes are counted as objects.");
    expect(within(card).getByRole("link", { name: "Data Elements Scanned" }).getAttribute("href")).toBe("/inventory?tab=objects");
  });

  it("shows no elements figure before a table is read", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ elements: { tables: 0, listed: 0, read: 0 } }) });
    renderPage();
    const card = await screen.findByRole("region", { name: "Data Elements Scanned" });
    expect(card.textContent).toBe("Data Elements Scanned—No table has been read yet. Collections, files and mailboxes are counted as objects.");
  });

  it("splits connected sources by hosting and counts their applications", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const card = await screen.findByRole("region", { name: "Connected Sources" });
    expect(card.textContent).toContain("21 application");
    expect(within(card).getByRole("list", { name: "Connected sources by hosting" }).textContent)
      .toBe("On-prem1Hosting not set1");  // a hosting with no source is left out
  });

  it("shows new source values by week, the latest as this week's chip, with every number in words", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const card = await screen.findByRole("region", { name: "Sensitive Values" });
    expect(card.textContent).toContain("31+27 this week");
    const bars = within(card).getByRole("img");
    expect(bars.getAttribute("aria-label")).toMatch(/^New values by week, week of .*: 0, .*: 4, week of .*: 27$/);
    expect(within(card).getByRole("list", { name: "Sensitive values in connected sources" }).textContent)
      .toBe("New per week, last 8 weeks31PI of all65%");
  });

  it("says why elements aren't tagged when no policy file is set or it can't be used", () => {
    expect(attentionCopy({ kind: "policy_not_set", tone: "warning", status: "not_set" }))
      .toMatchObject({ title: "Elements aren't tagged: no policy file is set", cta: "" });
    expect(attentionCopy({ kind: "policy_not_set", tone: "warning", status: "error", code: "policy_invalid" }).fix)
      .toBe("Fix the file PII_POLICY_PATH names (policy_invalid); until then no confirmed element has a tag.");
  });

  it("lists what needs attention last, each action a button that names its item", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const section = await screen.findByRole("region", { name: /Needs Your Attention/ });
    const policies = screen.getByRole("region", { name: "Policies in Use" });
    expect(policies.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const review = within(section).getByRole("link", { name: "Review: 2 items awaiting review" });
    expect(review.textContent).toBe("Review");
  });
});
