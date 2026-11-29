/**
 * web W64 (DESIGN.md "coverage texture"): how much of an object was read, drawn as a texture in
 * ink so nothing unread passes for clean: solid = read in full, stipple = sampled, diagonal hatch
 * = partly read, cross-hatch = failed, outline = column names only. The texture is never the only
 * signal: it is decorative next to a label, or carries the label itself. CSS gradients only (the
 * CSP allows no data: or SVG image URLs).
 */
export type CoverageClass = "complete" | "sampled" | "partial" | "failed" | "metadata_only";

export const COVERAGE_LABELS: Record<CoverageClass, string> = {
  complete: "Read in full",
  sampled: "Sampled",
  partial: "Partly read",
  failed: "Failed",
  metadata_only: "Column names only",
};

/** The swatch alone (decorative, beside a badge that names it), or with its label. */
export function CoverageTexture({ kind, label = false }: { kind: CoverageClass; label?: boolean }) {
  const swatch = <span className={`cov cov--${kind}`} aria-hidden="true" />;
  if (!label) return swatch;
  return <span className="cov-label">{swatch}{COVERAGE_LABELS[kind]}</span>;
}
