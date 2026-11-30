/** web W73: Next Best Action: on the persona's home only, from what is really waiting. */
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { AttentionItem } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { overviewData } from "../test/overview";
import { NextBestAction, pickAction } from "./NextBestAction";
import { setPersona } from "./persona";

function memoryStorage(): Storage {
  const items = new Map<string, string>();
  return { get length() { return items.size; }, clear: () => items.clear(), key: (i) => [...items.keys()][i] ?? null,
           getItem: (k) => items.get(k) ?? null, setItem: (k, v) => { items.set(k, String(v)); },
           removeItem: (k) => { items.delete(k); } };
}
beforeEach(() => vi.stubGlobal("localStorage", memoryStorage()));
afterEach(() => { act(() => setPersona(null)); vi.unstubAllGlobals(); });

const show = (path: string) => render(<MemoryRouter initialEntries={[path]}><NextBestAction /></MemoryRouter>);

describe("Next Best Action (web W73)", () => {
  it("picks each persona's own kind of waiting work, and nothing when none is waiting", () => {
    const items = overviewData().attention as AttentionItem[];
    const kinds = new Set(items.map((i) => i.kind));
    const failing = items.find((i) => i.kind === "source_failed");
    expect(pickAction("engineer", items)).toBe(failing ?? items.find((i) => i.kind === "scan_failed") ?? null);
    expect(pickAction("auditor", items)).toBeNull();  // nothing the app records is an auditor's task yet
    expect(pickAction("dpo", [])).toBeNull();
    expect(kinds.size).toBeGreaterThan(0);
  });

  it("shows on the persona's home with the action's own link, and not elsewhere", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    act(() => setPersona("engineer"));
    const { unmount } = show("/sources");
    const section = await screen.findByRole("region", { name: "Next best action" });
    expect(section.textContent).toContain("couldn't be scanned");
    expect(screen.getByRole("link", { name: /Fix/ }).getAttribute("href")).toBe("/sources");
    unmount();
    show("/findings");
    expect(screen.queryByRole("region", { name: "Next best action" })).toBeNull();
  });
});
