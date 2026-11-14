import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import "../ds";
import { Rail } from "./Rail";

describe("Rail", () => {
  it("links Scans, marks it current, and announces the active count", () => {
    render(<MemoryRouter initialEntries={["/scans"]}><Rail activeCount={3} /></MemoryRouter>);
    const scans = screen.getByRole("link", { name: /^Scans\s*, 3 active$/ });
    expect(scans.getAttribute("aria-current")).toBe("page");
  });

  it("shows the other six items without pretending they are links", () => {
    render(<MemoryRouter><Rail activeCount={0} /></MemoryRouter>);
    expect(screen.getAllByRole("link")).toHaveLength(1);
    for (const label of ["Overview", "Sources", "Findings", "Policies", "Redaction", "Reports"]) {
      expect(screen.getByText(label).closest("[aria-disabled='true']")).not.toBeNull();
    }
  });
});
