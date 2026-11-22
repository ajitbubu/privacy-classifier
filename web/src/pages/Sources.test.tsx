import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { SourceView } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { CONNECTORS, NOT_AVAILABLE, Sources } from "./Sources";

function source(id: string, extra: Partial<SourceView> = {}): SourceView {
  return { id, name: `src-${id}`, kind: "fs", created_ms: 1, status: "ok",
           latest_run: { status: "completed", error_code: null, started_ms: Date.now(), finished_ms: Date.now(), kind: null },
           schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7 },
           next_run_ms: null, assets_scanned: 12, values: 31, top_category: "pi", risk: "high", packs: ["GDPR", "HIPAA"], ...extra };
}

function renderPage() {
  return render(<MemoryRouter><AnnouncerProvider><Sources /></AnnouncerProvider></MemoryRouter>);
}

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
    expect(section.textContent).toContain(`Not available in this release: ${NOT_AVAILABLE.join(", ")}.`);
  });

  // web W24 waits for its security review: no credential is typed into the page.
  it("gives a job file to connect a source, with no field for a secret", async () => {
    mockFetch({ "GET /v1/sources": { sources: [] } });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add Source" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect a Source" });
    await user.click(within(dialog).getByRole("button", { name: /PostgreSQL/ }));
    const yaml = within(dialog).getByLabelText("Job file for PostgreSQL");
    expect(yaml.textContent).toContain("kind: sql");
    expect(yaml.textContent).toContain("url_secret: /run/secrets/");
    expect(within(dialog).queryAllByRole("textbox")).toHaveLength(0);
    expect(dialog.textContent).toContain("privacy-scan sources test --job job.yaml");
  });

  it("writes every template as a job the scanner accepts: version, name, source kind", () => {
    for (const c of CONNECTORS) {
      expect(c.template.startsWith("version: 1\nname: ")).toBe(true);
      expect(c.template).toContain(`  kind: ${c.kind}\n`);
      expect(c.template).not.toMatch(/password:|secret: [^/]/);  // secrets are file paths only
    }
  });
});
