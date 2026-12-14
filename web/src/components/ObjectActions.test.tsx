/** web W134: a data object's row actions: View Report (Summary or Detailed, CSV), Rescan or Retry
 *  (the new scan with this object chosen; an administrator's), and its elements. Invented names. */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AnnouncerProvider } from "./Announcer";
import { mockFetch } from "../test/mockApi";
import { ObjectActions, ReportLinks } from "./ObjectActions";

afterEach(() => vi.unstubAllGlobals());

const OBJECT = { key: "asset-7", name: "public.c******s" };

function show(props: Partial<Parameters<typeof ObjectActions>[0]> = {}) {
  const onOpen = vi.fn();
  render(<MemoryRouter><AnnouncerProvider>
    <ObjectActions system="core db" object={OBJECT} failed={false} canRescan onOpen={onOpen}
                   openLabel={`Elements in ${OBJECT.name}`} {...props} />
  </AnnouncerProvider></MemoryRouter>);
  return onOpen;
}

function csvReply() {
  return () => new Response("source,object\n", { status: 200, headers: {
    "content-type": "text/csv", "content-disposition": "attachment; filename*=UTF-8''core-db-public.c-s-summary.csv" } });
}

describe("ObjectActions (web W134)", () => {
  it("links Rescan to the new scan with this object chosen, and opens the elements", async () => {
    const onOpen = show();
    expect(screen.getByRole("link", { name: "Rescan public.c******s" }).getAttribute("href"))
      .toBe("/scans/new?source=core+db&object=public.c******s");
    expect(screen.queryByRole("link", { name: /^Retry/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Elements in public.c******s" }));
    expect(onOpen).toHaveBeenCalled();
  });

  it("offers Retry for a failed read, and neither to someone who can't rescan", () => {
    show({ failed: true });
    expect(screen.getByRole("link", { name: "Retry public.c******s" }).textContent).toBe("Retry");
    expect(screen.queryByRole("link", { name: /^Rescan/ })).toBeNull();
  });

  it("leaves rescanning out for someone who can't", () => {
    show({ canRescan: false, failed: true });
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("View Report")).toBeTruthy();
  });

  it("downloads the Summary or Detailed Report of this object", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const saved = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const fetchMock = mockFetch({ "GET /v1/inventory/sources/core%20db/report": csvReply() });
    show();
    await userEvent.click(screen.getByText("View Report"));
    await userEvent.click(screen.getByRole("button", { name: "Detailed Report (CSV)" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.getByText("View Report").closest("details")!.open).toBe(false);  // the menu closes
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/inventory/sources/core%20db/report?object=asset-7&level=detailed");
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect((saved.mock.contexts[0] as HTMLAnchorElement).download).toBe("core-db-public.c-s-summary.csv");
    saved.mockRestore();
  });

  it("says when a report can't be made", async () => {
    mockFetch({ "GET /v1/inventory/sources/core%20db/report": () =>
      new Response(JSON.stringify({ detail: "object_not_found" }), { status: 404 }) });
    render(<MemoryRouter><AnnouncerProvider><ReportLinks system="core db" objectKey="asset-7" /></AnnouncerProvider></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "Summary Report" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This object isn't in the source's latest read.");
  });
});
