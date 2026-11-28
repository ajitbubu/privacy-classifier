import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import "../ds";
import type { CustomType, CustomTypeEdit, NewCustomType, PatternTry, Policy } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { defaultSetup, saveSetup, type Setup } from "../setup";
import { DEFAULT_STYLE_OPTIONS } from "../styleSamples";
import { CATALOG } from "../test/catalog";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { Configure, ConfigureForm, markedPieces } from "./Configure";

const POLICY: Policy = {
  id: "p1", name: "HR records", created_by: "asha", created_ms: 1, updated_by: null, updated_ms: null, pack: "GDPR",
  data_types: ["EMAIL", "BANK_ACCOUNT", "RETIRED_TYPE"], mode: "strict", style: "partial",
  style_options: { ...DEFAULT_STYLE_OPTIONS, partial_keep: 2 },
  overrides: { EMAIL: "label", PHONE: "blackout" },  // PHONE is not in the policy's types
};

const CUSTOM: CustomType = {
  id: "c1", entity: "CUSTOM_EMPLOYEE_CODE", name: "Employee code", description: "Staff numbers.",
  pattern: "EMP-\\d{6}", label_regex: "employee", validator: "luhn", window: 40,
  created_by: "asha", created_ms: 1, updated_by: null, updated_ms: null,
};
/** Pack behavior (choose, modify, reset, Undo) is tested from GDPR; the default is Everything (web W53). */
const GDPR_START: Setup = { ...defaultSetup(CATALOG), pack: "GDPR", selected: ["PERSON", "PHONE", "EMAIL"] };

const CATALOG_WITH_CUSTOM = {
  ...CATALOG, categories: [...CATALOG.categories, { id: "custom", name: "Custom" }],
  data_types: [...CATALOG.data_types, {
    id: "CUSTOM_EMPLOYEE_CODE", category: "custom", name: "Employee code", description: "Staff numbers.",
    masked_example: "********", label: "EMPLOYEE CODE", custom_type_id: "c1" }],
};

function CustomHarness({ onAdd = undefined as ((body: NewCustomType) => Promise<string | null>) | undefined,
                         onDelete = undefined as ((custom: CustomType) => Promise<string | null>) | undefined,
                         onUpdate = undefined as ((custom: CustomType, edit: CustomTypeEdit) => Promise<string | null>) | undefined,
                         onTry = undefined as ((body: Omit<CustomTypeEdit, "description"> & { text: string }) => Promise<PatternTry | string>) | undefined,
                         customTypes = [CUSTOM], onSetup = (_setup: Setup) => {} }) {
  const [setup, setSetup] = useState<Setup>({ ...defaultSetup(CATALOG_WITH_CUSTOM), pack: "GDPR",
                                             selected: ["PERSON", "PHONE", "EMAIL"] });
  onSetup(setup);
  return (
    <MemoryRouter>
      <AnnouncerProvider>
        <ConfigureForm catalog={CATALOG_WITH_CUSTOM} setup={setup} files={1} undo={null}
                       customTypes={customTypes} onAddCustomType={onAdd} onDeleteCustomType={onDelete}
                       onUpdateCustomType={onUpdate} onTryPattern={onTry}
                       onChange={setSetup} onBack={vi.fn()} onContinue={vi.fn()} />
      </AnnouncerProvider>
    </MemoryRouter>);
}

function Harness({ onContinue = vi.fn(), policies = [] as Policy[],
                   onSavePolicy = undefined as ((name: string) => Promise<string | null>) | undefined,
                   onDeletePolicy = undefined as ((policy: Policy) => Promise<string | null>) | undefined,
                   onUpdatePolicy = undefined as ((policy: Policy, name: string) => Promise<string | null>) | undefined,
                   onSetup = (_setup: Setup) => {}, uploading = 0, initial = GDPR_START }) {
  const [setup, setSetup] = useState<Setup>(initial);
  const [undo, setUndo] = useState<Setup | null>(null);
  onSetup(setup);
  return (
    <MemoryRouter>
      <AnnouncerProvider>
        <ConfigureForm catalog={CATALOG} setup={setup} files={3} undo={undo} policies={policies}
                       onSavePolicy={onSavePolicy} onDeletePolicy={onDeletePolicy} onUpdatePolicy={onUpdatePolicy}
                       onChange={(next, previous) => { setUndo(previous ?? null); setSetup(next); }}
                       onBack={vi.fn()} onContinue={onContinue} uploading={uploading} />
      </AnnouncerProvider>
    </MemoryRouter>);
}

/** web W8: the category groups start closed, as drawn; open them all. */
async function openGroups() {
  const user = userEvent.setup();
  for (const button of screen.queryAllByRole("button", { name: /^Show .* data types$/ })) await user.click(button);
}

// web W53 (redesign R3, R5): the main path is every built-in data type; what no regulation
// requires is under Advanced, open whenever the scan starts from something other than the default.
describe("Configure Detection main path (web W53)", () => {
  const advanced = () => screen.getByText("Advanced").closest("details") as HTMLDetailsElement;

  it("starts with every built-in data type, Balanced, with Advanced folded", () => {
    let latest: Setup | null = null;
    render(<Harness initial={defaultSetup(CATALOG)} onSetup={(setup) => { latest = setup; }} />);
    expect(latest!.pack).toBe("EVERYTHING");
    expect(latest!.selected).toHaveLength(4);
    const status = screen.getByRole("status");
    expect(status.textContent).toContain("Every built-in data type");
    expect(status.textContent).toContain("4 of 4 data types on · Balanced");
    expect(advanced().open).toBe(false);
    // The packs, switches and confidence are folded away, not removed; the honest notice stays
    // next to the packs it qualifies.
    expect(within(advanced()).getByRole("radiogroup", { name: "Regulation Packs" })).toBeTruthy();
    expect(within(advanced()).getByRole("radiogroup", { name: /How Sure Should We Be/ })).toBeTruthy();
    expect(within(advanced()).getByText(CATALOG.notice)).toBeTruthy();
  });

  it("opens Advanced when the scan starts from a pack, a changed selection or Strict", () => {
    const { unmount } = render(<Harness initial={GDPR_START} />);
    expect(advanced().open).toBe(true);
    unmount();
    const strict = render(<Harness initial={{ ...defaultSetup(CATALOG), mode: "strict" }} />);
    expect(advanced().open).toBe(true);
    strict.unmount();
    render(<Harness initial={{ ...defaultSetup(CATALOG), selected: ["EMAIL"] }} />);
    expect(advanced().open).toBe(true);
    expect(screen.getByRole("status").textContent).toContain("Everything · Modified");
  });

  it("keeps saved policies on the main path, outside Advanced", () => {
    render(<Harness initial={defaultSetup(CATALOG)} policies={[POLICY]} />);
    const button = screen.getByRole("button", { name: "Use policy HR records" });
    expect(button.closest("details")).toBeNull();
    expect(screen.getByRole("heading", { name: "Start From a Saved Policy", level: 2 })).toBeTruthy();
  });
});

describe("Configure Detection", () => {
  it("shows the pack, its types and the honest pack notice", async () => {
    render(<Harness />);
    await openGroups();
    expect(screen.getByText("Choose what sensitive data to look for in your 3 files.")).toBeTruthy();
    expect((screen.getByRole("radio", { name: /GDPR/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByRole("switch", { name: "Phone number" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("false");
    expect(screen.getAllByText("Example:", { exact: false })[0].textContent).toContain("XXXXX XXXXXX");  // web K1: a shape
    expect(screen.getByText(CATALOG.notice)).toBeTruthy();
  });

  // PRD C4
  it("marks a changed selection Modified and resets it to the pack", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await openGroups();
    await user.click(screen.getByRole("switch", { name: "Phone number" }));
    expect(screen.getByRole("status").textContent).toContain("GDPR · Modified");
    expect(screen.getByRole("status").textContent).toContain("2 of 4 data types on");
    await user.click(screen.getByRole("button", { name: "Reset to Pack" }));
    expect(screen.getByRole("status").textContent).not.toContain("Modified");
  });

  it("replaces the selection when a pack is chosen and offers Undo", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await openGroups();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    await user.click(screen.getByRole("switch", { name: "Turn on all Financial Information data types" }));
    await user.click(screen.getByRole("radio", { name: /GDPR/ }));  // throw the change away
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("false");
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("true");
  });

  // PRD C7
  it("offers Balanced and Strict with the approved wording", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByText("Flags everything the scanner finds. You'll review more.")).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "Strict" }));
    expect(screen.getByText(/Only flags findings confirmed by a checksum or a nearby label/)).toBeTruthy();
    expect(screen.queryByText(/Broad/)).toBeNull();
  });

  // web W7 (PRD U4): the person continued while files still upload; detection waits for them
  it("waits for files still uploading before Start Detection", () => {
    render(<Harness uploading={2} />);
    expect(screen.getAllByRole("status").map((node) => node.textContent))
      .toContain("2 files are still uploading. Detection can start once they have.");
    for (const button of screen.getAllByRole("button", { name: /Start Detection/ })) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
  });

  // web W8: groups start closed and open on request; each shows what is on; the pack says
  // what it switches on; Custom is always there
  it("shows each category as a group that opens, with its count, and the pack's description", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByText(/European Union and EEA\. The 3 data types policy maps to GDPR/)).toBeTruthy();
    const pi = screen.getByRole("heading", { name: /Personal Information/, level: 4 }).closest("section")!;
    expect(within(pi).getByText("3 of 3 on")).toBeTruthy();
    expect(within(pi).getByText("Details that identify a person.")).toBeTruthy();
    expect(screen.queryByRole("switch", { name: "Phone number" })).toBeNull();  // closed
    const show = within(pi).getByRole("button", { name: "Show Personal Information data types" });
    expect(show.getAttribute("aria-expanded")).toBe("false");
    await user.click(show);
    expect(within(pi).getByRole("button", { name: "Hide Personal Information data types" })
      .getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("switch", { name: "Phone number" })).toBeTruthy();
    const pfi = screen.getByRole("heading", { name: /Financial Information/, level: 4 }).closest("section")!;
    expect(within(pfi).getByText("0 of 1 on")).toBeTruthy();
    const custom = screen.getByRole("heading", { name: /Custom/, level: 4 }).closest("section")!;
    expect(within(custom).getByText("None yet")).toBeTruthy();
    expect(within(custom).getByText(/You haven't added any custom data types yet/)).toBeTruthy();
  });

  // PRD C5: search and filter the data type list; a search opens what it finds
  it("searches and filters the data types", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const search = screen.getByRole("searchbox", { name: "Search data types" });
    await user.type(search, "bank");
    expect(screen.getAllByRole("status").map((s) => s.textContent)).toContain("1 data type matches.");
    expect(screen.getByRole("switch", { name: "Bank account number" })).toBeTruthy();
    expect(screen.queryByRole("switch", { name: "Phone number" })).toBeNull();
    expect(screen.queryByRole("heading", { name: /Personal Information/, level: 4 })).toBeNull();
    await user.clear(search);
    await user.type(search, "phone NUMBER");  // the label matches too, in any case
    expect(screen.getByRole("switch", { name: "Phone number" })).toBeTruthy();
    await user.clear(search);
    await user.click(screen.getByRole("radio", { name: "Off" }));
    expect(screen.getByRole("switch", { name: "Bank account number" })).toBeTruthy();
    expect(screen.queryByRole("switch", { name: "Person" })).toBeNull();
    await user.click(screen.getByRole("radio", { name: "On" }));
    expect(screen.getByRole("switch", { name: "Person" })).toBeTruthy();
    expect(screen.queryByRole("switch", { name: "Bank account number" })).toBeNull();
    await user.type(search, "zzz");
    expect(screen.getAllByRole("status").map((s) => s.textContent))
      .toContain("No data types match. Clear the search or show All.");
    await user.clear(search);
    await user.click(screen.getByRole("radio", { name: "All" }));
    expect(screen.queryByRole("switch", { name: "Person" })).toBeNull();  // closed again
  });

  it("needs at least one data type to continue", async () => {
    const user = userEvent.setup();
    const onContinue = vi.fn();
    render(<Harness onContinue={onContinue} />);
    await user.click(screen.getByRole("switch", { name: "Turn on all Personal Information data types" }));
    expect(screen.getByRole("alert").textContent).toBe("Turn on at least one data type.");
    for (const button of screen.getAllByRole("button", { name: /Start Detection/ })) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("has no policy controls when policies aren't available", () => {
    render(<Harness />);
    expect(screen.queryByRole("heading", { name: "Saved Policies" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save as Policy" })).toBeNull();
  });

  it("starts from a saved policy, with Undo", async () => {
    const user = userEvent.setup();
    let latest: Setup | null = null;
    render(<Harness policies={[POLICY]} onSetup={(setup) => { latest = setup; }} />);
    await openGroups();
    await user.click(screen.getByRole("button", { name: "Use policy HR records" }));
    // Its types (those the catalog still has), confidence, style, options and per-type styles.
    expect(latest).toEqual({
      pack: "GDPR", selected: ["EMAIL", "BANK_ACCOUNT"], mode: "strict", style: "partial",
      overrides: { EMAIL: "label" }, options: { ...DEFAULT_STYLE_OPTIONS, partial_keep: 2 } });
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("switch", { name: "Person" }).getAttribute("aria-checked")).toBe("false");
    expect((screen.getByRole("radio", { name: /Strict/ }) as HTMLInputElement).checked).toBe(true);

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(latest).toEqual(GDPR_START);
  });

  it("saves the current choices as a named policy", async () => {
    const user = userEvent.setup();
    const onSavePolicy = vi.fn(async (name: string) => (name === "Taken" ? "A policy with that name already exists. Choose another name." : null));
    render(<Harness onSavePolicy={onSavePolicy} />);
    await user.click(screen.getByRole("button", { name: "Save as Policy" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Save Policy" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Give the policy a name.");
    expect(onSavePolicy).not.toHaveBeenCalled();

    await user.type(within(dialog).getByLabelText("Policy name"), "Taken");
    await user.click(within(dialog).getByRole("button", { name: "Save Policy" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("already exists");

    await user.clear(within(dialog).getByLabelText("Policy name"));
    await user.type(within(dialog).getByLabelText("Policy name"), "  HR records ");
    await user.click(within(dialog).getByRole("button", { name: "Save Policy" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onSavePolicy).toHaveBeenLastCalledWith("HR records");
  });

  it("deletes a policy only after confirming", async () => {
    const user = userEvent.setup();
    const onDeletePolicy = vi.fn(async () => null);
    render(<Harness policies={[POLICY]} onDeletePolicy={onDeletePolicy} />);
    await user.click(screen.getByRole("button", { name: "Delete policy HR records" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain('Delete the policy "HR records"?');
    await user.click(within(dialog).getByRole("button", { name: "Keep Policy" }));
    expect(onDeletePolicy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Delete policy HR records" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete Policy" }));
    await waitFor(() => expect(onDeletePolicy).toHaveBeenCalledWith(POLICY));
  });

  // web W50: a policy is updated in place with the current choices, and may be renamed
  it("updates a saved policy with the current choices", async () => {
    const user = userEvent.setup();
    const onUpdatePolicy = vi.fn(async (_policy: Policy, name: string) =>
      (name === "Taken" ? "A policy with that name already exists. Choose another name." : null));
    render(<Harness policies={[POLICY, { ...POLICY, id: "p2", name: "Support", updated_by: "ravi", updated_ms: 2 }]}
                    onUpdatePolicy={onUpdatePolicy} />);
    expect(screen.getByRole("button", { name: "Use policy Support" }).textContent).toContain("updated by ravi");
    expect(screen.getByRole("button", { name: "Use policy HR records" }).textContent).toContain("saved by asha");

    await user.click(screen.getByRole("button", { name: "Update policy HR records" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain('Replaces what "HR records" holds with the 3 data types that are on now');
    expect(dialog.textContent).toContain("Scans that started from it keep their own settings.");
    const name = within(dialog).getByLabelText("Policy name") as HTMLInputElement;
    expect(name.value).toBe("HR records");

    await user.clear(name);
    await user.type(name, "Taken");
    await user.click(within(dialog).getByRole("button", { name: "Update Policy" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("already exists");

    await user.clear(name);
    await user.type(name, " HR and payroll ");
    await user.click(within(dialog).getByRole("button", { name: "Update Policy" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onUpdatePolicy).toHaveBeenLastCalledWith(POLICY, "HR and payroll");
  });

  it("turns updating a policy off with nothing chosen or for a reviewer", async () => {
    const user = userEvent.setup();
    render(<AsRole role="reviewer"><Harness policies={[POLICY]} onUpdatePolicy={vi.fn()} /></AsRole>);
    expect(screen.getByRole("button", { name: "Update policy HR records" }).hasAttribute("disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Use policy HR records" }));  // still usable
  });

  // web W50: a custom type is edited in place; its name stays
  it("edits a custom data type's pattern, label, check and description", async () => {
    const user = userEvent.setup();
    const onUpdate = vi.fn(async () => null);
    render(<CustomHarness onAdd={vi.fn()} onUpdate={onUpdate}
                          customTypes={[{ ...CUSTOM, updated_by: "ravi", updated_ms: 2 }]} />);
    const custom = screen.getByRole("heading", { name: "Custom Data Types" }).closest("section")!;
    expect(custom.textContent).toContain("changed by ravi");
    await user.click(screen.getByRole("button", { name: "Edit custom data type Employee code" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Employee code" });
    expect(dialog.textContent).toContain("Scans that already started keep the pattern they started with");
    const name = within(dialog).getByLabelText(/^Name/) as HTMLInputElement;
    expect(name.readOnly).toBe(true);
    expect(name.value).toBe("Employee code");
    expect((within(dialog).getByLabelText(/^Pattern/) as HTMLInputElement).value).toBe("EMP-\\d{6}");
    expect((within(dialog).getByLabelText(/^Only after these words/) as HTMLInputElement).value).toBe("employee");

    await user.clear(within(dialog).getByLabelText(/^Pattern/));
    await user.type(within(dialog).getByLabelText(/^Pattern/), "(?:EMP|CON)-\\d{{6}");
    await user.clear(within(dialog).getByLabelText(/^Only after these words/));
    await user.click(within(dialog).getByRole("button", { name: "Save Changes" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onUpdate).toHaveBeenLastCalledWith({ ...CUSTOM, updated_by: "ravi", updated_ms: 2 }, {
      description: "Staff numbers.", pattern: "(?:EMP|CON)-\\d{6}", label_regex: null, validator: "luhn" });
  });

  // web W51: a pattern is tried on sample text before it is saved
  it("tries a pattern on sample text and marks what it finds", async () => {
    const user = userEvent.setup();
    const onTry = vi.fn(async (body: { pattern: string; text: string }): Promise<PatternTry | string> =>
      body.pattern === "(" ? "That pattern isn't a valid regular expression."
        : body.pattern === "none" ? { matches: [], more: false }
        : { matches: [{ start: 2, end: 12 }], more: false });
    render(<CustomHarness onAdd={vi.fn()} onTry={onTry} customTypes={[]} />);
    await user.click(screen.getByRole("button", { name: "Add Custom Data Type" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Try Pattern" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Give it a pattern and some sample text to try.");
    expect(onTry).not.toHaveBeenCalled();

    await user.type(within(dialog).getByLabelText(/^Pattern/), "EMP-\\d{{6}");
    await user.type(within(dialog).getByLabelText(/^Only after these words/), "staff");
    await user.type(within(dialog).getByLabelText(/^Try it/), "😀 EMP-123456 here");
    await user.click(within(dialog).getByRole("button", { name: "Try Pattern" }));
    const result = await within(dialog).findByText("1 match in the sample:");
    expect(onTry).toHaveBeenLastCalledWith({ pattern: "EMP-\\d{6}", label_regex: "staff", validator: "none",
                                             text: "😀 EMP-123456 here" });
    // Python offsets count the emoji as one character
    expect([...result.parentElement!.querySelectorAll("mark")].map((m) => m.textContent)).toEqual(["EMP-123456"]);

    await user.clear(within(dialog).getByLabelText(/^Pattern/));
    await user.type(within(dialog).getByLabelText(/^Pattern/), "none");
    await user.click(within(dialog).getByRole("button", { name: "Try Pattern" }));
    expect(await within(dialog).findByText("No match in the sample.")).toBeTruthy();

    await user.clear(within(dialog).getByLabelText(/^Pattern/));
    await user.type(within(dialog).getByLabelText(/^Pattern/), "(");
    await user.click(within(dialog).getByRole("button", { name: "Try Pattern" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("isn't a valid regular expression");
    expect(within(dialog).queryByText("No match in the sample.")).toBeNull();
  });

  it("splits sample text by code point to mark matches", () => {
    expect(markedPieces("😀 ab cd", [{ start: 2, end: 4 }, { start: 5, end: 7 }])).toEqual([
      { text: "😀 ", found: false }, { text: "ab", found: true }, { text: " ", found: false },
      { text: "cd", found: true }]);
    expect(markedPieces("abc", [])).toEqual([{ text: "abc", found: false }]);
  });

  it("lists a custom data type under Custom, off until switched on", async () => {
    const user = userEvent.setup();
    let latest: Setup | null = null;
    render(<CustomHarness onAdd={vi.fn()} onSetup={(setup) => { latest = setup; }} />);
    await openGroups();
    const toggle = screen.getByRole("switch", { name: "Employee code" });
    expect(toggle.getAttribute("aria-checked")).toBe("false");  // in no pack
    expect(screen.getByRole("heading", { name: /Custom/, level: 4 })).toBeTruthy();
    await user.click(toggle);
    expect(latest!.selected).toContain("CUSTOM_EMPLOYEE_CODE");
    expect(screen.getByRole("status").textContent).toContain("Custom 1");

    const custom = screen.getByRole("heading", { name: "Custom Data Types" }).closest("section")!;
    expect(custom.textContent).toContain("Pattern: EMP-\\d{6}");
    expect(custom.textContent).toContain("after: employee");
    expect(custom.textContent).toContain("Luhn check (payment cards)");
    expect(custom.textContent).toContain("added by asha");
  });

  it("has no custom data type controls when they aren't available", () => {
    render(<Harness />);
    expect(screen.queryByRole("heading", { name: "Custom Data Types" })).toBeNull();
  });

  it("adds a custom data type from its name and pattern", async () => {
    const user = userEvent.setup();
    const onAdd = vi.fn(async (body: NewCustomType) =>
      (body.pattern === "(" ? "That pattern isn't a valid regular expression." : null));
    render(<CustomHarness onAdd={onAdd} customTypes={[]} />);
    await user.click(screen.getByRole("button", { name: "Add Custom Data Type" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Add Data Type" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Give it a name and a pattern.");
    expect(onAdd).not.toHaveBeenCalled();

    await user.type(within(dialog).getByLabelText(/^Name/), " Badge number ");
    await user.type(within(dialog).getByLabelText(/^Pattern/), "(");
    await user.click(within(dialog).getByRole("button", { name: "Add Data Type" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("isn't a valid regular expression");

    await user.clear(within(dialog).getByLabelText(/^Pattern/));
    await user.type(within(dialog).getByLabelText(/^Pattern/), "B-[[0-9]{{4}");
    await user.type(within(dialog).getByLabelText(/^Only after these words/), "badge");
    await user.click(within(dialog).getByRole("button", { name: "Add Data Type" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onAdd).toHaveBeenLastCalledWith({
      name: "Badge number", description: "", pattern: "B-[0-9]{4}", label_regex: "badge",
      validator: "none" });
  });

  it("deletes a custom data type only after confirming", async () => {
    const user = userEvent.setup();
    const onDelete = vi.fn(async () => null);
    render(<CustomHarness onAdd={vi.fn()} onDelete={onDelete} />);
    await user.click(screen.getByRole("button", { name: "Delete custom data type Employee code" }));
    expect(screen.getByRole("dialog").textContent).toContain("Scans that already started keep looking for it.");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Keep It" }));
    expect(onDelete).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Delete custom data type Employee code" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete Data Type" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith(CUSTOM));
  });

  it("turns saving a policy off for a reviewer and says why; choosing data types stays on", async () => {
    const user = userEvent.setup();
    render(<AsRole role="reviewer"><Harness onSavePolicy={vi.fn(async () => null)} /></AsRole>);
    await openGroups();
    expect((screen.getByRole("button", { name: "Save as Policy" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("You are signed in as a reviewer. Saving, changing or deleting a policy or a custom data type "
      + "needs an administrator.")).toBeTruthy();
    await user.click(screen.getByRole("switch", { name: "Phone number" }));
    expect(screen.getByRole("switch", { name: "Phone number" }).getAttribute("aria-checked")).toBe("false");
  });

  it("leaves saving a policy on for an administrator", () => {
    render(<AsRole role="admin"><Harness onSavePolicy={vi.fn(async () => null)} /></AsRole>);
    expect((screen.getByRole("button", { name: "Save as Policy" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText(/You are signed in as/)).toBeNull();
  });
});

// web W32 (K19): detection and redaction are separate, so Configure starts detection itself.
describe("Configure Detection page", () => {
  it("starts detection with the setup, a policy's per-type styles, and no style step", async () => {
    const user = userEvent.setup();
    const draft = { id: "s1", name: "Q3", state: "draft", files_total: 2, files_state: "present", config: {} };
    saveSetup("s1", { ...defaultSetup(CATALOG), mode: "strict", style: "blackout", overrides: { PHONE: "partial" } });
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": draft,
      "PUT /v1/upload-scans/s1/decisions/types/PHONE": { entity: "PHONE", decision: "redact" },
      "POST /v1/upload-scans/s1/start": { ...draft, state: "queued" } });
    render(<MemoryRouter initialEntries={["/scans/s1/configure"]}><AnnouncerProvider><Routes>
      <Route path="/scans/:id/configure" element={<Configure />} />
      <Route path="/scans/:id" element={<h1>Progress page</h1>} />
    </Routes></AnnouncerProvider></MemoryRouter>);
    const steps = await screen.findByRole("navigation", { name: "New scan steps" });
    expect(within(steps).getAllByRole("listitem")).toHaveLength(3);
    await user.click((await screen.findAllByRole("button", { name: /Start Detection/ }))[0]);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const body = (path: string) => JSON.parse(
      fetchMock.mock.calls.find(([u]) => String(u).endsWith(path))![1]!.body as string);
    // Review of PR #9: a policy's per-type styles go with the configuration, never as decisions.
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/decisions/"))).toBe(false);
    expect(body("/start")).toMatchObject({ pack: "EVERYTHING", mode: "strict", style: "blackout", data_types: null,
                                           type_styles: { PHONE: "partial" } });
    await waitFor(() => expect(window.sessionStorage.getItem("pii-setup:s1")).toBeNull());
  });

  // web W30 (PRD C10): a finished scan scanned again with other settings, no upload; the style stays
  it("scans a finished scan again from its own settings", async () => {
    const user = userEvent.setup();
    const done = { id: "s1", name: "Q3 records", state: "completed", files_total: 2, files_state: "present",
                   created_by: "alex", config: { pack: "GDPR", data_types: ["EMAIL", "PHONE"], mode: "strict", style: "blackout" } };
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": done,
      "POST /v1/upload-scans/s1/rescan": { ...done, state: "queued" } });
    render(<MemoryRouter initialEntries={["/scans/s1/configure?again=1"]}><AnnouncerProvider><Routes>
      <Route path="/scans/:id/configure" element={<Configure />} />
      <Route path="/scans/:id" element={<h1>Progress page</h1>} />
    </Routes></AnnouncerProvider></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Scan Again" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "New scan steps" })).toBeNull();
    expect(screen.getByText(/nothing is\s+uploaded again/)).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("2 of 4 data types on");  // the scan's own types
    await user.click(screen.getAllByRole("button", { name: /Scan Again/ })[0]);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/rescan"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ config: expect.objectContaining({
      pack: "GDPR", mode: "strict", data_types: ["EMAIL", "PHONE"] }) });
    expect(window.sessionStorage.getItem("pii-setup:s1")).toBeNull();  // a draft's setup is not touched
  });

  it("does not scan again a running scan, one whose files are gone, or for someone else's reviewer", async () => {
    const base = { id: "s1", name: "Q3", files_total: 2, created_by: "sam", config: { pack: "GDPR" } };
    const page = (scan: object, role?: "reviewer") => {
      mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": scan });
      const tree = <MemoryRouter initialEntries={["/scans/s1/configure?again=1"]}><AnnouncerProvider><Routes>
        <Route path="/scans/:id/configure" element={<Configure />} /></Routes></AnnouncerProvider></MemoryRouter>;
      return render(role ? <AsRole role={role}>{tree}</AsRole> : tree);
    };
    const running = page({ ...base, state: "running", files_state: "present" });
    expect((await screen.findByRole("alert")).textContent).toContain("still running");
    running.unmount();
    const deleted = page({ ...base, state: "completed", files_state: "deleted" });
    expect((await screen.findByRole("alert")).textContent).toContain("files were deleted");
    deleted.unmount();
    page({ ...base, state: "completed", files_state: "present" }, "reviewer");
    expect(await screen.findByText("Only the person who started this scan, or an administrator, can scan it again.")).toBeTruthy();
    expect((screen.getAllByRole("button", { name: /Scan Again/ })[0] as HTMLButtonElement).disabled).toBe(true);
  });
});
