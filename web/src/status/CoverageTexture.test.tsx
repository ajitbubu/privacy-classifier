/** web W64: every coverage texture has its words, and none loads an image (CSP: self and blob). */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { COVERAGE_LABELS, CoverageTexture, type CoverageClass } from "./CoverageTexture";

const KINDS = Object.keys(COVERAGE_LABELS) as CoverageClass[];

describe("CoverageTexture (web W64)", () => {
  it.each(KINDS)("%s shows its label and hides the swatch from screen readers", (kind) => {
    const { container } = render(<CoverageTexture kind={kind} label />);
    expect(screen.getByText(COVERAGE_LABELS[kind])).toBeTruthy();
    const swatch = container.querySelector(`.cov--${kind}`);
    expect(swatch?.getAttribute("aria-hidden")).toBe("true");
  });

  it("the swatch alone carries no text", () => {
    const { container } = render(<CoverageTexture kind="sampled" />);
    expect(container.textContent).toBe("");
  });

  it("every texture is defined in app.css with gradients, never an image URL", () => {
    const css = readFileSync(join(process.cwd(), "src/styles/app.css"), "utf8");
    const rules = css.split("\n").filter((line) => /\.cov(--|\b)/.test(line));
    for (const kind of KINDS) expect(rules.some((r) => r.includes(`.cov--${kind}`))).toBe(true);
    expect(rules.filter((r) => r.includes("url("))).toEqual([]);
  });
});
