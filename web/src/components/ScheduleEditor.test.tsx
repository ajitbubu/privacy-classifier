import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import "../ds";
import type { ScanScheduleSpec } from "../api/types";
import { defaultSchedule, describeSchedule, ScheduleEditor, scheduleBody, type ScheduleValue,
         scheduleValueOf } from "./ScheduleEditor";

const NY = "America/New_York";
const spec = (extra: Partial<ScanScheduleSpec>): ScanScheduleSpec =>
  ({ start: "2026-12-02T02:00", repeat: "days", every: 1, days: null, tz: NY, ...extra });

// web W93: a schedule in words, as the Sources page and the editor say it
describe("describeSchedule", () => {
  it("words every repeat", () => {
    expect(describeSchedule(spec({ repeat: "once" }))).toBe("Once, on 2 Dec 2026 at 02:00");
    expect(describeSchedule(spec({ repeat: "hours", every: 6 }))).toBe("Every 6 hours from 2 Dec 2026, 02:00");
    expect(describeSchedule(spec({}))).toBe("Every day at 02:00, from 2 Dec 2026");
    expect(describeSchedule(spec({ every: 3 }))).toBe("Every 3 days at 02:00, from 2 Dec 2026");
    expect(describeSchedule(spec({ repeat: "weeks", every: 2, days: [0, 3], start: "2026-12-02T08:00" })))
      .toBe("Every 2 weeks on Mon and Thu at 08:00, from 2 Dec 2026");
    expect(describeSchedule(spec({ repeat: "weeks", start: "2026-12-02T08:00" })))
      .toBe("Every week on Wed at 08:00, from 2 Dec 2026");
    expect(describeSchedule(spec({ repeat: "months", start: "2027-01-31T06:00" })))
      .toBe("Every month on day 31 at 06:00, from 31 Jan 2027");
    expect(describeSchedule(spec({ repeat: "months", every: 3, start: "2026-12-15T06:00" })))
      .toBe("Every 3 months on day 15 at 06:00, from 15 Dec 2026");
  });

  it("starts a new schedule tomorrow at 02:00, every day, in the person's time zone", () => {
    expect(defaultSchedule(new Date(2026, 11, 1, 15, 30), NY))
      .toEqual(spec({ start: "2026-12-02T02:00" }));
  });

  it("reads a source's schedule, or its older interval, and gives it back for the API", () => {
    expect(scheduleValueOf({ schedule: spec({}), interval_minutes: null }))
      .toEqual({ kind: "schedule", schedule: spec({}) });
    expect(scheduleValueOf({ schedule: null, interval_minutes: 1440 })).toEqual({ kind: "interval", minutes: 1440 });
    expect(scheduleValueOf({ schedule: null, interval_minutes: null })).toEqual({ kind: "none" });
    expect(scheduleBody({ kind: "interval", minutes: 60 })).toEqual({ schedule: null, interval_minutes: 60 });
    const stamped = { ...spec({}), set_ms: 5 };  // when it was saved is the server's
    expect(scheduleBody({ kind: "schedule", schedule: stamped })).toEqual({ schedule: spec({}), interval_minutes: null });
  });
});

function Harness({ start }: { start: ScheduleValue }) {
  const [value, setValue] = useState<ScheduleValue>(start);
  return (
    <>
      <ScheduleEditor value={value} onChange={setValue} tz={NY} now={new Date(2026, 11, 1, 15, 30)} />
      <output data-testid="value">{JSON.stringify(value)}</output>
    </>
  );
}

// web W93: date, time, how often, and which days, chosen in the form
describe("ScheduleEditor", () => {
  it("sets a weekly schedule on chosen days at a chosen time", async () => {
    const user = userEvent.setup();
    render(<Harness start={{ kind: "none" }} />);
    const scan = screen.getByRole("group", { name: "Scan" });
    await user.click(within(scan).getByRole("button"));
    await user.click(within(scan).getByRole("option", { name: "Weekly, on chosen days" }));
    expect((screen.getByLabelText("Start date") as HTMLInputElement).value).toBe("2026-12-02");
    expect((screen.getByLabelText("Time") as HTMLInputElement).value).toBe("02:00");
    await user.clear(screen.getByLabelText("Time"));
    await user.type(screen.getByLabelText("Time"), "08:30");
    await user.click(screen.getByRole("checkbox", { name: "Monday" }));
    await user.clear(screen.getByLabelText("Repeat every"));
    await user.type(screen.getByLabelText("Repeat every"), "2");
    const value = JSON.parse(screen.getByTestId("value").textContent!);
    expect(value).toEqual({ kind: "schedule", schedule: spec({ repeat: "weeks", every: 2, days: [0, 2],
                                                               start: "2026-12-02T08:30" }) });
    expect(screen.getByText("Every 2 weeks on Mon and Wed at 08:30, from 2 Dec 2026")).toBeTruthy();
    expect(screen.getByText(/Times are in America\/New_York/)).toBeTruthy();
  });

  it("keeps at least one day on a weekly schedule", async () => {
    const user = userEvent.setup();
    render(<Harness start={{ kind: "schedule", schedule: spec({ repeat: "weeks", days: [2] }) }} />);
    await user.click(screen.getByRole("checkbox", { name: "Wednesday" }));
    expect(JSON.parse(screen.getByTestId("value").textContent!).schedule.days).toEqual([2]);
  });

  it("offers an older interval only for a source that has one", async () => {
    const user = userEvent.setup();
    render(<Harness start={{ kind: "interval", minutes: 1440 }} />);
    const scan = screen.getByRole("group", { name: "Scan" });
    await user.click(within(scan).getByRole("button"));
    expect(within(scan).getByRole("option", { name: "Every day, from the last scan" })).toBeTruthy();
    await user.click(within(scan).getByRole("option", { name: "Once" }));
    expect(JSON.parse(screen.getByTestId("value").textContent!).schedule.repeat).toBe("once");
    expect(screen.queryByLabelText("Repeat every")).toBeNull();  // once has no repeat
  });
});
