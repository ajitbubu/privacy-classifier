import type { Overview as OverviewData } from "../api/types";

const NOW = Date.now();
const WEEK = 7 * 86_400_000;

/** An Overview answer with every section filled (web W26 tests). */
export function overviewData(extra: Partial<OverviewData> = {}): OverviewData {
  return {
    generated_ms: NOW,
    last_scan_ms: NOW - 3_600_000,
    weeks: Array.from({ length: 8 }, (_, i) => ({ start_ms: NOW - (8 - i) * WEEK,
                                                 found: i === 7 ? 12 : 0, redacted: i === 7 ? 9 : 0 })),
    uploads: { found: 12, redacted: 9, not_redacted: 1, awaiting: 2, files: 5 },
    sources: { connected: 2, failing: 1, assets_scanned: 40, values: 31, applications: 1,
               hosting: { on_prem: 1, cloud: 0, this_computer: 0, not_set: 1 },
               new_by_week: [0, 0, 0, 0, 0, 0, 4, 27] },
    categories: [
      { id: "pi", found: 10, redacted: 8, source_values: 20 },
      { id: "phi", found: 0, redacted: 0, source_values: 0 },
      { id: "pfi", found: 2, redacted: 1, source_values: 10 },
      { id: "sens", found: 0, redacted: 0, source_values: 0 },
      { id: "oid", found: 0, redacted: 0, source_values: 0 },
      { id: "cred", found: 0, redacted: 0, source_values: 1 },
    ],
    regulations: [
      { id: "DPDP_INDIA", label: "DPDP Act 2023", found: 12, redacted: 9, upload_scans: 1, sources: 2 },
      { id: "HIPAA", label: "HIPAA", found: 0, redacted: 0, upload_scans: 0, sources: 0 },
    ],
    hotspots: [
      { kind: "source", id: "s1", name: "share", source_kind: "fs", unit: "values", unredacted: 31,
        top_category: "pi", risk: "high" },
      { kind: "upload", id: "u1", name: "Q3 records", source_kind: "upload", unit: "items",
        unredacted: 3, top_category: "pfi", risk: "medium" },
    ],
    active_scans: { count: 1, scans: [{ kind: "upload", id: "u2", name: "HR forms", state: "running",
                                        files_finished: 1, files_total: 4, percent: 37 }] },
    attention: [
      { kind: "awaiting_review", tone: "warning", count: 2, scans: 1, scan_id: "u1", scan_name: "Q3 records" },
      { kind: "source_failed", tone: "destructive", source_id: "s2", source_name: "crm-db",
        error_code: null },
    ],
    truncated: false,
    source_families: [{ id: "relational", count: 1 }, { id: "file_storage", count: 1 }],
    objects: { total: 45, from_sources: 40, upload_files: 5,
               shapes: [{ id: "structured", count: 30 }, { id: "semi_structured", count: 5 },
                        { id: "unstructured", count: 10 }],
               types: [{ id: "table", count: 30 }, { id: "file", count: 13 }, { id: "mailbox", count: 2 }] },
    discovery: { total: 45, read_in_full: 36, sampled: 4, partly_read: 3, not_read: 2 },
    elements: { tables: 30, listed: 240, read: 228 },  // web W129
    scope: null,
    by_application: [  // web W120
      { id: "app-1", name: "Payroll", organization: "Acme India", department: "HR", sources: 1, values: 21,
        categories: [{ id: "pi", count: 15 }, { id: "pfi", count: 5 }, { id: "cred", count: 1 }],
        top_category: "pi", risk: "high" },
      { id: null, name: null, organization: null, department: null, sources: 1, values: 10,
        categories: [{ id: "pi", count: 5 }, { id: "pfi", count: 5 }], top_category: "pi", risk: "medium" },
    ],
    ...extra,
  };
}

