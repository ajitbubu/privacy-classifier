/**
 * "Your flow" (web W71, the canvas's Guided Flow Stepper): the chosen persona's steps, the one
 * you are on marked, those before it ticked, and the next one a click away. Off the flow, it
 * says so and offers its first step. Nothing shows with no persona.
 *
 * A step whose page needs a scan (`:id`) takes the scan in the current address; with none, it is
 * shown but is not a link, so no step leads to a page that cannot open.
 */
import { Check } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { Button } from "../ds";
import { type FlowStep, personaOf, usePersona } from "./persona";

const scanIn = (path: string) => {
  const id = /^\/scans\/([^/]+)/.exec(path)?.[1];
  return id && id !== "new" ? id : null;
};

const pattern = (to: string) => new RegExp(`^${to.replace(/:id/g, "[^/]+")}$`);

/** The step the path is on: an exact page first, then a section's own pages (never Scans, whose
 *  pages are each scan's). */
export function stepIndex(steps: FlowStep[], path: string): number {
  const exact = steps.findIndex((s) => !s.to.includes(":id") && s.to === path);
  if (exact >= 0) return exact;
  const scan = steps.findIndex((s) => s.to.includes(":id") && pattern(s.to).test(path));
  if (scan >= 0) return scan;
  return steps.findIndex((s) => !s.to.includes(":id") && s.to !== "/scans" && s.to !== "/scans/new"
                                && path.startsWith(`${s.to}/`));
}

export function FlowStepper() {
  const [persona] = usePersona();
  const { pathname } = useLocation();
  const flow = personaOf(persona)?.flow;
  if (!flow) return null;
  const scan = scanIn(pathname);
  const href = (step: FlowStep) => (step.to.includes(":id") ? (scan ? step.to.replace(":id", scan) : null) : step.to);
  const here = stepIndex(flow.steps, pathname);
  const next = here < 0 ? flow.steps[0] : flow.steps[here + 1];
  const nextHref = next ? href(next) : null;
  return (
    <nav className="flow" aria-labelledby="flow-title">
      <div className="flow-head">
        <h2 className="flow-title" id="flow-title">Your flow · {flow.goal}</h2>
        <span className="flow-where">
          {here < 0 ? "Not part of your flow" : `Step ${here + 1} of ${flow.steps.length}`}
          {nextHref && (
            <Button as={Link} variant="outline" to={nextHref}>
              {here < 0 ? "Start Your Flow" : `Next: ${next!.label}`}
            </Button>
          )}
        </span>
      </div>
      <ol className="flow-steps">
        {flow.steps.map((step, i) => {
          const state = here < 0 ? "" : i === here ? " flow-step--current" : i < here ? " flow-step--done" : "";
          const to = href(step);
          const body = (
            <>
              <span className="flow-dot" aria-hidden="true">{i < here ? <Check /> : i + 1}</span>
              <span>{step.label}{i < here && <span className="sr-only"> (done)</span>}</span>
            </>
          );
          return (
            <li key={step.label}>
              {to && i !== here
                ? <Link className={`flow-step${state}`} to={to}>{body}</Link>
                : <span className={`flow-step${state}`} aria-current={i === here ? "step" : undefined}>{body}</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
