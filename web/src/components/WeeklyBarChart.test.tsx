import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { niceMax, tick, WeeklyBarChart, WeeklyLegend, weekLabel } from "./WeeklyBarChart";

const WEEKS = [[142, 128], [168, 155], [151, 146], [190, 176], [205, 190], [176, 168], [214, 199],
               [174, 170]].map(([found, redacted], i) => ({ label: `W${i + 1}`, found, redacted }));

describe("WeeklyBarChart", () => {
  // web W118: each week its own image, reachable by Tab, its values in its label and tooltip
  it("makes each week a focusable image whose label and tooltip carry its values", () => {
    render(<WeeklyBarChart weeks={WEEKS} max={250} unit="thousands" />);
    expect(screen.getByRole("group", { name: "Found and redacted by week, thousands" })).toBeTruthy();
    const weeks = screen.getAllByRole("img");
    expect(weeks).toHaveLength(8);
    expect(weeks[0].getAttribute("aria-label")).toBe("Week of W1: 142 thousands found, 128 redacted");
    expect(weeks[0].getAttribute("data-tip")).toBe(weeks[0].getAttribute("aria-label"));
    expect(weeks.every((w) => w.tabIndex === 0)).toBe(true);
    expect(weeks.map((w) => w.classList.contains("tip-end"))).toEqual([false, false, false, false, true, true, true, true]);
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

  // web W116 (data display): weeks named by their first day; large ticks short and exact
  it("names a week by the day it starts and writes large ticks short, never rounded", () => {
    expect([weekLabel(new Date(2026, 9, 12, 9).getTime()), weekLabel(new Date(2026, 8, 4).getTime())]).toEqual(["12 Oct", "4 Sep"]);
    expect([999, 9_999, 12_500, 25_000, 1_250_000, 5_000_000].map(tick))
      .toEqual(["999", "9,999", "12.5k", "25k", "1.25M", "5M"]);
    const { container } = render(<WeeklyBarChart max={2_500_000} weeks={[{ label: "12 Oct", found: 2_100_000, redacted: 1_234_567 }]} />);
    expect([...container.querySelectorAll(".wchart-axis > span")].map((t) => t.textContent)).toEqual(["2.5M", "1.25M", "0"]);
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe("Week of 12 Oct: 2,100,000 items found, 1,234,567 redacted");
  });
});
