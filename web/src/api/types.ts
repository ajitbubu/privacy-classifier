// Shapes returned by the API (src/pii_app/api.py). Values are never present:
// names are already masked and findings carry masked strings only.

export type ScanState =
  | "draft" | "queued" | "running" | "pausing" | "paused" | "completed" | "stopped" | "failed";
export type Coverage = "scanned" | "partial" | "failed" | "not_scanned";
export type Style = "blackout" | "asterisks" | "label" | "partial";

export interface CoverageReason { code: string; locus: string | null; detail: string | null }

export interface ScanFile {
  id: string; name: string; ordinal: number; extension: string; size_bytes: number;
  stage: "queued" | "extracting" | "detecting" | "done" | "failed" | "not_scanned";
  coverage: Coverage | null; coverage_reasons: CoverageReason[]; error_code: string | null;
  findings_count: number; started_ms: number | null; finished_ms: number | null;
}

export interface ScanConfig {
  pack?: string; data_types?: string[] | null; mode?: "strict" | "balanced"; style?: Style;
}

export interface Scan {
  id: string; name: string; state: ScanState; control: string | null; created_by: string;
  created_ms: number; started_ms: number | null; finished_ms: number | null; expires_ms: number;
  files_total: number; files_state: "present" | "deleting" | "deleted";
  error_code: string | null; config: ScanConfig; files?: ScanFile[];
  /** List view only: finished files and findings in them (only ever rise). */
  progress?: { files_finished: number; findings: number };
}

export interface DataType {
  id: string; category: string; name: string; description: string; masked_example: string;
  label: string;
}
export interface Catalog {
  policy_version: string;
  categories: { id: string; name: string }[];
  data_types: DataType[];
  packs: { id: string; label: string; data_type_ids: string[] }[];
  notice: string;
}

export interface Limits {
  max_file_bytes: number; max_pdf_pages: number; max_extracted_chars: number;
  max_image_pixels: number; accepted_extensions: string[]; redactable_extensions: string[];
  /** Upload scans read these types in batches: files up to max_large_file_bytes. */
  large_file_extensions: string[]; max_large_file_bytes: number;
  /** All files of one upload scan together. */
  max_upload_bytes: number;
  /** Redacted copies are made of files up to this size. */
  max_redact_bytes: number;
  /** ...except these, redacted at any accepted size. */
  large_redactable_extensions: string[];
}

export interface Health {
  api: "ok"; worker: "ok" | "stale" | "never_seen" | "not_configured";
  worker_last_seen_ms: number | null; now_ms: number;
}

export interface PreviewRow {
  occurrence_id: string; file_id: string; file_name: string; entity: string; type_name: string;
  masked: string | null; after: string | null; unavailable_reason: string | null;
  decision: "redact" | "keep"; style: Style | null; reason: string | null; provenance: string;
  partly_redacted: boolean;
}
export interface Preview {
  page: number; page_size: number; total: number; style: Style;
  hashes: Record<string, string>; totals: { redact: number; keep: number };
  types: { entity: string; type_name: string; count: number; redact: number; keep: number;
           rule: { decision: "redact" | "keep"; style: Style | null; reason: string | null } | null }[];
  /** Per file: what its redacted copy drops beyond the masks (design 3B). */
  removals: { file_id: string; name: string; items: string[] }[];
  rows: PreviewRow[];
}

export interface Redactions {
  run_id: string; approved_by: string; approved_ms: number; finished_ms: number | null;
  files: { scan_file_id: string; name: string; status: string; reason_code: string | null;
           downloadable: boolean }[];
}

export interface Counts { detected: number; redacted: number; not_redacted: number; awaiting: number }
export interface Results {
  totals: Counts;
  by_type: (Counts & { entity: string })[];
  files: (Counts & { file_id: string; name: string; coverage: Coverage | null;
                     coverage_reasons: CoverageReason[]; error_code: string | null;
                     outcome: "awaiting" | "queued" | "running" | "verified" | "not_redacted" | "failed";
                     outcome_reason: string | null; downloadable: boolean })[];
  coverage: Record<Coverage, number>;
  not_redacted_reasons: { reason: string; count: number }[];
  run: { id: string; state: string; approved_by: string; approved_ms: number;
         finished_ms: number | null; files_done: number; files_total: number } | null;
  files_state: "present" | "deleting" | "deleted"; files_deleted_ms: number | null;
  expires_ms: number; from_snapshot: boolean;
}
