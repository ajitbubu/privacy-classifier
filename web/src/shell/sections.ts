/**
 * The app's sections, in sidebar order (web W52). One list: the Sidebar draws it, and the command
 * palette (web W57) reads it, so a new section appears in both (redesign eng review: no
 * hand-synced lists).
 */
import {
  ClipboardList, Database, EyeOff, FileChartColumn, FileSearch, LayoutDashboard, Radar, ScanSearch, ShieldCheck, UserSearch,
  type LucideIcon,
} from "lucide-react";

/** web W64 (DESIGN.md): detection and redaction are kept apart, each under its own heading.
 *  Every label stands on its own, as the palette and the top bar show it without the heading. */
export type SectionGroup = "detection" | "redaction";
export const GROUP_LABELS: Record<SectionGroup, string> = { detection: "Detection", redaction: "Redaction" };

export interface Section {
  key: string; label: string; icon: LucideIcon; to: string; admin?: true; group?: SectionGroup;
}

export const SECTIONS: Section[] = [
  // web W67: "/" opens the persona's home; the Overview has its own address
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/overview" },
  // web W65: the Detection page heads its group (the map); then the Data Inventory (web W63)
  { key: "detection", label: "Detection", icon: Radar, to: "/detection", group: "detection" },
  { key: "inventory", label: "Inventory", icon: ClipboardList, to: "/inventory", group: "detection" },
  { key: "findings", label: "Findings", icon: FileSearch, to: "/findings", group: "detection" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources", group: "detection" },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans", group: "detection" },
  { key: "redaction", label: "Redaction", icon: EyeOff, to: "/redaction", group: "redaction" },
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "reports", label: "Reports", icon: FileChartColumn, to: "/reports" },
  // web W56 (redesign E3): admins only, as the API (POST /v1/lookup)
  { key: "lookup", label: "Lookup", icon: UserSearch, to: "/lookup", admin: true },
];

/** The sections a person may open: Lookup only for admins (or a key with no role, as the API). */
export const sectionsFor = (isAdmin: boolean) => SECTIONS.filter((s) => !s.admin || isAdmin);

export const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

/** The section a path belongs to, for the top bar's wayfinding. */
export const sectionOf = (path: string) => SECTIONS.find((s) => isCurrent(s.to, path));

/** The sections in runs: each grouped run under its heading, ungrouped ones on their own. */
export function sectionRuns(sections: Section[]): { group?: SectionGroup; items: Section[] }[] {
  const runs: { group?: SectionGroup; items: Section[] }[] = [];
  for (const s of sections) {
    const last = runs[runs.length - 1];
    if (last && s.group && last.group === s.group) last.items.push(s);
    else runs.push({ group: s.group, items: [s] });
  }
  return runs;
}
