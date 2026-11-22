import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { Steps } from "./Steps";

const renderSteps = (current: 1 | 2 | 3, scanId?: string, flow?: "scan" | "redaction") =>
  render(<MemoryRouter><Steps current={current} scanId={scanId} flow={flow} /></MemoryRouter>);

// web W6: the stepper card from the canvas (Main.dc.html); web W32: three steps, detection only
describe("Steps", () => {
  it("says which step of three each one is and marks the current one", () => {
    renderSteps(2, "s1");
    const nav = screen.getByRole("navigation", { name: "New scan steps" });
    const items = within(nav).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector(".step-label")?.textContent)).toEqual(
      ["Upload", "Configure Detection", "Scan"]);
    expect(items.map((li) => li.querySelector(".step-of")?.textContent)).toEqual(
      ["Step 1 of 3", "Step 2 of 3", "Step 3 of 3"]);
    expect(items[1].getAttribute("aria-current")).toBe("step");
    expect(items.filter((li) => li.hasAttribute("aria-current"))).toHaveLength(1);
  });

  it("links each finished step back to its page, and nothing after", () => {
    renderSteps(3, "s1");
    expect(screen.getByRole("link", { name: "Upload" }).getAttribute("href")).toBe("/scans/new");
    expect(screen.getByRole("link", { name: "Configure Detection" }).getAttribute("href"))
      .toBe("/scans/s1/configure");
    expect(screen.queryByRole("link", { name: "Scan" })).toBeNull();  // the current step
  });

  it("does not link Configure without a scan", () => {
    renderSteps(3);
    expect(screen.queryByRole("link", { name: "Configure Detection" })).toBeNull();
  });

  // web W32 (K19): the redaction job is its own flow
  it("gives the redaction job its own steps", () => {
    renderSteps(2, "s1", "redaction");
    const nav = screen.getByRole("navigation", { name: "Redaction job steps" });
    expect(within(nav).getAllByRole("listitem").map((li) => li.querySelector(".step-label")?.textContent))
      .toEqual(["Redaction Style", "Review and Approve", "Redacted Files"]);
    expect(screen.getByRole("link", { name: "Redaction Style" }).getAttribute("href")).toBe("/scans/s1/redaction");
    expect(screen.queryByRole("link", { name: "Redacted Files" })).toBeNull();
  });
});
