import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ScoreTile } from "./ScoreTile";

// web W39
describe("ScoreTile", () => {
  it("draws a trend only from a weekly series, and says it in words", () => {
    const { container } = render(<ScoreTile label="Redacted" value="2,118" hint="54% of items found"
                                            trend={[3, 9, 12]} trendLabel="Redacted by week" />);
    expect(screen.getByText("2,118")).toBeTruthy();
    expect(screen.getByText("54% of items found")).toBeTruthy();
    expect(container.querySelector("svg.sparkline")?.getAttribute("aria-hidden")).toBe("true");
    // The caption is visible (what the line plots can differ from the number); the values are for screen readers.
    const caption = container.querySelector(".score-trend")!;
    expect(caption.textContent).toBe("Redacted by week: 3 at the start, 12 in the latest week.");
    expect(caption.querySelector(".sr-only")?.textContent).toBe(": 3 at the start, 12 in the latest week.");
  });

  it("draws nothing without a series", () => {
    const { container } = render(<ScoreTile label="Sources" value="12" trend={[4]} />);
    expect(container.querySelector("svg")).toBeNull();
    render(<ScoreTile label="Files" value="8" />);
    expect(container.ownerDocument.querySelectorAll("svg.sparkline")).toHaveLength(0);
  });
});
