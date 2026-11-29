/**
 * web W52 (UI redesign P1): the tokens keep their promises.
 * - every text pair passes WCAG AA (4.5:1) in both themes;
 * - every design-system variable the tokens set still exists in the vendored copy (redesign S1-A),
 *   so a design-system update that renames one fails here instead of quietly reverting colors;
 * - app.css holds no raw color (redesign E-O9): a color typed there would not follow the theme.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const TOKENS = read("./tokens.css");
const APP = read("./app.css");
const DS = read("../ds/tokens.css");

/** The declarations of the first block whose selector is exactly `selector`. */
function block(css: string, selector: string): string {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no ${selector} block`);
  return css.slice(start, css.indexOf("\n}", start));
}

function vars(body: string): Map<string, string> {
  const found = new Map<string, string>();
  for (const [, name, value] of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) found.set(name, value.trim());
  return found;
}

const light = vars(block(TOKENS, ":root"));
const dark = new Map([...light, ...vars(block(TOKENS, ':root[data-theme="dark"]'))]);

function luminance(hex: string): number {
  const rgb = hex.replace("#", "").match(/../g)!.map((h) => parseInt(h, 16) / 255);
  const [r, g, b] = rgb.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// Text (first) on the surface it sits on (second).
const PAIRS: [string, string][] = [
  ["--foreground", "--background"], ["--foreground", "--card"], ["--foreground", "--muted"],
  ["--muted-foreground", "--background"], ["--muted-foreground", "--card"],
  ["--text-faint", "--background"], ["--text-faint", "--card"],
  ["--link", "--background"], ["--link", "--card"],
  ["--primary-foreground", "--primary"], ["--on-accent", "--solid-neutral"],
  ["--sidebar-foreground", "--sidebar"], ["--accent-foreground", "--accent"],
  ["--success-ink", "--success-subtle"], ["--review-ink", "--review-bg"],
  ["--warning-ink", "--background"], ["--warning-ink", "--card"],
  ["--code-fg", "--code-bg"], ["--code-comment", "--code-bg"],
  ...["pi", "phi", "pfi", "sens", "oid", "cred", "custom"].map(
    (c): [string, string] => [`--cat-${c}-ink`, `--cat-${c}-tint`]),
  ["--cat-sens-ink", "--background"], ["--cat-pi-ink", "--card"],
  // web W64 (DESIGN.md): badge text on its tint; done-ink, never done, on done-tint
  ["--done-ink", "--done-tint"], ["--risk-high", "--risk-high-tint"],
  ["--risk-medium", "--risk-medium-tint"], ["--verified-ink", "--verified-tint"],
  ["--risk-high", "--card"], ["--risk-medium", "--card"],
];

describe("tokens (web W52)", () => {
  for (const [name, theme] of [["light", light], ["dark", dark]] as const) {
    it(`every text pair passes AA in the ${name} theme`, () => {
      const failing = PAIRS.map(([text, surface]) => {
        const [fg, bg] = [theme.get(text), theme.get(surface)];
        expect(fg, `${text} is a hex color`).toMatch(/^#[0-9a-f]{6}$/i);
        expect(bg, `${surface} is a hex color`).toMatch(/^#[0-9a-f]{6}$/i);
        return { pair: `${text} on ${surface}`, ratio: contrast(fg!, bg!) };
      }).filter(({ ratio }) => ratio < 4.5);
      expect(failing).toEqual([]);
    });
  }

  it("sets only design-system variables that still exist in the vendored copy (S1-A)", () => {
    const section = block(TOKENS, ":root");
    const mapped = vars(section.slice(section.indexOf("the design system's variables"),
                                      section.indexOf("the app's own")));
    expect(mapped.size).toBeGreaterThan(20);
    const missing = [...mapped.keys()].filter((name) => !new RegExp(`${name}:`).test(DS));
    expect(missing).toEqual([]);
  });

  it("leaves no raw color in app.css (E-O9)", () => {
    const code = APP.replace(/\/\*[\s\S]*?\*\//g, "");  // comments may name colors
    const raw = code.split("\n").filter((line) =>
      /#[0-9a-f]{3,8}\b|\b(rgba?|hsla?|oklch|oklab|lab|lch|hwb)\(|:\s*(white|black)\b|[\s,(](white|black)\s*[;,)]/i
        .test(line));
    expect(raw).toEqual([]);
  });

  it("the guard itself catches a raw color", () => {
    const bad = ".x { color: #0b1220; }\n.y { background: rgb(0 0 0); }\n.z { color: white; }";
    expect(bad.split("\n").filter((line) =>
      /#[0-9a-f]{3,8}\b|\b(rgba?|hsla?|oklch|oklab|lab|lch|hwb)\(|:\s*(white|black)\b/i.test(line)))
      .toHaveLength(3);
  });
});
