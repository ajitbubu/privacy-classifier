import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { Steps } from "./Steps";

const renderSteps = (current: 1 | 2 | 3 | 4, scanId?: string) =>
  render(<MemoryRouter><Steps current={current} scanId={scanId} /></MemoryRouter>);

// web W6: the stepper card from the canvas (Main.dc.html)
describe("Steps", () => {
  it("says which step of four each one is and marks the current one", () => {
    renderSteps(2, "s1");
    const nav = screen.getByRole("navigation", { name: "New scan steps" });
    const items = within(nav).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector(".step-of")?.textContent)).toEqual(
      ["Step 1 of 4", "Step 2 of 4", "Step 3 of 4", "Step 4 of 4"]);
    expect(items[1].getAttribute("aria-current")).toBe("step");
    expect(items.filter((li) => li.hasAttribute("aria-current"))).toHaveLength(1);
  });

  it("links each finished step back to its page, and nothing after", () => {
    renderSteps(3, "s1");
    expect(screen.getByRole("link", { name: "Upload" }).getAttribute("href")).toBe("/scans/new");
    expect(screen.getByRole("link", { name: "Configure Detection" }).getAttribute("href"))
      .toBe("/scans/s1/configure");
    expect(screen.queryByRole("link", { name: "Redaction Style" })).toBeNull();  // the current step
    expect(screen.queryByRole("link", { name: "Scan" })).toBeNull();
  });

  it("does not link Configure without a scan", () => {
    renderSteps(3);
    expect(screen.queryByRole("link", { name: "Configure Detection" })).toBeNull();
  });
});
