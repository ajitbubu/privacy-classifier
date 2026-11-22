import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { niceMax, WeeklyBarChart, WeeklyLegend } from "./WeeklyBarChart";

const WEEKS = [[142, 128], [168, 155], [151, 146], [190, 176], [205, 190], [176, 168], [214, 199],
               [174, 170]].map(([found, redacted], i) => ({ label: `W${i + 1}`, found, redacted }));

describe("WeeklyBarChart", () => {
  it("is one image whose label lists every week's values", () => {
    render(<WeeklyBarChart weeks={WEEKS} max={250} unit="thousands" />);
    const chart = screen.getByRole("img");
    const label = chart.getAttribute("aria-label")!;
    expect(label.startsWith("Weekly found and redacted, thousands: week 1 142 found, 128 redacted;")).toBe(true);
    expect(label.endsWith("week 8 174 found, 170 redacted")).toBe(true);
    expect(label.split(";")).toHaveLength(8);
  });

  it("draws a found and a redacted bar per week, as tall as their share of the axis", () => {
    const { container } = render(
      <WeeklyBarChart max={250} weeks={[{ label: "W1", found: 250, redacted: 125 },
                                        { label: "W2", found: 0, redacted: 0 }]} />);
    const found = container.querySelectorAll<HTMLElement>(".wchart-found");
    const redacted = container.querySelectorAll<HTMLElement>(".wchart-red");
    expect([found.length, redacted.length]).toEqual([2, 2]);
    expect(found[0].style.height).toBe("100%");     // the whole plot
    expect(redacted[0].style.height).toBe("50%");   // half of it
    expect(found[1].style.height).toBe("0%");
    expect([...container.querySelectorAll(".wchart-axis > span")].map((t) => t.textContent)).toEqual(["250", "125", "0"]);
    expect([...container.querySelectorAll(".wchart-label")].map((t) => t.textContent)).toEqual(["W1", "W2"]);
  });

  it("names the two series in words, not only by colour", () => {
    render(<WeeklyLegend />);
    expect(screen.getByText("Found")).toBeTruthy();
    expect(screen.getByText("Redacted")).toBeTruthy();
  });

  // web W26: the axis tops out at a round number, and an empty period has no axis to scale.
  it("picks a round axis top at or above the largest bar", () => {
    expect(niceMax(WEEKS)).toBe(250);  // a 214 peak fills most of the plot (canvas)
    expect(niceMax([{ label: "W1", found: 3, redacted: 3 }])).toBe(5);
    expect(niceMax([{ label: "W1", found: 1200, redacted: 0 }])).toBe(2000);
    expect(niceMax([{ label: "W1", found: 0, redacted: 0 }])).toBe(0);
  });

  it("draws an empty period as flat bars, not NaN", () => {
    const { container } = render(<WeeklyBarChart max={0} weeks={[{ label: "W1", found: 0, redacted: 0 }]} />);
    container.querySelectorAll<HTMLElement>(".wchart-found, .wchart-red")
      .forEach((bar) => expect(bar.style.height).toBe("0%"));
  });
});
