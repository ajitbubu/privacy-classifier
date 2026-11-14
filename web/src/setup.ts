/**
 * New-scan choices carried from Configure Detection to Redaction Style, where
 * Start Detection sends them (design 1A). Kept per browser tab in
 * sessionStorage: pack, type ids, mode, style. Never a value or a file name.
 */
import type { Catalog, Style } from "./api/types";

export interface Setup {
  pack: string;
  selected: string[];
  mode: "strict" | "balanced";
  style: Style;
  overrides: Record<string, Style>;
}

const KEY = (scanId: string) => `pii-setup:${scanId}`;

export function packTypes(catalog: Catalog, pack: string): string[] {
  return catalog.packs.find((p) => p.id === pack)?.data_type_ids ?? [];
}

export function defaultSetup(catalog: Catalog): Setup {
  const pack = catalog.packs.some((p) => p.id === "GDPR") ? "GDPR" : catalog.packs[0].id;
  return { pack, selected: packTypes(catalog, pack), mode: "balanced", style: "label", overrides: {} };
}

export function loadSetup(scanId: string, catalog: Catalog): Setup {
  try {
    const raw = window.sessionStorage.getItem(KEY(scanId));
    if (raw) return { ...defaultSetup(catalog), ...JSON.parse(raw) };
  } catch { /* storage unavailable: start fresh */ }
  return defaultSetup(catalog);
}

export function saveSetup(scanId: string, setup: Setup): void {
  try { window.sessionStorage.setItem(KEY(scanId), JSON.stringify(setup)); } catch { /* ignore */ }
}

export function clearSetup(scanId: string): void {
  try { window.sessionStorage.removeItem(KEY(scanId)); } catch { /* ignore */ }
}

/** How the selection differs from its pack (design 7C: "<Pack> (modified: N types off/on)"). */
export function modification(catalog: Catalog, setup: Setup): { off: number; on: number } {
  const pack = new Set(packTypes(catalog, setup.pack));
  const chosen = new Set(setup.selected);
  return { off: [...pack].filter((t) => !chosen.has(t)).length,
           on: [...chosen].filter((t) => !pack.has(t)).length };
}

/** The config Start Detection sends: data_types only when it differs from the pack. */
export function scanConfig(catalog: Catalog, setup: Setup) {
  const { off, on } = modification(catalog, setup);
  return { pack: setup.pack, mode: setup.mode, style: setup.style,
           data_types: off || on ? [...setup.selected].sort() : null };
}

export const CATEGORY_SHORT: Record<string, string> = {
  pi: "PI", phi: "PHI", pfi: "PFI", sens: "Sensitive", oid: "Online IDs", cred: "Credentials",
};
