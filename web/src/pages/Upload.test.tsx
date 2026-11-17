import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { ApiError } from "../api/client";
import type { Limits } from "../api/types";
import { capabilityOf, Upload } from "./Upload";

const LIMITS: Limits = { max_file_bytes: 10 * 1024 * 1024, max_pdf_pages: 500,
  max_extracted_chars: 1, max_image_pixels: 1, accepted_extensions: [".csv", ".pdf", ".txt"],
  redactable_extensions: [".csv", ".txt"], large_file_extensions: [".csv", ".txt"],
  max_large_file_bytes: 2 * 1024 ** 3, max_upload_bytes: 20 * 1024 ** 3,
  max_redact_bytes: 10 * 1024 * 1024, large_redactable_extensions: [".txt"] };  // .csv left out: covers "scan only"

const uploadFile = vi.fn();
const createScan = vi.fn();
vi.mock("../api/client", async (original) => {
  const actual = await original<typeof import("../api/client")>();
  return { ...actual, uploadFile: (...args: unknown[]) => uploadFile(...args),
           api: { ...actual.api, limits: async () => LIMITS,
                  createScan: (...args: unknown[]) => createScan(...args),
                  removeDraftFile: vi.fn(async () => ({})) } };
});

beforeEach(() => {
  createScan.mockResolvedValue({ id: "s1" });
  uploadFile.mockImplementation(async (_id: string, file: File, progress: (f: number) => void) => {
    progress(1);
    return { id: `f-${file.name}`, name: file.name };
  });
});
afterEach(() => vi.clearAllMocks());

const file = (name: string, size = 10) => new File(["x".repeat(size)], name);

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/scans/new"]}>
      <Routes>
        <Route path="/scans/new" element={<Upload />} />
        <Route path="/scans/:id/configure" element={<h1>Configure page</h1>} />
      </Routes>
    </MemoryRouter>);
}

async function add(...files: File[]) {
  const input = (await screen.findByText("Browse Files")).closest("label")!.querySelector("input")!;
  await waitFor(() => expect(input.disabled).toBe(false));
  await userEvent.setup({ applyAccept: false }).upload(input, files);
}

describe("Upload", () => {
  it("decides capability from the server's limits", () => {
    expect(capabilityOf("a.txt", 1, LIMITS)).toBe("scan_and_redact");
    expect(capabilityOf("a.PDF", 1, LIMITS)).toBe("scan_only");
    // Batch-read types take up to 2 GB; past 10 MB only streamed writers redact.
    expect(capabilityOf("a.txt", LIMITS.max_large_file_bytes, LIMITS)).toBe("scan_and_redact");
    expect(capabilityOf("a.csv", LIMITS.max_file_bytes + 1, LIMITS)).toBe("scan_only");
    expect(capabilityOf("a.txt", LIMITS.max_large_file_bytes + 1, LIMITS)).toBe("too_large");
    expect(capabilityOf("a.pdf", LIMITS.max_file_bytes + 1, LIMITS)).toBe("too_large");
    expect(capabilityOf("tool.exe", 1, LIMITS)).toBe("not_accepted");
  });

  it("states limits from the server, never the old 2 GB copy", async () => {
    renderPage();
    expect(await screen.findByText(/10 MB per file/)).toBeTruthy();
    expect(screen.queryByText(/2 GB/)).toBeNull();
  });

  // PRD U1, U3
  it("badges each file and rejects before uploading", async () => {
    renderPage();
    await add(file("notes.txt"), file("report.pdf"), file("tool.exe"),
              file("huge.pdf", LIMITS.max_file_bytes + 1), file("big.csv", LIMITS.max_file_bytes + 1));
    const table = await screen.findByRole("table", { name: "Added files" });
    const row = (name: string) => within(table).getByText(name).closest("tr")!;
    await waitFor(() => expect(within(row("big.csv")).getByText("Uploaded")).toBeTruthy());
    expect(within(row("notes.txt")).getByText("Scan and redact")).toBeTruthy();
    expect(within(row("report.pdf")).getByText("Scan only")).toBeTruthy();
    expect(within(row("report.pdf")).getByText(/isn't available yet/)).toBeTruthy();
    expect(within(row("tool.exe")).getByText("Type not accepted")).toBeTruthy();
    expect(within(row("huge.pdf")).getByText("Too large")).toBeTruthy();
    expect(within(row("huge.pdf")).getByText("Max 10 MB per PDF file.")).toBeTruthy();
    // A large CSV is read in batches: accepted and scanned, but not redacted.
    expect(within(row("big.csv")).getByText("Scan only")).toBeTruthy();
    expect(within(row("big.csv")).getByText(/redacted copies are made of files up to 10 MB/))
      .toBeTruthy();
    expect(uploadFile.mock.calls.map(([, f]) => (f as File).name))
      .toEqual(["notes.txt", "report.pdf", "big.csv"]);
    expect(createScan).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/5 files · 2 rejected · 1 of 3 uploaded files can be redacted/)).toBeTruthy();
  });

  // PRD U5
  it("states the per-type and per-upload limits", async () => {
    renderPage();
    const line = (await screen.findByText("Limit:")).parentElement!;
    expect(line.textContent!.replace(/\s+/g, " "))
      .toBe("Limit: 10 MB per file, or 2.0 GB for CSV and TXT; 20 GB per upload.");
  });

  it("continues to Configure once uploads finish", async () => {
    renderPage();
    const [top] = await screen.findAllByRole("button", { name: /Continue to Configure/ });
    expect((top as HTMLButtonElement).disabled).toBe(true);
    await add(file("notes.txt"));
    await waitFor(() => expect((top as HTMLButtonElement).disabled).toBe(false));
    await userEvent.setup().click(top);
    expect(await screen.findByText("Configure page")).toBeTruthy();
  });

  // PRD U4
  it("offers Retry for interruptions and rejects files the server refuses", async () => {
    uploadFile.mockRejectedValueOnce(new ApiError(0, "upload_interrupted"))
              .mockRejectedValueOnce(new ApiError(422, "empty_file"));
    renderPage();
    await add(file("a.txt"), file("b.txt"));
    const table = await screen.findByRole("table", { name: "Added files" });
    expect(await within(table).findByRole("button", { name: "Retry upload of a.txt" })).toBeTruthy();
    expect(within(table).getByText("This file is empty.")).toBeTruthy();
    expect(within(table).queryByRole("button", { name: "Retry upload of b.txt" })).toBeNull();
    await userEvent.setup().click(within(table).getByRole("button", { name: "Retry upload of a.txt" }));
    await waitFor(() => expect(within(table).getByText("Uploaded")).toBeTruthy());
  });
});
