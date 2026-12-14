// Steppers from the canvas (Main.dc.html; web W6): a card with "Step N of M" over each step,
// and the finished steps as links back to their page. web W32 (K19): detection and redaction
// are separate jobs. web W86 (the handoff): a new scan has the canvas's four steps, the style
// chosen before the scan as the redaction job's starting point; the job keeps its three.
import { Link } from "react-router-dom";

type Flow = "scan" | "redaction";

const FLOWS: Record<Flow, { label: string; steps: string[]; href: (index: number, id?: string) => string | undefined }> = {
  scan: {
    label: "New scan steps",
    steps: ["Choose Data", "Configure Detection", "Redaction Style", "Scan"],
    href: (index, id) => index === 0 ? "/scans/new"
      : id && index === 1 ? `/scans/${id}/configure` : id && index === 2 ? `/scans/${id}/style` : undefined,
  },
  redaction: {
    label: "Redaction job steps",
    steps: ["Redaction Style", "Review and Approve", "Redacted Files"],
    href: (index, id) => !id ? undefined
      : [`/scans/${id}/redaction`, `/scans/${id}/preview`, `/scans/${id}/results`][index],
  },
};

export function Steps({ current, scanId, flow = "scan", skipped, hrefs }: {
  current: 1 | 2 | 3 | 4; scanId?: string; flow?: Flow;
  /** web W113: a step this scan doesn't use (a source scan has no redaction style), and why */
  skipped?: { step: number; why: string };
  /** web W113: links (or, for a step on the same page, actions) for the finished steps */
  hrefs?: (string | (() => void) | undefined)[];
}) {
  const { label: navLabel, steps, href: stepHref } = FLOWS[flow];
  return (
    <nav aria-label={navLabel} className="steps-card">
      <ol className="steps">
        {steps.map((label, index) => {
          const number = index + 1;
          const skip = skipped?.step === number;
          const state = skip ? "skipped" : number < current ? "done" : number === current ? "current" : "todo";
          const href = state === "done" ? (hrefs ? hrefs[index] : stepHref(index, scanId)) : undefined;
          return (
            <li key={label} className={`step step--${state}`}
                aria-current={state === "current" ? "step" : undefined}>
              <span className="step-dot" aria-hidden="true">{number}</span>
              <span className="step-text">
                <span className="step-of">Step {number} of {steps.length}</span>
                {typeof href === "function"
                  ? <button type="button" className="step-label link-button" onClick={href}>{label}</button>
                  : href ? <Link className="step-label" to={href}>{label}</Link>
                  : <span className="step-label">{label}</span>}
                {state === "done" && <span className="sr-only"> (done)</span>}
                {skip && <span className="step-why">{skipped.why}</span>}
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
