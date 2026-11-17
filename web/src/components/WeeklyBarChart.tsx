/**
 * Found and redacted per week as grouped bars (Overview canvas). Plain SVG,
 * no chart library. The picture is one image for assistive technology: its
 * label lists every value, so nothing is only in the drawing.
 */
export interface WeekBars { label: string; found: number; redacted: number }

const W = 720, H = 240, LEFT = 40, TOP = 8, PLOT = 200;  // viewBox units
const BAR = 22, GAP = 4;

export function weeklySummary(weeks: WeekBars[], unit: string): string {
  return `Weekly found and redacted, ${unit}: ` + weeks.map((w, i) =>
    `week ${i + 1} ${w.found} found, ${w.redacted} redacted`).join("; ");
}

export function WeeklyBarChart({ weeks, max, unit = "thousands" }: {
  weeks: WeekBars[]; max: number; unit?: string;
}) {
  const slot = (W - LEFT) / Math.max(1, weeks.length);
  const bar = Math.min(BAR, (slot - GAP) * 0.4);
  const scale = max > 0 ? max : 1; // an empty period draws flat bars, not NaN
  const height = (value: number) => (Math.max(0, Math.min(value, scale)) / scale) * PLOT;
  const base = TOP + PLOT;
  return (
    <figure className="wchart">
      <figcaption className="wchart-legend">
        <span><span className="wchart-key wchart-key--found" aria-hidden="true" />Found</span>
        <span><span className="wchart-key wchart-key--red" aria-hidden="true" />Redacted</span>
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={weeklySummary(weeks, unit)}>
        {[max, max / 2, 0].map((tick, i) => (
          <text key={i} className="wchart-axis" x={LEFT - 8} y={base - height(tick) + 4}
                textAnchor="end">{tick}</text>
        ))}
        <line className="wchart-base" x1={LEFT} x2={W} y1={base} y2={base} />
        {weeks.map((week, i) => {
          const centre = LEFT + slot * i + slot / 2;
          return (
            <g key={week.label}>
              <rect className="wchart-found" x={centre - bar - GAP / 2} y={base - height(week.found)}
                    width={bar} height={height(week.found)} rx={4}>
                <title>{`Found ${week.found}k`}</title>
              </rect>
              <rect className="wchart-red" x={centre + GAP / 2} y={base - height(week.redacted)}
                    width={bar} height={height(week.redacted)} rx={4}>
                <title>{`Redacted ${week.redacted}k`}</title>
              </rect>
              <text className="wchart-label" x={centre} y={base + 22} textAnchor="middle">{week.label}</text>
            </g>
          );
        })}
      </svg>
    </figure>
  );
}
