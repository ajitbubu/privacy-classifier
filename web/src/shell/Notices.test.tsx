import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { Notices, SEEN_KEY } from "./Notices";

const NOW = 1_800_000_000_000;
const notice = (action: string, at: number, id = "s1") => ({ scan_id: id, name: `Scan ${id}`, action, at_ms: at });

function show() {
  return render(<MemoryRouter><AnnouncerProvider><Notices /></AnnouncerProvider></MemoryRouter>);
}

// Node's own localStorage global (Node 22+) has no store without a flag: an in-memory one
function memoryStorage(): Storage {
  const items = new Map<string, string>();
  return { get length() { return items.size; }, clear: () => items.clear(), key: (i) => [...items.keys()][i] ?? null,
           getItem: (k) => items.get(k) ?? null, setItem: (k, v) => { items.set(k, String(v)); },
           removeItem: (k) => { items.delete(k); } };
}
beforeEach(() => vi.stubGlobal("localStorage", memoryStorage()));
afterEach(() => vi.unstubAllGlobals());

// web W17 (PRD P10, S6)
describe("Notices", () => {
  it("on a first visit only starts the clock, so old scans are not a flood", async () => {
    const fetchMock = mockFetch({ "GET /v1/notices": { notices: [notice("completed", NOW - 1000)], now_ms: NOW } });
    show();
    await vi.waitFor(() => expect(window.localStorage.getItem(SEEN_KEY)).toBe(String(NOW)));
    expect(screen.queryByRole("region", { name: "Notices" })).toBeNull();
    expect(String(fetchMock.mock.calls[0][0])).toContain("since_ms=0");
  });

  it("says which scans finished, failed or were stopped after the pause limit, and dismisses", async () => {
    window.localStorage.setItem(SEEN_KEY, String(NOW - 10_000));
    const fetchMock = mockFetch({ "GET /v1/notices": { notices: [
      notice("auto_stopped", NOW - 100, "c"), notice("failed", NOW - 200, "b"), notice("completed", NOW - 300, "a")],
      now_ms: NOW } });
    show();
    const region = await screen.findByRole("region", { name: "Notices" });
    expect(region.textContent).toContain("Scan a finished.");
    expect(region.textContent).toContain("Scan b couldn't finish.");
    expect(region.textContent).toContain("Scan c was stopped: it stayed paused longer than the limit.");
    expect(screen.getByRole("link", { name: "View Results" }).getAttribute("href")).toBe("/scans/a/results");
    expect(String(fetchMock.mock.calls[0][0])).toContain(`since_ms=${NOW - 10_000}`);
    await userEvent.setup().click(screen.getByRole("button", { name: "Dismiss notices" }));
    expect(window.localStorage.getItem(SEEN_KEY)).toBe(String(NOW - 100));
    await vi.waitFor(() => expect(screen.queryByRole("region", { name: "Notices" })).toBeNull());
  });
});
