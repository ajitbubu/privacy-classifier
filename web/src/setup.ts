/**
 * New-scan choices made on Configure Detection, where Start Detection sends them
 * (ui design 1A; web W32: the style comes from a saved policy, or the default, and
 * is the redaction job's starting point). Kept per browser tab in
 * sessionStorage: pack, type ids, mode, style and its options. Never a value or
 * a file name.
 */
import type { Catalog, Policy, ScanConfig, Style, StyleOptions } from "./api/types";
import { DEFAULT_STYLE_OPTIONS } from "./styleSamples";

/** How sure a match must be (gap T73: Broad offered). */
export type Mode = "strict" | "balanced" | "broad";
export const MODE_NAMES: Record<Mode, string> = { strict: "Strict", balanced: "Balanced", broad: "Broad" };

export interface Setup {
  pack: string;
  selected: string[];
  mode: Mode;
  style: Style;
  overrides: Record<string, Style>;
  options: StyleOptions;
}

const KEY = (scanId: string) => `pii-setup:${scanId}`;

export function packTypes(catalog: Catalog, pack: string): string[] {
  return catalog.packs.find((p) => p.id === pack)?.data_type_ids ?? [];
}

/** web W53 (redesign R5): a scan looks for every built-in data type unless told otherwise;
 *  detection needs no regulation, and a pack never establishes that one applies. */
export const EVERYTHING = "EVERYTHING";

export function defaultSetup(catalog: Catalog): Setup {
  const pack = catalog.packs.some((p) => p.id === EVERYTHING) ? EVERYTHING : catalog.packs[0].id;
  return { pack, selected: packTypes(catalog, pack), mode: "balanced", style: "label", overrides: {},
           options: DEFAULT_STYLE_OPTIONS };
}

/** web W30 (PRD C10): a scan's own configuration as a starting point to change. */
export function setupFromConfig(catalog: Catalog, config: ScanConfig): Setup {
  const base = defaultSetup(catalog);
  const pack = config.pack && catalog.packs.some((p) => p.id === config.pack) ? config.pack : base.pack;
  const wanted = new Set(config.data_types ?? packTypes(catalog, pack));
  return { ...base, pack, selected: catalog.data_types.map((t) => t.id).filter((t) => wanted.has(t)),
           mode: config.mode ?? "balanced", style: config.style ?? base.style, overrides: config.type_styles ?? {},
           options: { ...DEFAULT_STYLE_OPTIONS, ...config.style_options } };
}

export function loadSetup(scanId: string, catalog: Catalog): Setup {
  try {
    const raw = window.sessionStorage.getItem(KEY(scanId));
    if (raw) {
      const saved = JSON.parse(raw);
      // Options added since it was saved take their defaults.
      return { ...defaultSetup(catalog), ...saved,
               options: { ...DEFAULT_STYLE_OPTIONS, ...saved.options } };
    }
  } catch { /* storage unavailable: start fresh */ }
  return defaultSetup(catalog);
}

export function saveSetup(scanId: string, setup: Setup): void {
  try { window.sessionStorage.setItem(KEY(scanId), JSON.stringify(setup)); } catch { /* ignore */ }
}

export function clearSetup(scanId: string): void {
  try { window.sessionStorage.removeItem(KEY(scanId)); } catch { /* ignore */ }
}

/** How the selection differs from its pack (ui design 7C: "<Pack> (modified: N types off/on)"). */
export function modification(catalog: Catalog, setup: Setup): { off: number; on: number } {
  const pack = new Set(packTypes(catalog, setup.pack));
  const chosen = new Set(setup.selected);
  return { off: [...pack].filter((t) => !chosen.has(t)).length,
           on: [...chosen].filter((t) => !pack.has(t)).length };
}

/** A saved policy as the choices of a new scan. Data types the catalog no
 *  longer has are left out, and so are styles for types that are off. */
export function setupFromPolicy(catalog: Catalog, policy: Policy): Setup {
  const wanted = new Set(policy.data_types);
  const selected = catalog.data_types.map((t) => t.id).filter((t) => wanted.has(t));
  const overrides = Object.fromEntries(
    Object.entries(policy.overrides ?? {}).filter(([entity]) => selected.includes(entity)));
  return { pack: policy.pack, selected, mode: policy.mode, style: policy.style, overrides,
           options: { ...DEFAULT_STYLE_OPTIONS, ...policy.style_options } };
}

/** The options as sent: label text trimmed, and only for data types that are on. */
export function sentOptions(setup: Setup): StyleOptions {
  const label_text = Object.fromEntries(
    Object.entries(setup.options.label_text ?? {})
      .map(([entity, text]) => [entity, text.trim()] as const)
      .filter(([entity, text]) => text !== "" && setup.selected.includes(entity)));
  return { ...setup.options, label_text };
}

/** The current choices as a policy to save. */
export function policyFromSetup(name: string, setup: Setup) {
  const overrides = Object.fromEntries(
    Object.entries(setup.overrides).filter(([entity]) => setup.selected.includes(entity)));
  return { name, pack: setup.pack, data_types: [...setup.selected].sort(), mode: setup.mode,
           style: setup.style, style_options: sentOptions(setup), overrides };
}

/** Per-type styles for the data types that are on (review of PR #9: sent as type_styles, how
 *  a type is written when redacted, never a decision to redact it). */
export function typeStyles(setup: Setup): Record<string, Style> {
  return Object.fromEntries(Object.entries(setup.overrides).filter(([entity]) => setup.selected.includes(entity)));
}

/** The config Start Detection sends: data_types only when it differs from the pack. */
export function scanConfig(catalog: Catalog, setup: Setup) {
  const { off, on } = modification(catalog, setup);
  return { pack: setup.pack, mode: setup.mode, style: setup.style, style_options: sentOptions(setup),
           type_styles: typeStyles(setup), data_types: off || on ? [...setup.selected].sort() : null };
}

export const CATEGORY_SHORT: Record<string, string> = {
  pi: "PI", phi: "PHI", pfi: "PFI", sens: "Sensitive", oid: "Online IDs", cred: "Credentials",
  custom: "Custom",
};
