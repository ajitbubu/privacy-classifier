/**
 * The app's sections, in their default sidebar order (web W52). One list: the Sidebar draws it,
 * and the command palette (web W57) reads it, so a new section appears in both (redesign eng
 * review: no hand-synced lists). A persona (web W69) reorders it; it never adds or hides one.
 */
import {
  ClipboardList, Database, EyeOff, FileChartColumn, FileSearch, LayoutDashboard, Radar, ScanSearch, ShieldCheck, UserSearch,
  type LucideIcon,
} from "lucide-react";

export type SectionKey =
  | "overview" | "detection" | "inventory" | "findings" | "sources" | "scans" | "redaction" | "policies"
  | "reports" | "lookup";

export interface Section {
  key: SectionKey; label: string; icon: LucideIcon; to: string; admin?: true;
}

// web W70: the canvas's section names (Data Catalog, Findings & Review, Protection Studio, Audit &
// Compliance, Discovery Scans); Sources keeps its name and page.
export const SECTIONS: Section[] = [
  // web W67: "/" opens the persona's home; the Overview has its own address
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/overview" },
  { key: "detection", label: "Detection", icon: Radar, to: "/detection" },  // web W65
  { key: "inventory", label: "Data Catalog", icon: ClipboardList, to: "/inventory" },  // web W63
  { key: "findings", label: "Findings & Review", icon: FileSearch, to: "/findings" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources" },
  { key: "scans", label: "Discovery Scans", icon: ScanSearch, to: "/scans" },
  { key: "redaction", label: "Protection Studio", icon: EyeOff, to: "/redaction" },  // web W66
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "reports", label: "Audit & Compliance", icon: FileChartColumn, to: "/reports" },
  // web W56 (redesign E3): admins only, as the API (POST /v1/lookup)
  { key: "lookup", label: "Lookup", icon: UserSearch, to: "/lookup", admin: true },
];

export const sectionByKey = (key: SectionKey) => SECTIONS.find((s) => s.key === key)!;

/** The sections a person may open: Lookup only for admins (or a key with no role, as the API). */
export const sectionsFor = (isAdmin: boolean, order: SectionKey[] = SECTIONS.map((s) => s.key)) =>
  order.map(sectionByKey).filter((s) => !s.admin || isAdmin);

export const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

/** The section a path belongs to, for the top bar's wayfinding. */
export const sectionOf = (path: string) => SECTIONS.find((s) => isCurrent(s.to, path));
