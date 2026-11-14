// "New scan steps" indicator from the canvas (Main.dc.html).
const STEPS = ["Upload", "Configure Detection", "Redaction Style", "Scan"];

export function Steps({ current }: { current: 1 | 2 | 3 | 4 }) {
  return (
    <nav aria-label="New scan steps">
      <ol className="steps">
        {STEPS.map((label, index) => {
          const number = index + 1;
          const state = number < current ? "done" : number === current ? "current" : "todo";
          return (
            <li key={label} className={`step step--${state}`}
                aria-current={state === "current" ? "step" : undefined}>
              {index > 0 && <span className="step-line" aria-hidden="true" />}
              <span className="step-dot">{number}</span>
              {label}
              {state === "done" && <span className="sr-only"> (done)</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
