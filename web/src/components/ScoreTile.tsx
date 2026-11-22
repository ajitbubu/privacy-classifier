/**
 * A key number in the Scorecard layout (web W39): its label, the number, a note, and an 8-week
 * trend line only when there is a weekly series to draw. A tile never draws a trend it has no
 * data for. The line is decoration for sighted readers; its first and last values are given in
 * words for screen readers.
 */
import type { ReactNode } from "react";

export function Sparkline({ values, tone = "primary" }: { values: number[]; tone?: "primary" | "muted" }) {
  const width = 84;
  const height = 28;
  const max = Math.max(...values, 1);
  const step = values.length > 1 ? width / (values.length - 1) : 0;
  const points = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 3 - (v / max) * (height - 6)).toFixed(1)}`);
  return (
    <svg className={`sparkline sparkline--${tone}`} width={width} height={height} viewBox={`0 0 ${width} ${height}`}
         aria-hidden="true" focusable="false">
      <polyline fill="none" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" points={points.join(" ")} />
    </svg>
  );
}

export function ScoreTile({ label, value, hint, trend, trendLabel, tone }: {
  label: string; value: ReactNode; hint?: ReactNode;
  /** One value per week, oldest first; omitted when there is no weekly series. */
  trend?: number[]; trendLabel?: string; tone?: "primary" | "muted";
}) {
  const drawn = trend && trend.length > 1 ? trend : null;
  return (
    <div className="card score-tile">
      <span className="score-label">{label}</span>
      <span className="score-value num">{value}</span>
      {drawn && (
        <>
          <Sparkline values={drawn} tone={tone} />
          <span className="sr-only">
            {trendLabel ?? "By week"}: {drawn[0].toLocaleString("en-US")} at the start,{" "}
            {drawn[drawn.length - 1].toLocaleString("en-US")} in the latest week.
          </span>
        </>
      )}
      {hint && <span className="score-hint">{hint}</span>}
    </div>
  );
}
