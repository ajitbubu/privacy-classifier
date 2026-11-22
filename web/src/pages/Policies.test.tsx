import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Policy } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { byCategory, Policies, policyRows } from "./Policies";

const SAVED: Policy = { id: "p1", name: "HR default", created_by: "alex", created_ms: Date.now(), pack: "GDPR",
                        data_types: ["PERSON", "EMAIL", "BANK_ACCOUNT"], mode: "strict", style: "label",
                        style_options: { asterisk_char: "*", asterisk_fixed: false, label_brackets: "square",
                                         label_case: "upper", partial_keep: 4, partial_side: "end",
                                         label_numbered: false, label_text: {} },
                        overrides: {} } as Policy;

function renderPage(role: "viewer" | "reviewer" | "admin" = "admin") {
  return render(<AsRole role={role}><MemoryRouter><AnnouncerProvider><Policies /></AnnouncerProvider></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Policies", () => {
  // web W27 (part)
  it("lists the built packs and the saved policies", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [SAVED] } });
    renderPage();
    const table = await screen.findByRole("table", { name: "Policies" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("GDPR"), expect.stringContaining("HR default")]);
    expect(rows[1].textContent).toContain("Strict · Label");
    expect(screen.queryByText("Everything")).toBeNull();  // not a regulation pack
  });

  it("shows a policy's data types by category and how it masks", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [SAVED] } });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: /HR default/ }));
    const detail = await screen.findByRole("complementary", { name: "HR default" });
    expect(within(detail).getByText("Data types it looks for · 3 on")).toBeTruthy();
    expect(detail.textContent).toMatch(/PI.*2 of \d/);  // canvas 05a: category, examples, "2 of N"
    expect(within(detail).getByText(/e\.g\. \[PERSON\]/)).toBeTruthy();
    expect(within(detail).getByText("One reviewer approves each redaction job")).toBeTruthy();
  });

  it("duplicates a saved policy for an admin", async () => {
    const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [SAVED] },
                                  "POST /v1/policies": { ...SAVED, id: "p2", name: "Copy of HR default" } });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /HR default/ }));
    await user.click(await screen.findByRole("button", { name: "Duplicate" }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => (init as RequestInit)?.method === "POST");
      expect(JSON.parse(String((post![1] as RequestInit).body)).name).toBe("Copy of HR default");
    });
  });

  it("offers a reviewer no duplicate or create", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [SAVED] } });
    renderPage("reviewer");
    await userEvent.setup().click(await screen.findByRole("button", { name: /HR default/ }));
    await screen.findByRole("complementary", { name: "HR default" });
    expect(screen.queryByRole("button", { name: "Duplicate" })).toBeNull();
    // canvas 05a (Built Today): policies are saved from Configure Detection, so no Create button.
    expect(screen.queryByRole("button", { name: "Create Policy" })).toBeNull();
  });

  // canvas 05a: a built pack can be duplicated too, with Configure Detection's defaults
  it("duplicates a built pack as the start of your own policy", async () => {
    const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [] },
                                  "POST /v1/policies": { ...SAVED, id: "p3", name: "Copy of GDPR" } });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /^GDPR/ }));
    await user.click(await screen.findByRole("button", { name: "Duplicate" }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => (init as RequestInit)?.method === "POST");
      const body = JSON.parse(String((post![1] as RequestInit).body));
      expect(body).toMatchObject({ name: "Copy of GDPR", pack: "GDPR", mode: "balanced", style: "label" });
    });
  });

  it("counts each pack's data types per category", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/policies": { policies: [] } });
    renderPage();
    const matrix = await screen.findByRole("table", { name: "Data types per pack and category" });
    const gdpr = within(matrix).getByText("GDPR").closest("tr")!;
    expect(gdpr.textContent).toContain("3 of 3");
    expect(gdpr.textContent).toContain("none");  // no financial type
  });

  it("builds rows and groups by category", () => {
    const rows = policyRows(CATALOG, [SAVED]);
    expect(rows.map((r) => r.kind)).toEqual(["pack", "saved"]);
    expect(byCategory(CATALOG, ["EMAIL", "BANK_ACCOUNT"])).toEqual([["pi", ["EMAIL"]], ["pfi", ["BANK_ACCOUNT"]]]);
  });
});
