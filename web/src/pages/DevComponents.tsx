/**
 * /dev/components: every state of the pieces the Overview is built from, for
 * review. Development builds only (App.tsx); it is not in the production bundle.
 */
import { CountTile } from "../components/CountTile";
import { WeeklyBarChart } from "../components/WeeklyBarChart";
import { CATEGORY_LABELS } from "../categories";
import { SCAN_STATES, ScanStateBadge } from "../status/badges";

export default function DevComponents() {
  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Components</h1>
          <p className="page-lede">Every state of the Overview's building blocks. Sample data.</p>
        </div>
      </header>

      <section aria-labelledby="dev-badges" className="card section-pad">
        <h2 id="dev-badges" className="section-title">Scan State Badge</h2>
        <ul className="dev-row">
          {(Object.keys(SCAN_STATES) as (keyof typeof SCAN_STATES)[]).map((state) => (
            <li key={state}><ScanStateBadge state={state} /><code>{state}</code></li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="dev-tiles" className="card section-pad">
        <h2 id="dev-tiles" className="section-title">Count Tile</h2>
        {([["pi", 820_400, 781_600], ["phi", 214_300, 199_800], ["pfi", 228_960, 218_900],
           ["sens", 61_200, 55_100], ["oid", 78_500, 70_129], ["cred", 17_500, 11_500]] as const).map(
          ([id, found, redacted]) => (
            <CountTile key={id} label={CATEGORY_LABELS[id]} category={id} found={found} redacted={redacted} />
          ))}
        <CountTile label="Custom" category="custom" found={1200} redacted={300} />
        <CountTile label="All redacted" category="pi" found={500} redacted={500} />
        <CountTile label="None redacted" category="phi" found={500} redacted={0} />
        <CountTile label="Nothing found" category="oid" found={0} redacted={0} />
      </section>

      <section aria-labelledby="dev-chart" className="card section-pad">
        <h2 id="dev-chart" className="section-title">Weekly Bar Chart</h2>
        <WeeklyBarChart max={250} weeks={[[142, 128], [168, 155], [151, 146], [190, 176], [205, 190],
                                          [176, 168], [214, 199], [174, 170]].map(
          ([found, redacted], i) => ({ label: `W${i + 1}`, found, redacted }))} />
        <h3 className="field-label">One week, and a week with nothing</h3>
        <WeeklyBarChart max={250} weeks={[{ label: "W1", found: 250, redacted: 125 },
                                          { label: "W2", found: 0, redacted: 0 }]} />
      </section>
    </>
  );
}
