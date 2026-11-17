import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OVERVIEW } from "../mocks/overview";
import { WeeklyBarChart } from "./WeeklyBarChart";

describe("WeeklyBarChart", () => {
  it("is one image whose label lists every week's values", () => {
    render(<WeeklyBarChart weeks={OVERVIEW.weeks} max={OVERVIEW.weeksMax} />);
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
    const found = container.querySelectorAll(".wchart-found");
    const redacted = container.querySelectorAll(".wchart-red");
    expect([found.length, redacted.length]).toEqual([2, 2]);
    expect(found[0].getAttribute("height")).toBe("200");     // the whole plot
    expect(redacted[0].getAttribute("height")).toBe("100");  // half of it
    expect(found[1].getAttribute("height")).toBe("0");
    expect([...container.querySelectorAll(".wchart-axis")].map((t) => t.textContent)).toEqual(["250", "125", "0"]);
    expect([...container.querySelectorAll(".wchart-label")].map((t) => t.textContent)).toEqual(["W1", "W2"]);
  });

  it("names the two series in words, not only by colour", () => {
    render(<WeeklyBarChart weeks={OVERVIEW.weeks} max={250} />);
    expect(screen.getByText("Found")).toBeTruthy();
    expect(screen.getByText("Redacted")).toBeTruthy();
  });

  it("draws an empty period as flat bars, not NaN", () => {
    const { container } = render(<WeeklyBarChart max={0} weeks={[{ label: "W1", found: 0, redacted: 0 }]} />);
    container.querySelectorAll("rect").forEach((r) => expect(r.getAttribute("height")).not.toBe("NaN"));
    container.querySelectorAll("text").forEach((t) => expect(t.getAttribute("y")).not.toBe("NaN"));
  });
});
