/**
 * The app's sections, in sidebar order (web W52). One list: the Sidebar draws it, and the command
 * palette (web W57) reads it, so a new section appears in both (redesign eng review: no
 * hand-synced lists).
 */
import {
  ClipboardList, Database, EyeOff, FileChartColumn, FileSearch, LayoutDashboard, ScanSearch, ShieldCheck, UserSearch,
  type LucideIcon,
} from "lucide-react";

export interface Section { key: string; label: string; icon: LucideIcon; to: string; admin?: true }

export const SECTIONS: Section[] = [
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/" },
  // web W63: the Data Inventory, second so a privacy officer finds it first
  { key: "inventory", label: "Inventory", icon: ClipboardList, to: "/inventory" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources" },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans" },
  { key: "findings", label: "Findings", icon: FileSearch, to: "/findings" },
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "redaction", label: "Redaction", icon: EyeOff, to: "/redaction" },
  { key: "reports", label: "Reports", icon: FileChartColumn, to: "/reports" },
  // web W56 (redesign E3): admins only, as the API (POST /v1/lookup)
  { key: "lookup", label: "Lookup", icon: UserSearch, to: "/lookup", admin: true },
];

/** The sections a person may open: Lookup only for admins (or a key with no role, as the API). */
export const sectionsFor = (isAdmin: boolean) => SECTIONS.filter((s) => !s.admin || isAdmin);

export const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

/** The section a path belongs to, for the top bar's wayfinding. */
export const sectionOf = (path: string) => SECTIONS.find((s) => isCurrent(s.to, path));
