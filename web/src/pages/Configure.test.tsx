import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import "../ds";
import { defaultSetup, type Setup } from "../setup";
import { CATALOG } from "../test/catalog";
import { ConfigureForm } from "./Configure";

function Harness({ onContinue = vi.fn() }) {
  const [setup, setSetup] = useState<Setup>(defaultSetup(CATALOG));
  const [undo, setUndo] = useState<Setup | null>(null);
  return (
    <MemoryRouter>
      <ConfigureForm catalog={CATALOG} setup={setup} files={3} undo={undo}
                     onChange={(next, previous) => { setUndo(previous ?? null); setSetup(next); }}
                     onBack={vi.fn()} onContinue={onContinue} />
    </MemoryRouter>);
}

describe("Configure Detection", () => {
  it("shows the pack, its types and the honest pack notice", () => {
    render(<Harness />);
    expect(screen.getByText("Choose what sensitive data to look for in your 3 files.")).toBeTruthy();
    expect((screen.getByRole("radio", { name: /GDPR/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByRole("switch", { name: "Phone number" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("false");
    expect(screen.getAllByText("Example:", { exact: false })[0].textContent).toContain("R**** S*****");
    expect(screen.getByText(CATALOG.notice)).toBeTruthy();
  });

  it("marks a changed selection Modified and resets it to the pack", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("switch", { name: "Phone number" }));
    expect(screen.getByRole("status").textContent).toContain("GDPR · Modified");
    expect(screen.getByRole("status").textContent).toContain("2 of 4 data types on");
    await user.click(screen.getByRole("button", { name: "Reset to Pack" }));
    expect(screen.getByRole("status").textContent).not.toContain("Modified");
  });

  it("replaces the selection when a pack is chosen and offers Undo", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    await user.click(screen.getByRole("switch", { name: "Turn on all Financial Information data types" }));
    await user.click(screen.getByRole("radio", { name: /GDPR/ }));  // throw the change away
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("false");
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByRole("switch", { name: "Bank account number" }).getAttribute("aria-checked")).toBe("true");
  });

  it("offers Balanced and Strict with the approved wording", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByText("Flags everything the scanner finds. You'll review more.")).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "Strict" }));
    expect(screen.getByText(/Only flags findings confirmed by a checksum or a nearby label/)).toBeTruthy();
    expect(screen.queryByText(/Broad/)).toBeNull();
  });

  it("needs at least one data type to continue", async () => {
    const user = userEvent.setup();
    const onContinue = vi.fn();
    render(<Harness onContinue={onContinue} />);
    await user.click(screen.getByRole("switch", { name: "Turn on all Personal Information data types" }));
    expect(screen.getByRole("alert").textContent).toBe("Turn on at least one data type.");
    for (const button of screen.getAllByRole("button", { name: /^Continue/ })) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
  });
});
