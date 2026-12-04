import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { ApiError } from "../api/client";
import type { Limits } from "../api/types";
import { UploadsProvider, useUploads } from "../upload-queue/UploadQueue";
import { capabilityOf, Upload } from "./Upload";

const LIMITS: Limits = { max_file_bytes: 10 * 1024 * 1024, max_pdf_pages: 500,
  max_extracted_chars: 1, max_image_pixels: 1, accepted_extensions: [".csv", ".pdf", ".txt"],
  redactable_extensions: [".csv", ".txt"], large_file_extensions: [".csv", ".txt"],
  max_large_file_bytes: 2 * 1024 ** 3, max_upload_bytes: 20 * 1024 ** 3, max_upload_files: 5_000,
  max_redact_bytes: 10 * 1024 * 1024, large_redactable_extensions: [".txt"] };  // .csv left out: covers "scan only"

const uploadFile = vi.fn();
const createScan = vi.fn();
const renameScan = vi.fn();
const removeDraftFile = vi.fn();
vi.mock("../api/client", async (original) => {
  const actual = await original<typeof import("../api/client")>();
  return { ...actual, uploadFile: (...args: unknown[]) => uploadFile(...args),
           api: { ...actual.api, limits: async () => LIMITS,
                  createScan: (...args: unknown[]) => createScan(...args),
                  renameScan: (...args: unknown[]) => renameScan(...args),
                  removeDraftFile: (...args: unknown[]) => removeDraftFile(...args),
                  deleteFiles: vi.fn(async () => ({})),
                  sources: async () => ({ sources: [] }) } };
});

beforeEach(() => {
  createScan.mockResolvedValue({ id: "s1" });
  renameScan.mockResolvedValue({ id: "s1" });
  removeDraftFile.mockResolvedValue({});
  uploadFile.mockImplementation(async (_id: string, file: File, progress: (f: number) => void) => {
    progress(1);
    return { id: `f-${file.name}`, name: file.name };
  });
});
afterEach(() => vi.clearAllMocks());

const file = (name: string, size = 10, folder?: string) => {
  const made = new File(["x".repeat(size)], name);
  if (folder) Object.defineProperty(made, "webkitRelativePath", { value: `${folder}/${name}` });
  return made;
};

/** An upload that waits until told to finish, or until it is cancelled. */
function heldUpload() {
  let finish = () => {};
  uploadFile.mockImplementationOnce((_id: string, f: File, progress: (n: number) => void,
                                     signal?: AbortSignal) => new Promise((resolve, reject) => {
    progress(0.4);
    signal?.addEventListener("abort", () => reject(new ApiError(0, "upload_cancelled")));
    finish = () => resolve({ id: `f-${f.name}`, name: f.name });
  }));
  return () => finish();
}

function Configure() {
  const uploads = useUploads();
  return <h1>Configure page, {uploads.inFlight} still uploading</h1>;
}

function renderPage() {
  return render(
    <UploadsProvider>
      <MemoryRouter initialEntries={["/scans/new"]}>
        <Routes>
          <Route path="/scans/new" element={<Upload />} />
          <Route path="/scans/:id/configure" element={<Configure />} />
        </Routes>
      </MemoryRouter>
    </UploadsProvider>);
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

  // PRD U1, U3; web W7: files that can't be taken are not added, with the reason and the fix
  it("badges each file, and lists the ones not added instead of uploading them", async () => {
    renderPage();
    await add(file("notes.txt"), file("report.pdf"), file("tool.exe"),
              file("huge.pdf", LIMITS.max_file_bytes + 1), file("big.csv", LIMITS.max_file_bytes + 1));
    const table = await screen.findByRole("table", { name: "Added files" });
    const row = (name: string) => within(table).getByText(name).closest("tr")!;
    await waitFor(() => expect(within(row("big.csv")).getByText("Uploaded")).toBeTruthy());
    expect(within(row("notes.txt")).getByText("Scan and redact")).toBeTruthy();
    expect(within(row("report.pdf")).getByText("Scan only")).toBeTruthy();
    expect(within(row("report.pdf")).getByText(/isn't available yet/)).toBeTruthy();
    // A large CSV is read in batches: accepted and scanned, but not redacted.
    expect(within(row("big.csv")).getByText("Scan only")).toBeTruthy();
    expect(within(row("big.csv")).getByText(/redacted copies are made of files up to 10 MB/))
      .toBeTruthy();
    expect(within(table).queryByText("tool.exe")).toBeNull();
    const notAdded = screen.getByRole("group", { name: "2 files not added" });
    expect(within(notAdded).getByText("tool.exe").closest("li")!.textContent).toMatch(/type can't be scanned/);
    expect(within(notAdded).getByText("huge.pdf").closest("li")!.textContent)
      .toMatch(/over the 10 MB limit for PDF files/);
    expect(uploadFile.mock.calls.map(([, f]) => (f as File).name))
      .toEqual(["notes.txt", "report.pdf", "big.csv"]);
    expect(createScan).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/3 files · 1 of 3 uploaded files can be redacted/)).toBeTruthy();
    await userEvent.setup().click(within(notAdded).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("group", { name: /not added/ })).toBeNull();
  });

  // PRD U5
  it("states the per-type and per-upload limits", async () => {
    renderPage();
    const line = (await screen.findByText("Limit:")).parentElement!;
    expect(line.textContent!.replace(/\s+/g, " "))
      .toBe("Limit: 10 MB per file, or 2.0 GB for CSV and TXT; 20 GB and 5,000 files per upload.");
  });

  // web W7: the upload's size against its limit
  it("shows the upload's size against its limit", async () => {
    renderPage();
    await add(file("a.txt", 1536), file("b.txt", 512));
    const meter = await screen.findByRole("progressbar", { name: "Upload size used" });
    expect(meter.closest(".size-meter")!.textContent).toMatch(/Upload size\s*2\.0 KB of 20 GB/);
  });

  // web W87: the canvas's "Where is the data?": upload files, a connected source, or connect one
  it("chooses between uploading files and a connected source", async () => {
    const user = userEvent.setup();
    renderPage();
    const where = await screen.findByRole("group", { name: "Where is the data?" });
    expect(within(where).getByRole("button", { name: /^Upload Files/ }).getAttribute("aria-pressed")).toBe("true");
    expect(within(where).getByRole("link", { name: /^Connect a New Source/ }).getAttribute("href")).toBe("/sources");
    await user.click(within(where).getByRole("button", { name: /^A Connected Source/ }));
    expect(await screen.findByRole("heading", { name: "Pick a Connected Source" })).toBeTruthy();
    expect(screen.queryByText("Browse Files")).toBeNull();
    // web W113: in the header and the footer, off until a source is picked
    const continues = screen.getAllByRole("button", { name: /Continue to Configure/ }) as HTMLButtonElement[];
    expect(continues.map((b) => b.disabled)).toEqual([true, true]);
  });

  // web W80: the Sentinel F1's Summary, real rows only (no estimated time)
  it("sums up what will be scanned: the files, their scope and exact size", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { level: 1, name: "Choose What to Scan" })).toBeTruthy();
    await add(file("a.txt", 1536), file("b.txt", 512));
    const summary = screen.getByRole("region", { name: "Summary" });
    await waitFor(() => expect(summary.textContent).toContain("Upload · 2 files"));
    expect(summary.textContent).toContain("All uploaded files");
    expect(summary.textContent).toContain("2.0 KB");
    expect(summary.textContent).not.toMatch(/Estimated|minutes/);
  });

  // web W7 (PRD U4): continue while files finish; the next screen knows they are still going
  it("continues to Configure while files still upload", async () => {
    const finish = heldUpload();
    renderPage();
    await add(file("notes.txt"));
    const [top] = await screen.findAllByRole("button", { name: /Continue to Configure/ });
    await waitFor(() => expect((top as HTMLButtonElement).disabled).toBe(false));
    expect(screen.getByText(/You can continue while files finish uploading/)).toBeTruthy();
    await userEvent.setup().click(top);
    expect(await screen.findByText("Configure page, 1 still uploading")).toBeTruthy();
    finish();
    expect(await screen.findByText("Configure page, 0 still uploading")).toBeTruthy();
  });

  // PRD U4: cancel a file while it uploads
  it("cancels a file while it uploads", async () => {
    heldUpload();
    renderPage();
    await add(file("a.txt"), file("b.txt"));
    const table = await screen.findByRole("table", { name: "Added files" });
    await userEvent.setup().click(await within(table).findByRole("button", { name: "Cancel upload of a.txt" }));
    await waitFor(() => expect(within(table).queryByText("a.txt")).toBeNull());
    await waitFor(() => expect(within(table).getByText("Uploaded")).toBeTruthy());  // b.txt goes on
    expect(removeDraftFile).not.toHaveBeenCalled();  // nothing was stored to remove
    await userEvent.setup().click(within(table).getByRole("button", { name: "Remove b.txt" }));
    expect(removeDraftFile).toHaveBeenCalledWith("s1", "f-b.txt");
  });

  // web W7: a folder is one row, with its combined progress
  it("shows a folder as one row with its files' combined progress", async () => {
    const finish = heldUpload();
    renderPage();
    await add(file("a.txt", 100, "Branch_scans"), file("b.txt", 100, "Branch_scans"),
              file("c.pdf", 200, "Branch_scans"));
    const table = await screen.findByRole("table", { name: "Added files" });
    const row = within(table).getByText("Branch_scans/").closest("tr")!;
    expect(within(row).getByText("Folder · 3 files")).toBeTruthy();
    expect(within(row).getByText("2 of 3 files can be redacted")).toBeTruthy();
    expect(within(row).getByRole("progressbar", { name: "Upload progress for Branch_scans" })
      .getAttribute("aria-valuenow")).toBe("10");  // 40% of the first 100 of 400 bytes
    finish();
    await waitFor(() => expect(within(row).getByText("Uploaded")).toBeTruthy());
    expect(within(table).getAllByRole("row")).toHaveLength(2);  // the header and the folder
    await userEvent.setup().click(within(row).getByRole("button", { name: "Remove Branch_scans" }));
    expect(removeDraftFile).toHaveBeenCalledTimes(3);
  });

  // web W106 (canvas 01): a file says what it is under its name, and its own time left
  it("gives each file a second line and its own time left while it uploads", async () => {
    const finish = heldUpload();
    renderPage();
    await add(file("notes.txt", 100));
    const table = await screen.findByRole("table", { name: "Added files" });
    const row = within(table).getByText("notes.txt").closest("tr")!;
    expect(within(row).getByText("1 file")).toBeTruthy();
    const start = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(start + 6_000);  // 40% sent in 6 s: 9 s to go
    await waitFor(() => expect(within(row).getByText("40% · under a minute left")).toBeTruthy(), { timeout: 3000 });
    vi.restoreAllMocks();
    finish();
  });

  // PRD U9: the person names the upload
  it("names the upload, and renames it once it exists", async () => {
    renderPage();
    const name = await screen.findByLabelText("Upload name");
    const user = userEvent.setup();
    await user.clear(name);
    await user.type(name, "Branch KYC");
    await add(file("notes.txt"));
    await waitFor(() => expect(createScan).toHaveBeenCalledWith("Branch KYC"));
    await user.type(name, " files");
    await user.tab();
    await waitFor(() => expect(renameScan).toHaveBeenCalledWith("s1", "Branch KYC files"));
  });

  // PRD U4
  it("offers Retry for interruptions and lists files the server refuses as not added", async () => {
    uploadFile.mockRejectedValueOnce(new ApiError(0, "upload_interrupted"))
              .mockRejectedValueOnce(new ApiError(422, "empty_file"));
    renderPage();
    await add(file("a.txt"), file("b.txt"));
    const table = await screen.findByRole("table", { name: "Added files" });
    expect(await within(table).findByRole("button", { name: "Retry upload of a.txt" })).toBeTruthy();
    const notAdded = await screen.findByRole("group", { name: "1 file not added" });
    expect(within(notAdded).getByText("b.txt").closest("li")!.textContent).toMatch(/This file is empty/);
    await userEvent.setup().click(within(table).getByRole("button", { name: "Retry upload of a.txt" }));
    await waitFor(() => expect(within(table).getByText("Uploaded")).toBeTruthy());
  });

  // web W20 (PRD U6): Retry hands back where the file got to, so it resumes
  it("resumes a file sent in pieces where it stopped when Retry is selected", async () => {
    uploadFile.mockImplementationOnce(async (_id: string, _f: File, _p: unknown, _s: unknown,
                                             place: { id?: string }) => {
      place.id = "u1";  // the server holds part of it
      throw new ApiError(0, "upload_interrupted");
    });
    renderPage();
    await add(file("big.csv"));
    const table = await screen.findByRole("table", { name: "Added files" });
    await userEvent.setup().click(
      await within(table).findByRole("button", { name: "Retry upload of big.csv" }));
    await waitFor(() => expect(within(table).getByText("Uploaded")).toBeTruthy());
    expect(uploadFile.mock.calls[1][4]).toEqual({ id: "u1" });
  });

  // web W20 (PRD U5)
  it("does not add files past the upload's file limit", async () => {
    LIMITS.max_upload_files = 2;
    try {
      renderPage();
      await add(file("a.txt"), file("b.txt"), file("c.txt"));
      const table = await screen.findByRole("table", { name: "Added files" });
      await waitFor(() => expect(within(table).getAllByText("Uploaded")).toHaveLength(2));
      const notAdded = await screen.findByRole("group", { name: "1 file not added" });
      expect(within(notAdded).getByText("c.txt").closest("li")!.textContent)
        .toMatch(/This upload has 2 files, as many as it can take/);
    } finally {
      LIMITS.max_upload_files = 5_000;
    }
  });
});
