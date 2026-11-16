/**
 * Sample data for the Overview dashboard: every number from the canvas
 * (Overview.dc.html), typed as the API we expect, so wiring real data later
 * changes only this file and the data hook. The figures are chosen to
 * reconcile (overview.test.ts). Names are invented; there are no values here,
 * only counts.
 */
import type { SCAN_STATES } from "../status/badges";

export type CategoryId = "pi" | "phi" | "pfi" | "sens" | "oid" | "cred";
export type Risk = "High" | "Medium" | "Low";

export interface CategoryCount { id: CategoryId; label: string; short: string; found: number; redacted: number }
export interface Week { label: string; found: number; redacted: number }  // thousands of items

export interface Overview {
  kpis: {
    sources: number; sourcesNeedingAttention: number; filesScanned: number; filesThisWeek: number;
    found: number; uniqueFound: number; redacted: number;
  };
  attention: { title: string; fix: string; action: string; tone: "warning" | "destructive" }[];
  weeks: Week[];
  weeksMax: number;
  categories: CategoryCount[];
  hotspots: { source: string; kind: string; unredacted: number; category: CategoryId; risk: Risk }[];
  scans: { name: string; source: string; state: keyof typeof SCAN_STATES; percent: number }[];
  policies: { name: string; region: string; sources: number }[];
  ranges: { value: string; label: string }[];
  defaultRange: string;
}

export const OVERVIEW: Overview = {
  kpis: {
    sources: 9, sourcesNeedingAttention: 2, filesScanned: 248_310, filesThisWeek: 18_420,
    found: 1_420_860, uniqueFound: 214_000, redacted: 1_337_029,
  },
  attention: [
    { title: "364 items awaiting review", tone: "warning", action: "Review",
      fix: "Q3 Customer Records needs your approval before these are masked." },
    { title: "Salesforce sign-in expired", tone: "destructive", action: "Reconnect",
      fix: "Reconnect with an admin account to keep scanning it." },
    { title: "Branch file share can’t be reached", tone: "destructive", action: "Fix",
      fix: "Check the scanning agent on \\\\fs01 is running, then retry." },
    { title: "Passwords found in 3 shared folders", tone: "warning", action: "View",
      fix: "62 credentials are not redacted yet. Review and rotate them." },
  ],
  weeks: [
    { label: "W1", found: 142, redacted: 128 }, { label: "W2", found: 168, redacted: 155 },
    { label: "W3", found: 151, redacted: 146 }, { label: "W4", found: 190, redacted: 176 },
    { label: "W5", found: 205, redacted: 190 }, { label: "W6", found: 176, redacted: 168 },
    { label: "W7", found: 214, redacted: 199 }, { label: "W8", found: 174, redacted: 170 },
  ],
  weeksMax: 250,
  categories: [
    { id: "pi", label: "PI · Personal", short: "PI", found: 820_400, redacted: 781_600 },
    { id: "phi", label: "PHI · Health", short: "PHI", found: 214_300, redacted: 199_800 },
    { id: "pfi", label: "PFI · Financial", short: "PFI", found: 228_960, redacted: 218_900 },
    { id: "sens", label: "Sensitive", short: "Sensitive", found: 61_200, redacted: 55_100 },
    { id: "oid", label: "Online IDs", short: "Online IDs", found: 78_500, redacted: 70_129 },
    { id: "cred", label: "Credentials", short: "Credentials", found: 17_500, redacted: 11_500 },
  ],
  hotspots: [
    { source: "Claims archive", kind: "Amazon S3", unredacted: 21_480, category: "phi", risk: "High" },
    { source: "HR site", kind: "SharePoint", unredacted: 14_120, category: "pi", risk: "High" },
    { source: "Branch file share", kind: "Windows file share", unredacted: 9_870, category: "pi", risk: "Medium" },
    { source: "customers-db", kind: "PostgreSQL", unredacted: 6_240, category: "pfi", risk: "Medium" },
    { source: "Sales CRM", kind: "Salesforce", unredacted: 2_110, category: "pi", risk: "Low" },
  ],
  scans: [
    { name: "Q3 Customer Records", source: "Upload · 1,000 files", state: "running", percent: 31 },
    { name: "HR Onboarding Forms", source: "SharePoint · HR site", state: "running", percent: 68 },
    { name: "Claims Archive 2025", source: "Amazon S3 · claims-archive", state: "paused", percent: 45 },
    { name: "Vendor Contracts", source: "Google Drive · Legal", state: "queued", percent: 0 },
  ],
  policies: [
    { name: "DPDP Act 2023", region: "India", sources: 7 },
    { name: "GDPR", region: "European Union", sources: 3 },
    { name: "HIPAA", region: "United States, health", sources: 2 },
    { name: "PCI DSS", region: "Card data", sources: 2 },
  ],
  ranges: [
    { value: "7d", label: "Last 7 days" }, { value: "30d", label: "Last 30 days" },
    { value: "8w", label: "Last 8 weeks" }, { value: "90d", label: "Last 90 days" },
  ],
  defaultRange: "8w",
};
