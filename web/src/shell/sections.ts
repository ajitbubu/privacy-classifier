/**
 * The app's sections, in their default sidebar order (web W52). One list: the Sidebar draws it,
 * and the command palette (web W57) reads it, so a new section appears in both (redesign eng
 * review: no hand-synced lists). web W82: the Original Design canvas's names and order (Overview,
 * Sources, Scans, Findings, Policies, Redaction, Reports), then the sections it doesn't draw.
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

export const SECTIONS: Section[] = [
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/overview" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources" },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans" },
  { key: "findings", label: "Findings", icon: FileSearch, to: "/findings" },
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "redaction", label: "Redaction", icon: EyeOff, to: "/redaction" },  // web W66
  { key: "reports", label: "Reports", icon: FileChartColumn, to: "/reports" },
  { key: "detection", label: "Detection", icon: Radar, to: "/detection" },  // web W65
  { key: "inventory", label: "Data Ecosystem", icon: ClipboardList, to: "/inventory" },  // web W63; web W115: the design's name
  // web W56 (redesign E3): admins only, as the API (POST /v1/lookup)
  { key: "lookup", label: "Lookup", icon: UserSearch, to: "/lookup", admin: true },
];

export const sectionByKey = (key: SectionKey) => SECTIONS.find((s) => s.key === key)!;

/** The sections a person may open: Lookup only for admins (or a key with no role, as the API). */
export const sectionsFor = (isAdmin: boolean) => SECTIONS.filter((s) => !s.admin || isAdmin);

export const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

/** The section a path belongs to, for the top bar's wayfinding. */
export const sectionOf = (path: string) => SECTIONS.find((s) => isCurrent(s.to, path));
