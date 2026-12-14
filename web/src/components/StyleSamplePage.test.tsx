import { render, screen, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import "../ds";
import { defaultSetup } from "../setup";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { StyleSamplePage } from "./StyleSamplePage";

afterEach(() => { vi.unstubAllGlobals(); });

// web W102: the sample page asks for the preview once. The server runs one at a time (a second
// is refused as scanner_busy), and in development StrictMode runs the page's effect twice: the
// second request was refused and its error shown, while the first answer was dropped.
it("asks once and shows the answer when React runs the effect twice", async () => {
  const shapes = "Write to XXXX@XXXXXXX.XXX";
  const preview = { file_id: "f1", name: "notes.txt", place: null, more_places: false, read_from_image: false,
    sections: [{ segment_id: "text", where: "Text", text: shapes }], page: null, unavailable_reason: null,
    candidates: [] };
  let asked = 0;
  const fetchMock = mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview": () => (asked++ === 0 ? preview
    : new Response(JSON.stringify({ detail: "scanner_busy" }), { status: 429 })) });
  render(<StrictMode><StyleSamplePage scanId="s1" fileId="f1" setup={defaultSetup(CATALOG)} catalog={CATALOG}
                                      onClose={() => {}} /></StrictMode>);
  const dialog = await screen.findByRole("dialog", { name: "Preview on a Sample Page" });
  expect(await within(dialog).findAllByText(shapes)).toHaveLength(2);  // before, and after (nothing kept)
  expect(within(dialog).queryByRole("alert")).toBeNull();
  expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("detection-preview"))).toHaveLength(1);
});
