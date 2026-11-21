// "New scan steps" stepper from the canvas (Main.dc.html; web W6): a card with
// "Step N of 4" over each step, and the finished steps as links back to their page.
import { Link } from "react-router-dom";

const STEPS = ["Upload", "Configure Detection", "Redaction Style", "Scan"];

/** Where a finished step goes back to; the scan's id is needed past Upload. */
function stepHref(index: number, scanId?: string): string | undefined {
  if (index === 0) return "/scans/new";
  if (scanId && index === 1) return `/scans/${scanId}/configure`;
  if (scanId && index === 2) return `/scans/${scanId}/style`;
  return undefined;
}

export function Steps({ current, scanId }: { current: 1 | 2 | 3 | 4; scanId?: string }) {
  return (
    <nav aria-label="New scan steps" className="steps-card">
      <ol className="steps">
        {STEPS.map((label, index) => {
          const number = index + 1;
          const state = number < current ? "done" : number === current ? "current" : "todo";
          const href = state === "done" ? stepHref(index, scanId) : undefined;
          return (
            <li key={label} className={`step step--${state}`}
                aria-current={state === "current" ? "step" : undefined}>
              <span className="step-dot" aria-hidden="true">{number}</span>
              <span className="step-text">
                <span className="step-of">Step {number} of {STEPS.length}</span>
                {href ? <Link className="step-label" to={href}>{label}</Link>
                      : <span className="step-label">{label}</span>}
                {state === "done" && <span className="sr-only"> (done)</span>}
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
