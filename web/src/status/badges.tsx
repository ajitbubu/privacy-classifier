/**
 * One map from every state the backend reports to a design-system Badge
 * variant, a Lucide icon and a label (ui DT2, design 5A, 1C, eng D25). Screens
 * never pick badge colours themselves. Icons are decorative: the label is the
 * text, so colour is never the only signal.
 */
import {
  Archive, Ban, CalendarClock, CircleAlert, CircleCheck, CircleDashed, CircleMinus, CirclePlay,
  CircleStop, Clock, Columns3, Download, Eye, FileText, Hourglass, Pause, Pen, RefreshCw, Rows3, Search,
  ShieldCheck, TriangleAlert, type LucideIcon,
} from "lucide-react";

import { Badge } from "../ds";

export type Variant =
  | "default" | "secondary" | "outline" | "ghost" | "info" | "success" | "warning"
  | "destructive" | "accent";

/** `verified`: a redacted copy whose re-scan found none of the values; the one blue badge
 *  (web W64, DESIGN.md: blue only for actions, focus and verified copies). */
export interface BadgeSpec { variant: Variant; icon: LucideIcon; label: string; verified?: true }

/** Scan states (canvas StateBadge) plus the derived ones from 1C and 2B. */
export const SCAN_STATES = {
  draft: { variant: "outline", icon: Pen, label: "Draft" },  // web W72: the canvas's icons
  queued: { variant: "secondary", icon: Clock, label: "Queued" },
  waiting_for_worker: { variant: "secondary", icon: Clock, label: "Waiting for a worker" },
  running: { variant: "info", icon: RefreshCw, label: "Running" },  // web W41: as mockup 05
  pausing: { variant: "warning", icon: Hourglass, label: "Pausing" },
  // web K3: Stop finishes the file in hand first.
  stopping: { variant: "warning", icon: Hourglass, label: "Stopping" },
  paused: { variant: "warning", icon: Pause, label: "Paused" },
  // Neutral, like coverage: a finished scan says nothing about the data being
  // safe, least of all when it found nothing (CLAUDE.md, ui design 2A).
  completed: { variant: "secondary", icon: CircleCheck, label: "Completed" },
  completed_with_exceptions: { variant: "warning", icon: CircleAlert,
                               label: "Completed with exceptions" },
  stopped: { variant: "secondary", icon: CircleStop, label: "Stopped" },
  failed: { variant: "destructive", icon: TriangleAlert, label: "Failed" },
} satisfies Record<string, BadgeSpec>;

/** web W72: a file's stage while a scan runs (the canvas's Files table). Done stays neutral, as
 *  coverage does: a finished file says nothing about its data being safe. */
export const STAGE = {
  // web W84: the canvas's File Row stage labels
  queued: { variant: "secondary", icon: Clock, label: "Queued" },
  extracting: { variant: "info", icon: FileText, label: "Extracting Text" },
  reading_image: { variant: "info", icon: Eye, label: "Reading Image" },
  detecting: { variant: "accent", icon: Search, label: "Detecting" },
  done: { variant: "secondary", icon: CircleCheck, label: "Done" },
  failed: { variant: "destructive", icon: TriangleAlert, label: "Failed" },
  not_scanned: { variant: "outline", icon: Ban, label: "Not scanned" },
} satisfies Record<string, BadgeSpec>;

/** File coverage (scan_files.coverage). Never success-coloured: being scanned
 *  is a fact, not a clean bill (ui design 2A). */
export const COVERAGE = {
  scanned: { variant: "secondary", icon: CircleCheck, label: "Scanned" },
  partial: { variant: "warning", icon: CircleDashed, label: "Partly scanned" },
  not_scanned: { variant: "outline", icon: Ban, label: "Not scanned" },
  failed: { variant: "destructive", icon: TriangleAlert, label: "Failed" },
} satisfies Record<string, BadgeSpec>;

/** Redaction outcome per file (redaction_files.status, plus awaiting approval). */
export const OUTCOME = {
  awaiting: { variant: "outline", icon: Hourglass, label: "Awaiting approval" },
  queued: { variant: "secondary", icon: Clock, label: "Queued" },
  running: { variant: "info", icon: CirclePlay, label: "Redacting" },
  // web W85: the canvas says "Re-scanned, nothing remaining"; kept items may remain, so "verified"
  verified: { variant: "success", icon: ShieldCheck, label: "Re-scanned, verified", verified: true },
  not_redacted: { variant: "secondary", icon: CircleMinus, label: "Not redacted" },
  failed: { variant: "destructive", icon: TriangleAlert, label: "Failed" },
} satisfies Record<string, BadgeSpec>;

/** Upload capability (ui design 1B), from /v1/limits. */
export const CAPABILITY = {
  scan_and_redact: { variant: "info", icon: ShieldCheck, label: "Scan and redact" },
  scan_only: { variant: "outline", icon: CircleMinus, label: "Scan only" },
  too_large: { variant: "destructive", icon: Ban, label: "Too large" },
  not_accepted: { variant: "destructive", icon: Ban, label: "Type not accepted" },
} satisfies Record<string, BadgeSpec>;

/** web W63: the Data Inventory's risk (the highest tier of the findings still standing). Nothing
 *  found is never a risk: it has no entry here and shows as "None found" text, never "Low". */
export const TIER = {
  RESTRICTED: { variant: "destructive", icon: TriangleAlert, label: "High" },
  CONFIDENTIAL: { variant: "warning", icon: CircleAlert, label: "Medium" },
} satisfies Record<string, BadgeSpec>;

/** web W63: the Data Inventory's other states. Outline for what says nothing about the data
 *  (not read, not scanned yet, no longer scanned); grey for a sample, never success. */
export const INVENTORY = {
  column_names_only: { variant: "outline", icon: Columns3, label: "Column names only" },
  not_scanned_yet: { variant: "outline", icon: Clock, label: "Not scanned yet" },
  no_longer_scanned: { variant: "outline", icon: Archive, label: "No longer scanned" },
  sampled: { variant: "secondary", icon: Rows3, label: "Sampled" },
  // web W65: scanned, but nothing listed (the run failed before listing, or is still running)
  none_listed: { variant: "outline", icon: CircleDashed, label: "Nothing listed" },
  scanning: { variant: "info", icon: RefreshCw, label: "Scanning now" },
  paused: { variant: "warning", icon: Pause, label: "Paused" },
  stopped: { variant: "secondary", icon: CircleStop, label: "Stopped" },
  failed: { variant: "destructive", icon: TriangleAlert, label: "Last run failed" },
  old: { variant: "warning", icon: CalendarClock, label: "Old" },
  // web W115: the Data Ecosystem redesign's states. Discovered stays neutral, as coverage does:
  // a read says nothing about the data being safe (ui design 2A).
  discovered: { variant: "secondary", icon: CircleCheck, label: "Discovered" },
  partly_read: { variant: "warning", icon: CircleDashed, label: "Partly read" },
  partly_discovered: { variant: "info", icon: CircleDashed, label: "Partly discovered" },
  needs_attention: { variant: "warning", icon: CircleAlert, label: "Needs attention" },
} satisfies Record<string, BadgeSpec>;

export const DOWNLOAD = {
  ready: { variant: "success", icon: Download, label: "Download ready" },
  expired: { variant: "secondary", icon: Ban, label: "Download expired" },
} satisfies Record<string, BadgeSpec>;

export function StatusBadge({ spec, className = "" }: { spec: BadgeSpec; className?: string }) {
  const Icon = spec.icon;
  return (
    <span className={`ssb ${spec.verified ? "badge-verified " : ""}${className}`.trim()}
          style={{ display: "inline-flex" }}>
      <Badge variant={spec.variant}>
        <Icon aria-hidden="true" />
        {spec.label}
      </Badge>
    </span>
  );
}

export function ScanStateBadge({ state }: { state: keyof typeof SCAN_STATES }) {
  return <StatusBadge spec={SCAN_STATES[state]} className={`ssb-${state}`} />;
}
