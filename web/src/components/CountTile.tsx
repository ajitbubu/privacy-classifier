/**
 * One category row (handoff spec, CountTile, row form): a chip naming the
 * category, a full-width track for everything found with a fill for what is
 * redacted, and the same two numbers as text. The chip carries the name, so
 * colour is never the only signal.
 */
import type { CSSProperties } from "react";

export type CountTileCategory = "pi" | "phi" | "pfi" | "sens" | "oid" | "cred" | "custom";

const format = (n: number) => n.toLocaleString("en-US");

/** Share redacted, to one decimal: "95.3%". Nothing found has no share: "—". */
export function redactedShare(found: number, redacted: number): string {
  return found > 0 ? `${Math.round((redacted / found) * 1000) / 10}%` : "—";
}

export function CountTile({ label, category, found, redacted }: {
  label: string; category: CountTileCategory; found: number; redacted: number;
}) {
  const colours = {
    "--ct": `var(--cat-${category})`, "--ct-tint": `var(--cat-${category}-tint)`,
    "--ct-ink": `var(--cat-${category}-ink)`,
  } as CSSProperties;
  const share = found > 0 ? Math.min(100, (redacted / found) * 100) : 0;
  return (
    <div className="ctile" style={colours}>
      <span className="ctile-chip"><span className="ctile-dot" aria-hidden="true" />{label}</span>
      <span className="ctile-track" role="img"
            aria-label={`${label}: ${format(redacted)} of ${format(found)} redacted`}>
        <span className="ctile-fill" style={{ width: `${share}%` }} />
      </span>
      <span className="ctile-text num">
        <strong>{format(redacted)}</strong> / {format(found)} · {redactedShare(found, redacted)}
      </span>
    </div>
  );
}
