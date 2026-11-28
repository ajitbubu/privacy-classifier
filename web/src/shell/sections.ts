/**
 * The app's sections, in sidebar order (web W52). One list: the Sidebar draws it, and the command
 * palette (web W57) reads it, so a new section appears in both (redesign eng review: no
 * hand-synced lists).
 */
import {
  Database, EyeOff, FileChartColumn, FileSearch, LayoutDashboard, ScanSearch, ShieldCheck,
  type LucideIcon,
} from "lucide-react";

export interface Section { key: string; label: string; icon: LucideIcon; to: string }

export const SECTIONS: Section[] = [
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources" },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans" },
  { key: "findings", label: "Findings", icon: FileSearch, to: "/findings" },
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "redaction", label: "Redaction", icon: EyeOff, to: "/redaction" },
  { key: "reports", label: "Reports", icon: FileChartColumn, to: "/reports" },
];

export const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

/** The section a path belongs to, for the top bar's wayfinding. */
export const sectionOf = (path: string) => SECTIONS.find((s) => isCurrent(s.to, path));
