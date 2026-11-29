/**
 * Found and redacted per week as grouped bars (Overview canvas, 01 Overview): an HTML grid,
 * as the canvas draws it, so its text stays readable at any width (an SVG scaled its labels
 * down to ~7px on a phone). The picture is one image for assistive technology: its label
 * lists every value, so nothing is only in the drawing.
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

export function weeklySummary(weeks: WeekBars[], unit: string): string {
  return `Weekly found and redacted, ${unit}: ` + weeks.map((w, i) =>
    `week ${i + 1} ${w.found} found, ${w.redacted} redacted`).join("; ");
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
    <div className="wchart" role="img" aria-label={weeklySummary(weeks, unit)}
         style={{ gridTemplateColumns: `40px repeat(${Math.max(1, weeks.length)}, minmax(0, 1fr))` }}>
      <span className="wchart-axis" aria-hidden="true">
        {/* web W72: with nothing found there is one tick, not three zeros */}
        {max > 0 && <><span>{format(max)}</span><span>{format(max / 2)}</span></>}<span>0</span>
      </span>
      {weeks.map((week) => (
        <span key={week.label} className="wchart-col" aria-hidden="true">
          <span className="wchart-bars">
            <span className="wchart-found" style={{ height: share(week.found) }} title={`Found ${format(week.found)}`} />
            <span className="wchart-red" style={{ height: share(week.redacted) }} title={`Redacted ${format(week.redacted)}`} />
          </span>
          <span className="wchart-label">{week.label}</span>
        </span>
      ))}
    </div>
  );
}
