// Shapes returned by the API (src/pii_app/api/routes.py). Values are never present:
// names are already masked and findings carry masked strings only.

export type ScanState =
  | "draft" | "queued" | "running" | "pausing" | "stopping" | "paused" | "completed" | "stopped"
  | "failed";  // web K3: stopping
export type Coverage = "scanned" | "partial" | "failed" | "not_scanned";
// gap T26b: hash, pseudonymize and generalize (backend: redact.STYLES).
// gap T26c: tokenize (a vault token, reversible only through the vault).
export type Style = "blackout" | "asterisks" | "label" | "partial" | "generalize" | "pseudonymize"
  | "tokenize" | "hash";

export interface CoverageReason { code: string; locus: string | null; detail: string | null }

export interface ScanFile {
  id: string; name: string; ordinal: number; extension: string; size_bytes: number;
  /** web W16 (PRD P5): reading_image while scanned pages are read with OCR. */
  stage: "queued" | "extracting" | "reading_image" | "detecting" | "done" | "failed" | "not_scanned";
  coverage: Coverage | null; coverage_reasons: CoverageReason[]; error_code: string | null;
  findings_count: number; started_ms: number | null; finished_ms: number | null;
  /** web W16 (PRD P6): how far through the file the scan has got, while it runs. */
  progress_done?: number | null; progress_total?: number | null; progress_unit?: "pages" | "bytes" | null;
  /** web W19 (PRD U7): an archive's files, each with how it went. */
  members?: ArchiveMember[] | null;
}

/** web W19: one file inside an uploaded archive. */
export interface ArchiveMember {
  locus: string; name: string; extension: string; size: number;
  status: "scanned" | "skipped" | "failed"; code: string | null; findings?: number;
}

/** A saved policy (PRD C8): a named selection of data types and settings. */
export interface Policy {
  id: string; name: string; created_by: string; created_ms: number;
  /** web W50: who last changed it in place, and when; null until then */
  updated_by: string | null; updated_ms: number | null;
  pack: string; data_types: string[]; mode: "strict" | "balanced" | "broad"; style: Style;
  style_options: StyleOptions; overrides: Record<string, Style>;
}
/** Who the API says is calling. csrf is set for a browser session only. */
export interface Session {
  actor: string; signed_in_with: "session" | "api_key";
  /** null: a key with no role, which may do everything. */
  role?: "viewer" | "reviewer" | "admin" | null;
  csrf: string | null; expires_ms: number | null;
}
/** Options of the styles, one set per scan (backend: redact.StyleOptions). */
export interface StyleOptions {
  asterisk_char: "*" | "X" | "#"; asterisk_fixed: boolean;
  label_brackets: "square" | "angle" | "curly"; label_case: "upper" | "title";
  partial_keep: number; partial_side: "end" | "start";
  /** Data type id -> the text of its label, written as typed (PRD X4). */
  label_text: Record<string, string>;
  /** "[PERSON 1]": the same value has the same number in the whole scan (PRD X6). */
  label_numbered: boolean;
  /** gap T75: a partial mask of a name keeps each word's first letter. */
  partial_names?: boolean;
}
export interface ScanConfig {
  pack?: string; data_types?: string[] | null; mode?: "strict" | "balanced" | "broad"; style?: Style;
  style_options?: StyleOptions;
  /** Review of PR #9: how each data type is written when redacted (never whether). */
  type_styles?: Record<string, Style>;
}

export interface Scan {
  id: string; name: string; state: ScanState; control: string | null; created_by: string;
  created_ms: number; started_ms: number | null; finished_ms: number | null; expires_ms: number;
  files_total: number; files_state: "present" | "deleting" | "deleted";
  error_code: string | null; config: ScanConfig; files?: ScanFile[];
  /** PRD P3, P8: active scanning time so far and the start of the running segment, if any. */
  active_ms?: number; segment_started_ms?: number | null;
  /** List view only: finished files and findings in them (only ever rise), and the percent
   *  the scan's own page shows (web W98). */
  progress?: { files_finished: number; findings: number; percent: number };
  /** PRD S7, V7: the timeline, oldest first (the scan's own view only). */
  events?: ScanEvent[];
}
/** PRD S7: one control action or outcome. actor is null when the scan itself changed state. */
export interface ScanEvent {
  action: "started" | "pause_requested" | "paused" | "resumed" | "stop_requested" | "stopped"
    | "cancelled" | "completed" | "failed" | "rescan" | "rescan_remaining" | "original_viewed" | "values_viewed"
    | "redaction_style_set" | "files_deleted" | "file_retried"
    | "redacted_log_viewed" | "redacted_log_exported"  // web W13
    | "auto_stopped";  // web W17 (PRD S6)
  actor: string | null; at_ms: number;
}

export interface DataType {
  id: string; category: string; name: string; description: string; masked_example: string;
  label: string;
  /** Set for a custom data type: the id to delete it by. */
  custom_type_id?: string;
}
/** A custom data type (PRD C2): a named pattern someone added. */
export interface CustomType {
  id: string; entity: string; name: string; description: string; pattern: string;
  label_regex: string | null; validator: "none" | "luhn" | "verhoeff" | "mod36"; window: number;
  created_by: string; created_ms: number;
  updated_by: string | null; updated_ms: number | null;  // web W50
}
export type NewCustomType = Pick<CustomType, "name" | "description" | "pattern" | "label_regex" | "validator">;
/** web W50: what an edit changes; the name stays. */
export type CustomTypeEdit = Omit<NewCustomType, "name">;
/** web W51: where a pattern finds something in sample text: Python character offsets (code
 *  points), never the values. */
export interface PatternTry { matches: { start: number; end: number }[]; more: boolean }
export interface Catalog {
  policy_version: string;
  /** description: one line per category (web W8). */
  categories: { id: string; name: string; description?: string }[];
  data_types: DataType[];
  /** description: what the pack switches on, from its own types (web W8). */
  packs: { id: string; label: string; data_type_ids: string[]; description?: string }[];
  notice: string;
}

export interface Limits {
  max_file_bytes: number; max_pdf_pages: number; max_extracted_chars: number;
  max_image_pixels: number; accepted_extensions: string[]; redactable_extensions: string[];
  /** Upload scans read these types in batches: files up to max_large_file_bytes. */
  large_file_extensions: string[]; max_large_file_bytes: number;
  /** All files of one upload scan together. */
  max_upload_bytes: number;
  /** web W20 (PRD U5): files of one upload scan, stored and still sending. */
  max_upload_files: number;
  /** Redacted copies are made of files up to this size. */
  max_redact_bytes: number;
  /** ...except these, redacted at any accepted size. */
  large_redactable_extensions: string[];
  /** gap T26b: styles this server can write (hash and pseudonymize need its key). */
  styles?: Style[];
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
  /** web W36: how the copy writes it: the style's output, a black box (PDF pages), or not at all. */
  output?: "text" | "boxes" | "removed";
  /** web W15: its place in the file (a page, message part, block of rows), the place's id
   *  for ?place=, and its own position there ("Page 2 · form fields", "Row 14"). */
  place: string; place_key: string; where: string;
  /** web W15: with ?compare=: what the copy would hold with that default style, and the
   *  style the finding would get (a type rule or Keep comes out the same). */
  after_compare?: string | null; style_compare?: Style | null;
}
/** web W15: one page, message part or block of rows of a file, with its findings. */
export interface PreviewPlace { key: string; label: string; count: number; redact: number; keep: number }
export interface PreviewFilePlaces {
  file_id: string; name: string; places: PreviewPlace[];
  /** Why this file's values can't be shown, when known before reading it. */
  unavailable_reason: string | null;
  /** Why approving gives this file no redacted copy (the redaction run's rule); null: it gets one. */
  not_redacted_reason: string | null;
  /** Partly scanned, so the run checks on reading whether it can redact it (an email whose
   *  unscanned attachment its copy would keep is refused then). */
  checked_on_redaction: boolean;
}
export interface Preview {
  page: number; page_size: number; total: number; style: Style;
  /** web W15: how many findings these pages are cut from (all, a file's, a place's, or the
   *  first of every place), and every file's places in document order. */
  rows_total: number; places: PreviewFilePlaces[];
  /** web W15: the style shown beside the one to apply; never part of `hashes`. */
  compare: Style | null;
  hashes: Record<string, string>; totals: { redact: number; keep: number; keep_needs_review: number };
  types: { entity: string; type_name: string; count: number; redact: number; keep: number;
           rule: { decision: "redact" | "keep"; style: Style | null; reason: string | null } | null }[];
  /** Per file: what its redacted copy drops beyond the masks (ui design 3B). */
  removals: { file_id: string; name: string; items: string[] }[];
  rows: PreviewRow[];
}

export interface Redactions {
  run_id: string; approved_by: string; approved_ms: number; finished_ms: number | null;
  files: { scan_file_id: string; name: string; status: string; reason_code: string | null;
           downloadable: boolean }[];
}

/** web W55 (redesign E2): a redacted copy's verification receipt. Counts, data types, places and
 *  codes only, never a value. counts is null for a copy written before migration 0032. */
export interface ReceiptVersions {
  policy_version?: string | null; model_reference?: string | null;
  normalization_version?: string | number | null; extraction_version?: string | number | null;
}
export interface Receipt {
  scan_name: string; files_deleted: boolean;
  file: { id: string; name: string; ordinal: number };
  run: { id: string; state: string; approved_by: string; approved_ms: number; started_ms: number | null;
         finished_ms: number | null };
  status: "verified" | "not_redacted" | "failed" | "queued" | "running";
  statement: string; reason_code: string | null; reason: string | null;
  counts_kind: "written" | "approved" | null;
  counts: { entity: string; name: string; count: number }[] | null;
  leftovers: { code: string; label: string; entity: string | null; name: string | null; place: string | null; count: number }[];
  versions: { detection: ReceiptVersions | null; verification: ReceiptVersions | null };
}

/** web W56 (redesign E3): where a value was found in scheduled sources (POST /v1/lookup).
 *  Never the value: each match is a finding's masked place and status. */
export interface LookupMatch {
  source: string; locator: string; coverage: string; structural_path: string | null; finding_id: string;
  status: "current" | "unverified" | "not_detected" | "asset_not_listed"; suppressed: boolean;
}
/** TODOS.md (redesign R6): an upload file whose current results hold the value; places are occurrences. */
export interface LookupUpload { scan_id: string; scan: string; file_id: string; file: string; places: number }
export interface LookupResult {
  entity: string; matches: LookupMatch[]; awaiting_rescan: string[];
  uploads: LookupUpload[]; uploads_awaiting_rescan: { scan_id: string; scan: string }[];
}
/** web W112: one person by several identifiers, answered by place. also_found: the other data types
 *  the place holds (the place's, not proven this person's). */
export interface PersonPlaceSource {
  kind: "source"; source: string; asset_id: string; locator: string; coverage: string; matched: string[];
  finding_ids: string[]; status: LookupMatch["status"]; suppressed: boolean; also_found: string[];
}
export interface PersonPlaceUpload {
  kind: "upload"; scan_id: string; scan: string; file_id: string; file: string; matched: string[];
  places: number; also_found: string[];
}
export interface PersonResult {
  identifiers: { entity: string; sources: number; upload_files: number }[];
  places: (PersonPlaceSource | PersonPlaceUpload)[];
  summary: { sources: number; source_places: number; upload_scans: number; upload_files: number; data_types: string[] };
  awaiting_rescan: string[]; uploads_awaiting_rescan: { scan_id: string; scan: string }[];
}
export interface LookupRecord { actor: string; entity: string; matches: number; looked_up_ms: number }

export interface OutcomeCounts { detected: number; redacted: number; not_redacted: number; awaiting: number }
/** web W12 (PRD R2): occurrences, and the same counts in unique values (missing in counts saved
 *  before W12). A value whose occurrences ended differently counts once in each outcome. */
export interface Counts extends OutcomeCounts { unique?: OutcomeCounts }
/** web W17 (PRD P10): a scan that finished, failed or was stopped after the pause limit. */
export interface Notice { scan_id: string; name: string; action: "completed" | "failed" | "auto_stopped"; at_ms: number }

export interface Residual { code: string; entity: string | null; locus: string | null; count: number }
export interface Results {
  totals: Counts;
  by_type: (Counts & { entity: string })[];
  files: (Counts & { file_id: string; name: string; coverage: Coverage | null;
                     coverage_reasons: CoverageReason[]; error_code: string | null;
                     outcome: "awaiting" | "queued" | "running" | "verified" | "not_redacted" | "failed";
                     outcome_reason: string | null; downloadable: boolean; extension?: string;
                     /** gap T146: which check refused the copy, a fixed code (missing before it). */
                     outcome_detail?: string | null;
                     /** web W14 (PRD R7): what the re-scan of a refused copy still found (missing
                      *  in counts saved before W14). A data type and place, never a value. */
                     residuals?: Residual[] })[];
  /** web W12 (PRD R10): the counts cover part of the scan (missing: whole, or saved before W12). */
  partial?: { reason: "running" | "paused" | "stopped"; files_not_scanned: number } | null;
  coverage: Record<Coverage, number>;
  not_redacted_reasons: { reason: string; count: number }[];
  /** "What Was Redacted". Missing in counts saved before this was added. */
  redaction_log?: { file_id: string; entity: string; result: "redacted" | "not_redacted";
                    style: Style | null; reason: string | null; count: number }[];
  run: { id: string; state: string; approved_by: string; approved_ms: number;
         finished_ms: number | null; files_done: number; files_total: number } | null;
  files_state: "present" | "deleting" | "deleted"; files_deleted_ms: number | null;
  expires_ms: number; from_snapshot: boolean;
}

/** web W13 (PRD R5, X10): one redacted value. Never the value: its shape, and what the copy
 *  holds when the style says nothing more (blackout, asterisks, label; null otherwise). An
 *  image or PDF page draws a black box whatever the style ("boxes"); a PDF's form fields are
 *  left out of the copy ("removed"). */
export interface RedactedLogRow {
  id: string; entity: string; shape: string | null; masked_output: string | null;
  file_id: string; file: string; locus: string; style: Style | null;
  /** web W101: the place in words ("Page 4"). */
  place?: string;
  drawn: "text" | "boxes" | "removed"; redacted_ms: number | null; approved_by: string;
}
export interface RedactedLog {
  rows: RedactedLogRow[]; total: number; offset: number;
  run: { id: string; approved_by: string; approved_ms: number } | null;
  files_state: "present" | "deleting" | "deleted" | null;
}
export interface RedactedLogQuery { entity?: string; file_id?: string; style?: Style; q?: string; offset?: number }

/** web W33 (K20): a detection in a file's text. Offsets are into its section's text. */
export interface DocumentSpan {
  occurrence_id: string; start: number; end: number; entity: string; type_name: string;
  category: string; detectors: string[]; validation: string; score: number | null;
  decision: "redact" | "keep"; needs_review: boolean;
  /** web W15: where it is, in the server's words ("Page 2 · form fields", "Row 14"). */
  where: string;
  /** web W34: the redaction job's style for it (null: kept), what the copy writes, and why kept. */
  style?: Style | null; after?: string | null; reason?: string | null;
}

export interface DocumentRedaction {
  start: number; end: number; entity: string; after: string | null; occurrence_ids: string[];
}

/** web W33: a file's text with its detections; shapes unless `original` (a reviewer asked). */
export interface FileDocument {
  file_id: string; name: string; original: boolean;
  /** web W34: how the copy writes a section: each value's style output ("text"), a black box
   *  whatever the style ("boxes": a PDF's pages become images), or not at all ("removed"). */
  sections: { locus: string; where: string; text: string; spans: DocumentSpan[]; output?: "text" | "boxes" | "removed";
                /** Review of PR #9: what the writer redacts, merged as it merges (kept ones ignored). */
                redactions?: DocumentRedaction[] }[];
  unplaced: (DocumentSpan & { locus: string })[];
  unavailable_reason: string | null;
}

/** web W41: a run of a source (a folder source or a scheduled job), for the Scans page.
 *  Names of the source and of who asked; counts only, never a file's name. */
/** web W48: a saved source asked to scan that the worker hasn't started yet. */
export interface QueuedSource { source: string; kind: string; requested_by: string | null; requested_ms: number }

export interface SourceRun {
  id: string; source: string; kind: string;
  /** web W46: the source's id, as the Findings page's source filter takes it. */
  source_id: string;
  /** "resumed": asked for again after a pause, until the run that goes on has started. */
  status: "running" | "paused" | "resumed" | "stopped" | "completed" | "partial" | "failed" | "abandoned" | "superseded";
  started_ms: number; finished_ms: number | null;
  assets_total: number | null; assets_done: number | null; findings_found: number | null;
  started_by: string | null;
  /** A Pause or Stop asked for and not yet taken up by the runner, and who asked. */
  control: "pause" | "stop" | null; control_by: string | null;
  error_code: string | null;
  /** Why a run ended early: "requested" (someone paused or stopped it) or "uploads_first". */
  reason: string | null;
  /** SAP protocol counters only; provider URLs, records, and arbitrary connector metadata are excluded. */
  sap_telemetry?: { http_requests?: number; http_failures?: number; throttled_retries?: number;
                    auth_renewals?: number; cursor_expired_restarts?: number;
                    provider_budget_wait_ms?: number; provider_budget_deferrals?: number;
                    throttle_retry_wait_ms?: number } | null;
  /** The worker runs this source, so Resume can ask for it again. */
  resumable: boolean;
  /** web W92: running, but no worker is behind it (killed or restarted): only Stop helps, at once. */
  stale: boolean;
}

/** web W40 (K6): one page of an image or PDF. `before` and `after` are JPEGs (base64): before
 *  with every detected value painted out on the server, after as the copy will hold it (black
 *  boxes, kept values painted out). Boxes are [left, top, right, bottom], fractions of the page. */
export type PageRect = [number, number, number, number];
export interface PageDetection extends DocumentSpan { rects: PageRect[]; shape: string }
export interface FilePage {
  file_id: string; name: string; page: number; pages: number | null;
  method: "image_ocr" | "pdf_native" | "pdf_ocr" | "pdf_picture" | null;
  width: number | null; height: number | null;
  before: string | null; after: string | null; after_reason: string | null;
  detections: PageDetection[];
  redactions: { entity: string; rects: PageRect[]; occurrence_ids: string[] }[];
  unplaced: (DocumentSpan & { locus: string })[];
  unavailable_reason: string | null;
}

/** web W26 (PRD V4): the Overview in one read. Uploads count items, scheduled sources count
 *  values (one per value and location); the two are never added together (web K15). */
export type OverviewCategory = "pi" | "phi" | "pfi" | "sens" | "oid" | "cred" | "custom";
export type Risk = "high" | "medium" | "low";
export type AttentionItem =
  | { kind: "awaiting_review"; tone: "warning"; count: number; scans: number; scan_id: string;
      scan_name: string }
  | { kind: "source_failed"; tone: "destructive"; source_id: string; source_name: string;
      error_code: string | null }
  | { kind: "scan_failed"; tone: "destructive"; scan_id: string; scan_name: string }
  | { kind: "secrets"; tone: "warning"; items: number; values: number }
  /** web W117: sources with no owner; source_name is the first by name. */
  | { kind: "no_owner"; tone: "warning"; count: number; source_name: string }
  /** web W129: no policy file (or one that can't be used), so no element has a tag */
  | { kind: "policy_not_set"; tone: "warning"; status: "not_set" | "error"; code?: string };

export interface Overview {
  generated_ms: number;
  /** web W117: the newest finished upload scan or source read; null before any. */
  last_scan_ms: number | null;
  weeks: { start_ms: number; found: number; redacted: number }[];
  uploads: { found: number; redacted: number; not_redacted: number; awaiting: number; files: number };
  sources: { connected: number; failing: number; assets_scanned: number; values: number;
             /** web W129: applications holding a connected source, sources by hosting, and the
              *  standing values by the week first found (the weeks' order) */
             applications: number; hosting: Record<Hosting | "not_set", number>; new_by_week: number[] };
  categories: { id: OverviewCategory; found: number; redacted: number; source_values: number }[];
  /** region: web W83, where the pack's law is from (catalog.PACK_REGIONS). */
  regulations: { id: string; label: string; region?: string | null; found: number; redacted: number; upload_scans: number;
                 sources: number }[];
  hotspots: { kind: "upload" | "source"; id: string; name: string; source_kind: string;
              unit: "items" | "values"; unredacted: number; top_category: OverviewCategory | null;
              risk: Risk }[];
  /** web W98: percent as the scan's page reads; web W100: a connected source's scan too (its
   *  assets read of those listed; files_* are its assets). */
  active_scans: { count: number; scans: { kind: "upload" | "source"; id: string; name: string; state: ScanState;
                                          source_kind?: string; files_finished: number; files_total: number;
                                          percent: number }[] };
  attention: AttentionItem[];
  truncated: boolean;
  /** web W111: connected sources by family, families in use only (dashboard.FAMILIES). */
  source_families: { id: SourceFamily; count: number }[];
  /** web W111: the inventory's objects (a mailbox is one) and the counted uploads' files. */
  objects: { total: number; from_sources: number; upload_files: number;
             shapes: { id: ObjectShape; count: number }[];
             /** web W117: by the inventory's object type (table, file, mailbox...), most first. */
             types: { id: string; count: number }[] };
  /** web W111: objects by how their latest read went; sampled is never "in full". */
  discovery: { total: number; read_in_full: number; sampled: number; partly_read: number; not_read: number };
  /** web W129: data elements (a table's columns), listed and read; tables only */
  elements: { tables: number; listed: number; read: number };
  /** web W120: the organization or department the source figures are narrowed to; uploads
   *  belong to no application and are left out then. null: everything. */
  scope: { organization: string | null; department: string | null; applications: number; sources: number } | null;
  /** web W120: each application with a connected source in scope, most values first, then the
   *  sources in none (id null); values in the sources' latest reads, by category. */
  by_application: ApplicationValues[];
}
export interface ApplicationValues {
  id: string | null; name: string | null; organization: string | null; department: string | null;
  sources: number; values: number; categories: { id: OverviewCategory; count: number }[];
  top_category: OverviewCategory | null; risk: Risk | null;
}

export type SourceFamily = "relational" | "file_storage" | "enterprise_apps" | "email_chat" | "non_relational"
  | "mainframe_legacy" | "other";
export type ObjectShape = "structured" | "semi_structured" | "unstructured" | "mixed" | "unknown";

/** web W25: findings across uploads (items) or across sources (values); never mixed (K15). */
export type FindingScope = "uploads" | "sources";
export type FindingStatus = "awaiting" | "not_redacted" | "redacted" | "open" | "not_sensitive";
export type FindingTab = "needs_action" | "all" | FindingStatus;

export interface FindingRow {
  id: string; kind: "upload" | "source"; entity: string; type_name: string; category: OverviewCategory;
  /** web K1: the value's shape, every character masked; a source's is its type's example. */
  shape: string | null; shape_is_example: boolean; score: number | null; validation: string;
  detectors: string[]; status: FindingStatus; reason: string | null; style: Style | null;
  source_id: string; source_name: string; source_kind: string; location: string; locus: string;
  file_id: string | null; found_ms: number; packs: string[];
  suppression?: { actor: string; reason: string; created_ms: number } | null;
}

export interface FindingsPage {
  scope: FindingScope; unit: "items" | "values";
  status_counts: Partial<Record<FindingStatus, number>>;
  category_counts: ({ id: OverviewCategory } & Partial<Record<FindingStatus, number>>)[];
  /** web W39: the data types needing the most action, under the page's filters. */
  type_counts?: { entity: string; name: string; category: OverviewCategory; count: number }[];
  sources: { id: string; name: string }[];
  packs: { id: string; label: string }[];
  /** offset is null on a page asked by `after` (gap T132): its place is not counted. */
  total: number; offset: number | null; limit: number; rows: FindingRow[]; truncated: boolean;
  /** gap T132: the row to ask after for the next page; null on a last page. */
  next_after?: string | null;
}

export interface FindingQuery {
  scope: FindingScope; status: FindingTab; category?: string; pack?: string; source?: string;
  q?: string; offset?: number;
  /** gap T132: a row's id: the page of rows after it (keyset). */
  after?: string;
}

export interface FindingDetail extends FindingRow {
  history: { what: string; actor: string | null; at_ms: number }[];
}

/** web W93: a saved source's scan schedule: a start date and time in a time zone, then once or
 *  every N hours, days, weeks (on chosen days, 0 Monday ... 6 Sunday) or months. set_ms is when it
 *  was saved (the server's). */
export interface ScanScheduleSpec {
  start: string; repeat: "once" | "hours" | "days" | "weeks" | "months"; every: number;
  days: number[] | null; tz: string; set_ms?: number;
}

/** web W22: a scheduled source as the Scans and Sources pages show it (read-only). */
export interface SourceView {
  id: string; name: string; kind: string; created_ms: number;
  status: "ok" | "partial" | "failing" | "never_run";
  latest_run: { status: string; error_code: string | null; started_ms: number;
                finished_ms: number | null; kind: string | null } | null;
  /** Most recent explicit Test Connection probe, with no credentials or error payload. */
  latest_test: { ok: boolean; created_ms: number } | null;
  /** Finish time of the most recent fully completed scan; partial and failed runs do not advance it. */
  last_completed_ms: number | null;
  schedule: { interval_minutes: number | null; hint: string | null; watch: boolean;
              full_rescan_every: number | null;
              /** web W93: a saved source's dated schedule */
              at: ScanScheduleSpec | null };
  next_run_ms: number | null; assets_scanned: number; values: number;
  top_category: OverviewCategory | null; risk: Risk | null; packs: string[];
  /** gap T59: a folder chosen in this app (Scan Now applies), and whether a scan is asked for. */
  folder_source: boolean; scan_requested: boolean;
  /** web W24: added in this app, of any kind (Scan Now and Edit apply). */
  saved_source: boolean;
  /** web W23: defined in a job file (read-only); Scan Now only while its scheduler runs. */
  job_file: boolean; scheduler_running: boolean;
  /** web W23: a saved source's schedule switch; null for a job file's (the file's). */
  schedule_on: boolean | null;
}

/** web W113: one Scan Now's choices (jobs.ScanOptions): only these objects, read even when
 *  unchanged, attached files on or off, only these data types. Left out: the source's own. */
export interface ScanChoices {
  objects?: string[]; full_read?: boolean; files?: boolean; data_types?: string[];
}
/** web W113: what a scan of a source may choose from (masked names; rows for a table read before). */
export interface ScanObjects {
  objects: { name: string; object_type: string; rows: number | null }[]; total: number;
  choosable: boolean; reason: "mail" | "too_many" | null;
}

/** web W24: one field of a connector's form, as GET /v1/source-forms describes it. */
export interface SourceFormField {
  name: string; label: string; type: "text" | "number" | "select" | "list" | "bool" | "secret";
  options: string[] | null; required: boolean; default: unknown; hint: string;
  /** Says where the credentials go: changing it needs them entered again. */
  bound: boolean; host: boolean; multiline: boolean;
  /** web W43a: a choice's options in words (the values stay as they are). */
  option_labels?: Record<string, string>;
  /** web W43a: shown under the sign-in method, with where to connect, or in What to Scan. */
  section?: "auth" | "connection" | "scan";
  /** web W43c: a secret a sign-in gives (a refresh token), never typed. */
  obtained?: boolean;
}
/** web W43a: one way a connector signs in: its fields and secrets, and what to set up first. */
export interface SourceAuthMethod {
  id: string; label: string; fields: string[]; credentials: string[]; setup: string[];
  /** web W43c: a person signs in with this provider, asking for these scopes. */
  sign_in?: string | null; scopes?: string[];
}
/** web W43c: a sign-in begun in the panel, and how it ended. */
export interface SignInStarted { state: string; authorize_url: string }
export interface SignInStatus { done: boolean; ok?: boolean; username?: string | null; code?: string }
export interface SourceForm {
  kind: string; label: string; fields: SourceFormField[]; credentials: SourceFormField[];
  credentials_optional: boolean; methods: SourceAuthMethod[];
}
/** web W43b: what a secret may be named as instead of typed; null: not allowed. */
export interface SecretRefLimits { env_prefix: string | null; dir: string | null }
export interface SourceForms {
  kinds: SourceForm[]; key_configured: boolean; hosts_limited: boolean; secret_refs?: SecretRefLimits;
}
export interface SourceTestResult {
  ok: boolean; code: string | null; assets?: number; more?: boolean;
  /** SFTP: the server's host key and fingerprint, shown to confirm before it is pinned. */
  host_key?: string; fingerprint?: string;
}
export interface SavedSource {
  name: string; kind: string; settings: Record<string, unknown>; interval_minutes: number | null;
  /** web W93 */
  schedule: ScanScheduleSpec | null;
  created_by: string; created_ms: number; scan_requested: boolean;
  /** Write-only: whether they are set, by whom and when; never the values. */
  credentials: { set: boolean; set_by: string | null; set_ms: number | null };
}
export interface NewSavedSource {
  name: string; kind: string; settings: Record<string, unknown>;
  credentials: Record<string, string> | null; interval_minutes: number | null; scan_now: boolean;
  schedule: ScanScheduleSpec | null;  // web W93
}

/** gap T59: one folder on the scanning machine: its subfolders and supported files here. */
export interface FolderListing {
  path: string | null; parent: string | null; supported_files: number; truncated: boolean;
  folders: { name: string; path: string }[];
}

/** web W21: a generated report, without its content. */
export type ReportKind = "summary" | "inventory" | "record" | "risk";
export interface ReportMeta {
  id: string; kind: ReportKind; title: string; format: "csv" | "html"; rows: number; size_bytes: number;
  params: { kind: ReportKind; pack: string | null; scan_id: string | null; examples: boolean };
  created_by: string; created_ms: number;
}
export interface NewReport {
  kind: ReportKind; format: "csv" | "html"; pack?: string; scan_id?: string; examples: boolean;
}

/** web W28: redaction jobs across scans (upload items only; sources are never redacted in place). */
export interface RedactionOverview {
  totals: { redacted: number; awaiting: number; files_written: number; files_not_redacted: number };
  styles: { category: OverviewCategory; style: Style; items: number; by_style: { style: Style; items: number }[] }[];
  waiting: { category: OverviewCategory; count: number; packs: string[]; oldest_ms: number; scans: number;
             scan_id: string }[];
  jobs: { scan_id: string; scan_name: string; run_id: string; state: string; approved_by: string;
          approved_ms: number; finished_ms: number | null; items_redacted: number; files_total: number;
          files_done: number; files_written: number; files_not_redacted: number;
          reasons: { reason: string; files: number }[]; downloadable: boolean; files_state: string }[];
}

// --- web W63: the Data Inventory (GET /v1/inventory, /v1/inventory/sources/{name}) ------------
/** Risk of a row: the highest tier of the findings still standing, else column names only or
 *  none found. Never "low" for nothing found. */
export type InventoryRisk = "RESTRICTED" | "CONFIDENTIAL" | "column_names_only" | "none_found";
export type InventoryCoverageClass = "failed" | "partial" | "metadata_only" | "sampled" | "complete";
export interface InventoryType {
  entity: string; name: string; category: string;
  count: number;  // web W115: standing findings of this type (0 when from column names)
  unverified: boolean;  // seen only in an earlier read; the latest read was incomplete
  from_column_names: boolean;  // suggested by a column name; never a detection
}
export interface InventoryCoverage {
  /** web W65: "none_listed" = scanned, but nothing in its latest listing: never read in full */
  worst: InventoryCoverageClass | "none_listed"; counts: Record<InventoryCoverageClass, number>;
  sample: { read: string; total: string } | null; not_fully_read: boolean;
}
export interface InventoryOwner { owner: string; set_by: string; set_ms: number }
export interface InventorySystem {
  name: string; source_id: string | null; kind: string;
  state: "scanned" | "not_scanned_yet" | "no_longer_scanned"; deleted_ms: number | null;
  run_state: "scanning" | "paused" | "stopped" | "failed" | null;
  run: { status: string | null; finished_ms: number | null; error_code: string | null } | null;
  risk: InventoryRisk | null; types: InventoryType[]; needs_action: number; regulations: string[];
  owner: InventoryOwner | null; coverage: InventoryCoverage | null; objects: number;
  newest_ms: number | null; oldest_ms: number | null;
  /** web W114: its family, the shape most of its objects have, and the sizes its connector
   *  recorded (null when none did: a table's size is never guessed), from `sized` objects */
  family: SourceFamily; shape: string | null; size_bytes: number | null; sized: number;
  /** web W119: the application an admin put it in, where it is hosted (an admin's value, else
   *  one its connector makes certain: hosting_derived) and where its data resides */
  application: { id: string; name: string; organization: string | null; department: string | null } | null;
  hosting: Hosting | null; hosting_derived: boolean; residency: string | null;
  /** web W130: its tables' columns (data elements), listed and read; null when it holds no table */
  elements: { tables: number; listed: number; read: number } | null;
  /** web W132: on a source's own page, its objects with findings needing action and with none */
  found?: FoundCounts | null;
}
/** web W119: where a source is hosted (store.HOSTINGS) */
export type Hosting = "on_prem" | "cloud" | "this_computer";
/** web W119: a group of sources an admin names, with the organization and department it serves */
export interface Application {
  id: string; name: string; organization: string | null; department: string | null; owner: string | null;
  sources: number;
}
export interface ApplicationBody {
  name: string; organization: string | null; department: string | null; owner: string | null;
}
export interface SourceContext { application_id: string | null; hosting: Hosting | null; residency: string | null }
export interface InventoryGroups {
  by: string; overlap: boolean; items: { id: string; count: number; systems?: string[] }[];
}
/** web W65: the Detection page's totals, scanned systems only; counts, never a value. */
export interface InventoryEstate {
  systems_scanned: number; high_risk: number; not_fully_read: number; objects: number;
  coverage: Record<InventoryCoverageClass, number>; none_listed: number;
  types: { entity: string; name: string; category: string; systems: number;
           column_name_systems: number }[];
}
export interface InventoryPage {
  counts: { systems: number; high_risk: number; not_fully_read: number };
  estate: InventoryEstate;
  systems: InventorySystem[]; groups: InventoryGroups | null;
  range: { newest_ms: number | null; oldest_ms: number | null };
  types_present: { entity: string; name: string }[];
}
export interface InventoryObject {
  key: string; name: string; object_type: string; shape: string; risk: InventoryRisk;
  types: InventoryType[]; needs_action: number; regulations: string[]; coverage: InventoryCoverage;
  newest_ms: number | null; oldest_ms: number | null; messages: number | null;
  size_bytes: number | null; records: number | null;  // web W114: as the connector recorded them
  last_run: string | null;  // web W131: the run of its newest read
  elements: { listed: number; read: number } | null;  // web W132: a table's columns, else null
  sap_read: SapReadDetails | null;
}
export interface SapReadDetails {
  product: string; contract_version?: string; mode?: string; bounded?: boolean; resumable?: boolean;
  resume_key_required?: boolean;
  resume_strategy?: string; consistent_snapshot?: boolean; partitioning?: string;
  checkpoint_available?: boolean;
  consistency?: "best_effort" | "consistent"; record_identity_available?: boolean;
  records_without_identity?: number;
}
/** web W121: one data object's elements (a column or field path and data type; a file's data
 *  types), how each is confirmed and its tag from the policy file; never a value */
export type ElementConfirmed = "check" | "reviewer";
export type ElementDecision = "confirmed" | "rejected";
export interface ElementRow {
  path: string; entity: string; name: string; category: OverviewCategory; values: number;
  unverified: boolean; confirmed: ElementConfirmed | null; tag: string | null;
  review: { decision: ElementDecision; reason: string | null; by: string; at_ms: number } | null;
  new_since_rejected: boolean;
}
export interface ElementPolicy { status: "not_set" | "set" | "error"; code?: string }
export interface ObjectElements {
  object: { key: string; name: string; object_type: string; shape: string };
  source: { name: string; kind: string; policy_source_type: string };
  figures: { detected: number; identified: number; confirmed: number; confirmed_by_check: number;
             confirmed_by_reviewer: number; rejected: number; tagged: number | null };
  policy: ElementPolicy; elements: ElementRow[];
}
export interface ElementReviewBody {
  object: string; path: string; entity: string; decision: ElementDecision | "none"; reason?: string;
}
/** web W115: an object's discovery status (inventory.STATUSES) */
export type InventoryStatus = "discovered" | "partly_read" | "failed";
/** web W114: the Data Objects tab, every object of the scanned systems; web W115: with the
 *  page's findings */
export interface InventoryAnyObject {
  system: string; source_id: string; kind: string; key: string; name: string; object_type: string;
  shape: string; size_bytes: number | null; records: number | null; coverage: InventoryCoverage;
  newest_ms: number | null; messages: number | null; last_run: string | null;  // web W131
  risk: InventoryRisk; types: InventoryType[]; needs_action: number; sap_read: SapReadDetails | null;
}
export interface InventoryObjectsPage {
  objects: InventoryAnyObject[]; total: number; offset: number; page: number;
  statuses: Record<InventoryStatus, number>;  // web W115: under every filter but the status
}
/** web W114: the uploaded files, a place of their own; findings are items (web K15) */
export type UploadCoverage = "scanned" | "partial" | "not_scanned" | "failed";
export interface InventoryUploadFile {
  file_id: string; scan_id: string; scan_name: string; name: string; shape: string;
  size_bytes: number; coverage: UploadCoverage; findings: number | null; scanned_ms: number | null;
  /** web W132: its items by data type, most first */
  types: { entity: string; name: string; category: OverviewCategory; count: number }[];
}
/** web W132: objects with findings needing action ("yes") and with none ("no") */
export type FoundCounts = Record<"yes" | "no", number>;
export interface InventoryUploadsPage {
  summary: { files: number; scans: number; size_bytes: number; findings: number; shape: string | null;
             coverage: Record<UploadCoverage, number>;
             by_category: Partial<Record<OverviewCategory, number>>; found: FoundCounts };  // web W132
  found_counts: FoundCounts; searched: number;  // web W132: under the search (found or none: scanned files)
  files: InventoryUploadFile[]; total: number; offset: number; page: number;
}
export interface InventorySystemPage {
  system: InventorySystem; objects: InventoryObject[]; total: number; offset: number; page: number;
  groups: InventoryGroups | null;
  statuses: Record<InventoryStatus, number>;  // web W115
  found_counts: FoundCounts;  // web W132: under every filter but found
  extensions: { extension: string; count: number }[];  // web W132: the source's files by extension
}
export interface InventoryQuery {
  type?: string[]; kind?: string; shape?: string; object_type?: string; regulation?: string;
  q?: string; high_risk?: boolean; not_fully_read?: boolean; group?: string; value?: string;
  offset?: number;
  limit?: number;  // web W114: rows per page
  tab?: "objects" | "applications";  // web W114, W119: the list's tab (the page's own; the API ignores it)
  status?: InventoryStatus;  // web W115: one discovery status
  system?: string;  // web W115: the Data Objects tab's source
  family?: string; health?: string;  // web W115: the Data Sources tab's own filters (the page's)
  view?: "ownership" | "all";  // web W115: the Data Sources tab's columns (the page's)
  /** web W119: an application id or "none", an organization, a department, a hosting or "not_set" */
  application?: string; organization?: string; department?: string; hosting?: Hosting | "not_set";
  /** web W130: the Data Sources tab's order (the page's): a column and its direction */
  sort?: SourceSort; dir?: "asc" | "desc";
  /** web W132: a source's objects with findings found or none, of a category, of an extension */
  found?: "yes" | "no"; category?: OverviewCategory; ext?: string;
}
export type SourceSort = "confidential" | "coverage" | "elements";

/** gap T74: Detection Preview before the scan: one file's first place as shapes, each
 *  candidate with the levels that keep it (the browser narrows to the person's choices). */
export interface DetectionCandidate {
  segment_id: string; start: number; end: number; entity: string; type_name: string; category: string;
  source: "rules" | "model"; score: number | null; validation: string; review: boolean;
  kept: { strict: boolean; balanced: boolean; broad: boolean };
  /** web W97: its boxes on the page (fractions); empty when not drawn there. */
  rects: PageRect[];
}
export interface DetectionPreview {
  file_id: string; name: string; place: string | null; more_places: boolean; read_from_image: boolean;
  /** web W103: the parts a person can pick (pages, sheets...), and which this is */
  places: string[]; place_index: number;
  /** `original`: web W97, a text format's original, only when a reviewer asked. */
  sections: { segment_id: string; where: string; text: string; original?: string }[];
  candidates: DetectionCandidate[];
  /** web W97: a PDF's or image's first page as a picture (base64 JPEG), values painted out unless asked. */
  page: { page: number; pages: number | null; method: string | null; before: string | null;
          unavailable_reason: string | null } | null;
  unavailable_reason: string | null;
}
