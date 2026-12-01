/**
 * web W93: when a saved source is scanned on its own. A start date and time (in the person's
 * time zone, as the browser names it), then once, or every N hours, days, weeks (on chosen days)
 * or months; the server reckons each scan from these (jobs/schedule.py). A source saved before
 * keeps its interval from the last scan until it is changed here.
 */
import { useEffect, useState } from "react";

import { Checkbox, Input, Select } from "../ds";
import type { ScanScheduleSpec } from "../api/types";

export type ScheduleValue =
  | { kind: "none" }
  | { kind: "interval"; minutes: number }  // the older schedule: from the last scan
  | { kind: "schedule"; schedule: ScanScheduleSpec };

type Repeat = ScanScheduleSpec["repeat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const UNIT: Record<Exclude<Repeat, "once">, [string, string]> = {
  hours: ["hour", "hours"], days: ["day", "days"], weeks: ["week", "weeks"], months: ["month", "months"],
};
const CHOICES: { value: string; label: string }[] = [
  { value: "none", label: "Only when asked" },
  { value: "once", label: "Once" },
  { value: "hours", label: "Every few hours" },
  { value: "days", label: "Daily, or every few days" },
  { value: "weeks", label: "Weekly, on chosen days" },
  { value: "months", label: "Monthly" },
];

const pad = (n: number) => String(n).padStart(2, "0");
const dateOf = (start: string) => start.slice(0, 10);
const timeOf = (start: string) => start.slice(11, 16);
/** The weekday of a YYYY-MM-DD date, 0 Monday ... 6 Sunday (no time zone involved). */
function weekdayOf(day: string): number {
  const [y, m, d] = day.split("-").map(Number);
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
}
function dayText(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]} ${y}`;
}
const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** A schedule in words: "Every 2 weeks on Mon and Thu at 08:00, from 2 Dec 2026". */
export function describeSchedule(s: ScanScheduleSpec): string {
  const day = dateOf(s.start), at = timeOf(s.start);
  if (s.repeat === "once") return `Once, on ${dayText(day)} at ${at}`;
  const [one, many] = UNIT[s.repeat];
  const every = s.every === 1 ? `Every ${one}` : `Every ${s.every} ${many}`;
  if (s.repeat === "hours") return `${every} from ${dayText(day)}, ${at}`;
  if (s.repeat === "weeks") {
    const names = (s.days ?? [weekdayOf(day)]).map((d) => DAYS[d].slice(0, 3));
    const list = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
    return `${every} on ${list} at ${at}, from ${dayText(day)}`;
  }
  if (s.repeat === "months") return `${every} on day ${Number(day.slice(8))} at ${at}, from ${dayText(day)}`;
  return `${every} at ${at}, from ${dayText(day)}`;
}

/** A new schedule: tomorrow at 02:00, every day. */
export function defaultSchedule(now: Date, tz: string): ScanScheduleSpec {
  const t = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return { start: `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}T02:00`, repeat: "days",
           every: 1, days: null, tz };
}

export function scheduleValueOf(source: { schedule?: ScanScheduleSpec | null; interval_minutes: number | null }): ScheduleValue {
  if (source.schedule) return { kind: "schedule", schedule: source.schedule };
  if (source.interval_minutes != null) return { kind: "interval", minutes: source.interval_minutes };
  return { kind: "none" };
}

/** What the API takes: a schedule or the older interval, never both; set_ms is the server's. */
export function scheduleBody(value: ScheduleValue): { schedule: ScanScheduleSpec | null; interval_minutes: number | null } {
  if (value.kind === "schedule") {
    const { set_ms: _stamped, ...schedule } = value.schedule;
    return { schedule, interval_minutes: null };
  }
  return { schedule: null, interval_minutes: value.kind === "interval" ? value.minutes : null };
}

function intervalText(minutes: number): string {
  const unit = minutes % 10080 === 0 ? ["week", minutes / 10080] : minutes % 1440 === 0 ? ["day", minutes / 1440]
    : minutes % 60 === 0 ? ["hour", minutes / 60] : ["minute", minutes];
  return `${unit[1] === 1 ? `Every ${unit[0]}` : `Every ${unit[1]} ${unit[0]}s`}, from the last scan`;
}

/** An input whose text may be unfinished ("", "1") while typed: it shows what is typed and
 *  passes on only a value `accept` takes; a change from outside replaces the draft. */
function useDraft(stored: string, accept: (text: string) => boolean, commit: (text: string) => void) {
  const [draft, setDraft] = useState(stored);
  useEffect(() => setDraft(stored), [stored]);
  return [draft, (text: string) => { setDraft(text); if (accept(text)) commit(text); }] as const;
}

export function ScheduleEditor({ value, onChange, tz, now, idPrefix = "sched" }: {
  value: ScheduleValue; onChange: (next: ScheduleValue) => void;
  /** The person's time zone; a stored schedule keeps its own. */
  tz?: string; now?: Date; idPrefix?: string;
}) {
  const zone = value.kind === "schedule" ? value.schedule.tz : tz ?? browserZone();
  const choices = value.kind === "interval"
    ? [...CHOICES.slice(0, 1), { value: "interval", label: intervalText(value.minutes) }, ...CHOICES.slice(1)]
    : CHOICES;
  const current = value.kind === "schedule" ? value.schedule.repeat : value.kind;

  function choose(next: string) {
    if (next === "none") return onChange({ kind: "none" });
    if (next === "interval" && value.kind === "interval") return onChange(value);
    const base = value.kind === "schedule" ? value.schedule : defaultSchedule(now ?? new Date(), zone);
    const repeat = next as Repeat;
    onChange({ kind: "schedule", schedule: { ...base, repeat, every: repeat === "once" ? 1 : base.every,
                                             days: repeat === "weeks" ? [weekdayOf(dateOf(base.start))] : null } });
  }
  if (value.kind !== "schedule") {
    return (
      <div className="field">
        <span id={`${idPrefix}-scan`} className="field-label">Scan</span>
        <Select size="lg" aria-labelledby={`${idPrefix}-scan`} value={current} onValueChange={choose} options={choices} />
      </div>
    );
  }
  return <DatedEditor schedule={value.schedule} choices={choices} current={current} choose={choose}
                      onChange={onChange} idPrefix={idPrefix} />;
}

function DatedEditor({ schedule: s, choices, current, choose, onChange, idPrefix }: {
  schedule: ScanScheduleSpec; choices: { value: string; label: string }[]; current: string;
  choose: (next: string) => void; onChange: (next: ScheduleValue) => void; idPrefix: string;
}) {
  const set = (patch: Partial<ScanScheduleSpec>) => onChange({ kind: "schedule", schedule: { ...s, ...patch } });
  const [time, setTime] = useDraft(timeOf(s.start), (t) => /^\d\d:\d\d$/.test(t),
                                   (t) => set({ start: `${dateOf(s.start)}T${t}` }));
  const [every, setEvery] = useDraft(String(s.every), (t) => /^\d{1,3}$/.test(t) && Number(t) >= 1,
                                     (t) => set({ every: Number(t) }));
  const toggleDay = (day: number, on: boolean) => {
    const days = new Set(s.days ?? [weekdayOf(dateOf(s.start))]);
    if (on) days.add(day); else if (days.size > 1) days.delete(day);  // at least one day
    set({ days: [...days].sort((a, b) => a - b) });
  };
  return (
    <div className="sched">
      <div className="field">
        <span id={`${idPrefix}-scan`} className="field-label">Scan</span>
        <Select size="lg" aria-labelledby={`${idPrefix}-scan`} value={current} onValueChange={choose} options={choices} />
      </div>
      <div className="sched-row">
        <div className="field">
          <label htmlFor={`${idPrefix}-date`} className="field-label">Start date</label>
          <Input id={`${idPrefix}-date`} type="date" value={dateOf(s.start)} required
                 onChange={(e: { target: { value: string } }) =>
                   e.target.value && set({ start: `${e.target.value}T${timeOf(s.start)}` })} />
        </div>
        <div className="field">
          <label htmlFor={`${idPrefix}-time`} className="field-label">Time</label>
          <Input id={`${idPrefix}-time`} type="time" value={time} required
                 onChange={(e: { target: { value: string } }) => setTime(e.target.value)} />
        </div>
        {s.repeat !== "once" && (
          <div className="field">
            <label htmlFor={`${idPrefix}-every`} className="field-label">Repeat every</label>
            <span className="sched-every">
              <Input id={`${idPrefix}-every`} type="number" min={1} max={999} value={every}
                     onChange={(e: { target: { value: string } }) => setEvery(e.target.value)} />
              <span className="cell-sub">{s.every === 1 ? UNIT[s.repeat][0] : UNIT[s.repeat][1]}</span>
            </span>
          </div>
        )}
      </div>
      {s.repeat === "weeks" && (
        <fieldset className="sched-days">
          <legend className="field-label">On</legend>
          {DAYS.map((name, day) => (
            <label key={name} className="approve-check sched-day">
              <Checkbox aria-label={name} checked={(s.days ?? [weekdayOf(dateOf(s.start))]).includes(day)}
                        onCheckedChange={(on: boolean) => toggleDay(day, on)} />
              <span>{name.slice(0, 3)}</span>
            </label>
          ))}
        </fieldset>
      )}
      <p className="cell-sub sched-summary" aria-live="polite">
        <span className="cell-strong">{describeSchedule(s)}</span>
        <span> · Times are in {s.tz}</span>
      </p>
    </div>
  );
}
