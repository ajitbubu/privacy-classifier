import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AnnouncerProvider } from "../components/Announcer";
import { saveSetup, defaultSetup } from "../setup";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { RedactionStyle } from "./RedactionStyle";

afterEach(() => { vi.unstubAllGlobals(); window.sessionStorage.clear(); });

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/scans/s1/style"]}>
      <AnnouncerProvider>
        <Routes>
          <Route path="/scans/:id/style" element={<RedactionStyle />} />
          <Route path="/scans/:id" element={<h1>Progress page</h1>} />
        </Routes>
      </AnnouncerProvider>
    </MemoryRouter>);
}

const DRAFT = { id: "s1", state: "draft", files_total: 2, config: {} };

describe("Redaction Style", () => {
  it("previews every style from catalog examples", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT });
    renderPage();
    const compare = await screen.findByRole("heading", { name: "How Each Style Looks" });
    const list = compare.closest("section")!;
    expect(within(list).getByText("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]")).toBeTruthy();
    expect(within(list).getByText(/\+\*\* \*\*\*\*\* \*3210/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /Start Detection/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Start Scan/ })).toBeNull();
  });

  it("starts detection with the setup and the per-type styles", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG), mode: "strict", style: "blackout",
                      overrides: { PHONE: "partial" } });
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT,
      "PUT /v1/upload-scans/s1/decisions/types/PHONE": { entity: "PHONE", decision: "redact" },
      "POST /v1/upload-scans/s1/start": { ...DRAFT, state: "queued" } });
    renderPage();
    const [start] = await screen.findAllByRole("button", { name: /Start Detection/ });
    await user.click(start);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const body = (path: string) => JSON.parse(
      fetchMock.mock.calls.find(([u]) => String(u).endsWith(path))![1]!.body as string);
    expect(body("/decisions/types/PHONE")).toEqual({ decision: "redact", style: "partial" });
    expect(body("/start")).toEqual({ pack: "GDPR", mode: "strict", style: "blackout", data_types: null });
    await waitFor(() => expect(window.sessionStorage.getItem("pii-setup:s1")).toBeNull());
  });

  it("refuses to restart a scan that already started", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": { ...DRAFT, state: "running" } });
    renderPage();
    expect((await screen.findByRole("alert")).textContent).toContain("already started");
  });
});
