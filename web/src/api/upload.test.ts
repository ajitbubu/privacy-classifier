/**
 * web W20 (PRD U6): a large file is sent in pieces, and after a dropped connection the upload
 * asks the server where it got to and carries on from there.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, PIECE_BYTES, type PieceUpload, RESUME_WAITS_MS, uploadFile } from "./client";

const BLOCK = 64 * 1024;

/** The server's side: how much of the one open upload it holds, and what it was sent. */
class FakeServer {
  offset = 0;
  size = 0;
  open = false;
  requests: string[] = [];
  bytesSent = 0;
  /** Pieces to cut off after this many bytes, as a dropped connection does. */
  drops: number[] = [];
  /** An answer to give a PATCH instead of taking it. */
  refuse: { status: number; detail: string } | null = null;

  fetch = vi.fn(async (url: string, init: RequestInit) => {
    const method = init.method ?? "GET";
    this.requests.push(`${method} ${url}`);
    if (method === "POST") {
      const body = JSON.parse(String(init.body));
      Object.assign(this, { open: true, offset: 0, size: body.size });
      return json(201, { id: "u1", offset: 0, size: body.size });
    }
    if (!this.open) return json(404, { detail: "upload_not_found" });
    if (method === "DELETE") {
      this.open = false;
      return json(200, null);
    }
    return json(200, { id: "u1", offset: this.offset, size: this.size });
  });

  patch(offset: number, size: number): { status: number; payload: unknown } | "dropped" {
    this.requests.push(`PATCH ${offset}`);
    if (this.refuse) return { status: this.refuse.status, payload: { detail: this.refuse.detail } };
    if (!this.open) return { status: 404, payload: { detail: "upload_not_found" } };
    if (offset !== this.offset) return { status: 409, payload: { detail: "upload_offset_mismatch" } };
    const cut = this.drops.shift();
    if (cut !== undefined) {
      this.bytesSent += cut;
      this.offset += Math.floor(cut / BLOCK) * BLOCK;  // whole blocks only
      return "dropped";
    }
    this.bytesSent += size;
    this.offset += size;
    if (this.offset < this.size) return { status: 200, payload: { id: "u1", offset: this.offset } };
    this.open = false;
    return { status: 201, payload: { id: "f1", name: "big.csv", size_bytes: this.size } };
  }
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

let server: FakeServer;

function fakeXhr(server: FakeServer) {
  return class {
    method = "";
    url = "";
    headers: Record<string, string> = {};
    status = 0;
    responseText = "";
    upload: { onprogress: ((e: { loaded: number }) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    open(method: string, url: string) { Object.assign(this, { method, url }); }
    setRequestHeader(name: string, value: string) { this.headers[name] = value; }
    abort() { this.onabort?.(); }
    send(body: Blob) {
      queueMicrotask(() => {
        if (this.method === "PUT") {
          server.requests.push(`PUT ${decodeURIComponent(this.headers["X-File-Name"])}`);
          Object.assign(this, { status: 201, responseText: JSON.stringify({ id: "f0" }) });
          this.onload?.();
          return;
        }
        const answer = server.patch(Number(this.headers["Upload-Offset"]), body.size);
        if (answer === "dropped") {
          this.onerror?.();
          return;
        }
        this.upload.onprogress?.({ loaded: body.size });
        Object.assign(this, { status: answer.status, responseText: JSON.stringify(answer.payload) });
        this.onload?.();
      });
    }
  };
}

const file = (size: number, name = "big.csv") => new File([new Uint8Array(size)], name);

beforeEach(() => {
  server = new FakeServer();
  vi.stubGlobal("fetch", server.fetch);
  vi.stubGlobal("XMLHttpRequest", fakeXhr(server));
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Let the upload run, including its waits between tries. */
async function settle<T>(work: Promise<T>): Promise<T> {
  let done = false;
  const result = work.finally(() => { done = true; });
  for (let i = 0; i < 100 && !done; i++) await vi.advanceTimersByTimeAsync(30_000);
  return result;
}

describe("uploadFile (web W20)", () => {
  it("sends a file up to one piece in one request, its name in a header", async () => {
    await expect(uploadFile("s1", file(PIECE_BYTES, "notes.txt"))).resolves.toEqual({ id: "f0" });
    expect(server.requests).toEqual(["PUT notes.txt"]);
  });

  it("sends a larger file in pieces, each from where the last ended", async () => {
    const size = 2 * PIECE_BYTES + 10;
    const progress: number[] = [];
    const stored = await settle(uploadFile("s1", file(size), (f) => progress.push(f)));
    expect(stored).toMatchObject({ id: "f1", size_bytes: size });
    expect(server.requests).toEqual(["POST /api/v1/upload-scans/s1/uploads", "PATCH 0",
                                     `PATCH ${PIECE_BYTES}`, `PATCH ${2 * PIECE_BYTES}`]);
    expect(progress.at(-1)).toBe(1);
    // The name goes in the body that opens the upload, never in a URL.
    expect(JSON.parse(String(server.fetch.mock.calls[0][1].body))).toEqual({ name: "big.csv", size });
  });

  it("resumes after a dropped connection from what the server kept", async () => {
    const size = 2 * PIECE_BYTES;
    server.drops = [BLOCK * 3 + 100];  // three blocks and a bit arrive, then the line drops
    await settle(uploadFile("s1", file(size)));
    expect(server.requests).toEqual(["POST /api/v1/upload-scans/s1/uploads", "PATCH 0",
                                     "GET /api/v1/upload-scans/s1/uploads/u1", `PATCH ${3 * BLOCK}`,
                                     `PATCH ${3 * BLOCK + PIECE_BYTES}`]);
    expect(server.bytesSent).toBeLessThan(size + BLOCK * 4);  // not sent again from the start
  });

  it("gives up after its waits, and the person's Retry resumes the same upload", async () => {
    const size = PIECE_BYTES + 1;
    server.drops = Array(RESUME_WAITS_MS.length + 1).fill(BLOCK);
    const place: PieceUpload = {};
    const failed = await settle(uploadFile("s1", file(size), undefined, undefined, place)
      .catch((e: ApiError) => e));
    expect(failed).toMatchObject({ status: 0, code: "upload_interrupted" });
    expect(place.id).toBe("u1");
    expect(server.offset).toBe((RESUME_WAITS_MS.length + 1) * BLOCK);
    server.requests = [];
    await settle(uploadFile("s1", file(size), undefined, undefined, place));
    expect(server.requests[0]).toBe("GET /api/v1/upload-scans/s1/uploads/u1");
    expect(server.requests[1]).toBe(`PATCH ${(RESUME_WAITS_MS.length + 1) * BLOCK}`);
    expect(place.id).toBeUndefined();
  });

  it("starts again when the server no longer has the upload", async () => {
    const place: PieceUpload = { id: "gone" };
    await settle(uploadFile("s1", file(PIECE_BYTES + 1), undefined, undefined, place));
    expect(server.requests.slice(0, 2)).toEqual(["GET /api/v1/upload-scans/s1/uploads/gone",
                                                 "POST /api/v1/upload-scans/s1/uploads"]);
  });

  it("stops at once on an answer a new try won't change", async () => {
    server.refuse = { status: 413, detail: "upload_size_limit" };
    const failed = await settle(uploadFile("s1", file(PIECE_BYTES + 1)).catch((e: ApiError) => e));
    expect(failed).toMatchObject({ status: 413, code: "upload_size_limit" });
    expect(server.requests.filter((r) => r.startsWith("PATCH"))).toHaveLength(1);
  });

  it("cancelling while it waits to resume ends the upload on the server too", async () => {
    server.drops = [BLOCK];
    const controller = new AbortController();
    const sending = uploadFile("s1", file(PIECE_BYTES + 1), undefined, controller.signal)
      .catch((e: ApiError) => e);
    await vi.advanceTimersByTimeAsync(10);  // dropped; now waiting
    controller.abort();
    expect(await sending).toMatchObject({ code: "upload_cancelled" });
    await vi.advanceTimersByTimeAsync(10);
    expect(server.requests.at(-1)).toBe("DELETE /api/v1/upload-scans/s1/uploads/u1");
    expect(server.open).toBe(false);
  });
});
