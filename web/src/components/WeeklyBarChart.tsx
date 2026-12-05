/**
 * Found and redacted per week as grouped bars (Overview canvas, 01 Overview): an HTML grid,
 * as the canvas draws it, so its text stays readable at any width (an SVG scaled its labels
 * down to ~7px on a phone). The picture is one image for assistive technology: its label
 * lists every value, so nothing is only in the drawing.
 *
 * web W116 (data display): each week is named by the day it starts ("12 Oct"), and the axis
 * writes a large tick short (12.5k, 1.25M): niceMax makes every tick exact at two decimals.
 *
 * web W118 (the user's "animated, the value on hover"): bars rise in and move when the period
 * changes (not with reduced motion); each week is its own image, reachable by Tab, its values in
 * its label and in a tooltip on hover or focus, since they are not written anywhere else.
 */
export interface WeekBars { label: string; found: number; redacted: number }

const format = (n: number) => n.toLocaleString("en-US");

/** web W26: the axis top, a round number at or above the largest bar (1, 2, 2.5 or 5 x 10^n),
 *  so the tallest bar fills most of the plot. */
export function niceMax(weeks: WeekBars[]): number {
  const top = Math.max(0, ...weeks.flatMap((w) => [w.found, w.redacted]));
  if (top <= 0) return 0;
  const power = 10 ** Math.floor(Math.log10(top));
  return [1, 2, 2.5, 5, 10].map((m) => m * power).find((m) => m >= top)!;
}

/** An axis tick, short from 10,000 up; exact, never rounded (ticks are niceMax and its half). */
export function tick(n: number): string {
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(2))}M`;
  if (n >= 10_000) return `${Number((n / 1_000).toFixed(2))}k`;
  return format(n);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** A week's name: the day it starts, as "12 Oct" (three letters every month, never "Sept"). */
export function weekLabel(startMs: number): string {
  const day = new Date(startMs);
  return `${day.getDate()} ${MONTHS[day.getMonth()]}`;
}

/** One week in words: its label and the tooltip's text. */
export function weekText(w: WeekBars, unit: string): string {
  return `Week of ${w.label}: ${format(w.found)} ${unit} found, ${format(w.redacted)} redacted`;
}

/** The key, for the chart card's header row (canvas). */
export function WeeklyLegend() {
  return (
    <span className="wchart-legend" aria-hidden="true">
      <span><span className="wchart-key wchart-key--found" />Found</span>
      <span><span className="wchart-key wchart-key--red" />Redacted</span>
    </span>
  );
}

export function WeeklyBarChart({ weeks, max, unit = "items" }: {
  weeks: WeekBars[]; max: number; unit?: string;
}) {
  const scale = max > 0 ? max : 1; // an empty period draws flat bars, not NaN
  const share = (value: number) => `${(Math.max(0, Math.min(value, scale)) / scale) * 100}%`;
  return (
    <div className="wchart-wrap"><div className="wchart" role="group" aria-label={`Found and redacted by week, ${unit}`}
         style={{ gridTemplateColumns: `40px repeat(${Math.max(1, weeks.length)}, minmax(0, 1fr))` }}>
      <span className="wchart-axis" aria-hidden="true">
        {/* web W72: with nothing found there is one tick, not three zeros */}
        {max > 0 && <><span>{tick(max)}</span><span>{tick(max / 2)}</span></>}<span>0</span>
      </span>
      {weeks.map((week, i) => (
        <span key={week.label} role="img" tabIndex={0} aria-label={weekText(week, unit)} data-tip={weekText(week, unit)}
              className={`wchart-col${i >= weeks.length / 2 ? " tip-end" : " tip-start"}`}>
          <span className="wchart-bars">
            <span className="wchart-found" style={{ height: share(week.found) }} />
            <span className="wchart-red" style={{ height: share(week.redacted) }} />
          </span>
          <span className="wchart-label">{week.label}</span>
        </span>
      ))}
    </div></div>
  );
}
