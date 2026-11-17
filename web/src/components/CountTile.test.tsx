import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CountTile, redactedShare } from "./CountTile";

describe("CountTile", () => {
  it("names the category and gives both numbers as text and as the bar's label", () => {
    const { container } = render(<CountTile label="PI · Personal" category="pi" found={820400} redacted={781600} />);
    expect(screen.getByText("PI · Personal")).toBeTruthy();  // the chip: colour is not the only signal
    expect(screen.getByRole("img", { name: "PI · Personal: 781,600 of 820,400 redacted" })).toBeTruthy();
    expect(container.querySelector(".ctile-text")!.textContent).toBe("781,600 / 820,400 · 95.3%");
    const fill = container.querySelector<HTMLElement>(".ctile-fill")!;
    expect(parseFloat(fill.style.width)).toBeCloseTo(95.27, 1);
    expect(container.querySelector<HTMLElement>(".ctile")!.style.getPropertyValue("--ct")).toBe("var(--cat-pi)");
  });

  it.each([[500, 500, "100%", "100%"], [500, 0, "0%", "0%"], [0, 0, "0%", "—"]] as const)(
    "handles %i found, %i redacted", (found, redacted, width, share) => {
      const { container } = render(<CountTile label="Sensitive" category="sens" found={found} redacted={redacted} />);
      expect(container.querySelector<HTMLElement>(".ctile-fill")!.style.width).toBe(width);
      expect(container.querySelector(".ctile-text")!.textContent).toContain(`· ${share}`);
    });

  it("rounds the share to one decimal", () => {
    expect(redactedShare(17500, 11500)).toBe("65.7%");
    expect(redactedShare(1420860, 1337029)).toBe("94.1%");
  });
});
