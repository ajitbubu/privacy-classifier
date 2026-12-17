# Privacy Classifier

## Purpose
Local-first document PII discovery and candidate regulatory classification.
This is not a compliance certification or anonymization service.

## Current architecture
How detection works end to end (rules vs model, merge, resolution, policy, redaction):
docs/pii-detection.md. Keep it current when detectors, labels, merge, resolution or writers change.

Two products share one detection core:
- Upload scan + redaction: web UI -> API -> encrypted storage -> worker
  (scan, review, approve, redact, verify).
- Scheduled source scanning: CLI jobs -> connectors -> store -> alerts/reports.

Runtime (scripts/start-local, all on 127.0.0.1):
web/ (React + Vite) -> Vite proxy -> api.py (people sign in: session cookie;
PII_UI_API_KEY makes the proxy add one person's key instead, single-user only)
-> store.py + storage.py <- worker.py (one scan at a time; parsing in an
isolated child process).

### Package layout (gap T35)
src/pii_app/ keeps cli.py, worker.py, pipeline.py, schema.py, settings.py and providers.py at the
top; the rest is in extract/, detectors/, resolution/, policy/, audit/, transform/, api/ (routes.py;
`pii_app.api:app`), store/, jobs/, connectors/ and train/ (engine spec §3.1).

### Detection core (src/pii_app/)
- extract/archive.py (web W19): ZIP members, one document per member at zip/<n>/... (names only
  on scan_files.members rows), K4 limits (5,000 members, 2 GiB, 250:1, 2 levels); scan only
- extract/formats.py (web W18): PPTX (its masters' and layouts' own text too, web W128), HTML, RTF and XLS readers, the SVG reader (web W123: the
  drawing's words through defusedxml, no DTD; pictures counted as not scanned), and check_signature
  (a file's first bytes must match its extension, PRD U3); scan only
- extract/core.py: bytes -> canonical document segments (TXT/MD/LOG/CSV/PDF/DOCX/XLSX/
  images + OCR); streaming extraction in batches for large files; a PDF's filled-in form
  values are their own segment per page (pdf/page/N/form, "Label: value"; web W31)
- extract/structured.py: JSON/JSONL/YAML/XML/EML -> "key: value" segments with
  path-pattern field spans (customers/*/email); Parquet (`columnar` extra: pyarrow), Avro
  (`columnar`: fastavro; blocks are measured before decoding) and Outlook MSG (`msg` extra: olefile; extract-msg is GPL, not used)
- extract/mainframe.py: EBCDIC records decoded with a COBOL copybook (a folder job's
  `copybooks:`; record_format fixed, rdw (RECFM=V) or bdw (RECFM=VB)); PIC X/9, S, V,
  COMP-3, binary, OCCURS; REDEFINES (every layout that decodes is scanned) and one OCCURS
  DEPENDING ON table at the record's end (rdw/bdw only); files over 10 MB read record by record
- extract/core.py reads HEIC/HEIF photos through pi-heif (`heic` extra; web W108); their redacted
  copy is a JPEG named for it (redact_image.WRITTEN_AS, copy_name; web W110)
- extract/doc.py (web W126; `doc` extra: olefile): Word 97-2003 text through the FIB and piece table,
  every story by paragraph (doc/<story>/<n>); pictures counted as not read; Word 6/95 and encrypted
  files refused; RTF named .doc read as RTF; scan only
- extract/ppt.py (web W127; `ppt` extra: olefile): PowerPoint 97-2003 text of live slides only (Current
  User -> edits' persist directories), deck order, notes, comments, footers; pictures counted as not read;
  pre-97 and encrypted decks refused; PP97_DUALSTORAGE read; scan only; checked against Apache
  POI's 147 test decks; masters' own text read once each (web W128, as in .pptx)
- extract/dicom.py (web W125; `dicom` extra: pydicom): DICOM header text elements as "Keyword: value"
  lines and burned-in text read with OCR from uncompressed frames; pixels not read are recorded; scan only
- extract/pictures.py (web W124): pictures inside DOCX and PPTX (word/media, ppt/media) read with OCR,
  one segment each (<kind>/media/<n>), those not read listed with why; the DOCX copy removes every picture
- extract/ocr.py: OCR engines (Tesseract default; PaddleOCR via PII_OCR_ENGINE=paddle, local models only);
  an image under 1000 px is read gray and 2x, the text and redaction's word boxes alike (gap T107)
- detectors/detect.py: RuleDetector + the model adapter (GLiNER2Detector, the only model); the adapter
  joins a street and the city/region/postcode after it into one ADDRESS, asks for a plain
  `date` label, drops a criminal record's leading article (gap T68), and keeps one finding per span
  and entity
- detectors/model_labels.py: GLiNER2 label configuration (PII_GLINER2_LABELS_PATH): entity and score
  cut-offs per label; a score in the review band is reported for review, not dropped
- resolution/resolve.py: settles GLiNER2 findings in the review band, locally: context keywords,
  repetition in the document, the column prior (resolution/columns.py: a scheduled SQL table's
  column classifier, Pipeline.scan_table), the verifier when configured, an external adjudicator
  slot (gap T49: interface only, PII_EXTERNAL_ADJUDICATOR off by default, none ships), then a policy
  (RESTRICTED accepted, the rest stay for review); the outcome is the validation code;
  bump RESOLUTION_VERSION on any rule change
- detectors/merge.py: merge step: where a model finding overlaps another of the same entity, one is
  kept (evidence, then the longer span, then a rule over the model); a model finding of
  another entity goes only on the exact span of a rule finding with evidence that the scan
  keeps, and only if it adds no policy trait or tier; bump MERGE_VERSION on any rule change
- train/datagen.py: synthetic training data for the model (`privacy-scan datagen`): JSONL
  with exact spans and hard negatives; shares nothing with data/gold or data/benign and never writes there
- verifier.py, train/verifier.py: the local verifier for review-band model findings
  (`privacy-scan train-verifier`, a deberta-v3-small classifier; scan with PII_VERIFIER_PATH,
  local files only, needs a model); train/export_reviews.py: `privacy-scan export-reviews`,
  reviewer Redact (real) and false-positive marks (not) on unsure findings as verifier
  examples, read from the source at export time, an object read in parts a part at a time
  (gap T138) (writes values: new file, 0600)
- train/finetune.py: LoRA fine-tuning with gliner2's own trainer (`privacy-scan train --config`):
  writes an adapter and artifact.json; refuses evaluation data; scan with it via
  PII_MODEL_ADAPTER_PATH (the detector name carries the adapter's hash)
- detectors/identifiers.py: country ID checks (CHECKS) and the pack loader; the rules are YAML
  packs in detectors/packs/, one per country (format, nearby label in English and the local
  language, check name; gap T85), loaded at import, a broken pack fails loudly; labels also in
  Hindi (India), French (Canada), Malay and Thai
- detectors/sensitive.py: special/sensitive-category keyword detector (review-only)
- detectors/dictionary.py: user-defined YAML dictionary (PII_DICTIONARY_PATH), and the custom
  data types people add in the UI (/v1/custom-types; a scan copies the definitions
  it uses into its configuration)
- settings.py: environment-based configuration (PII_NER_PROVIDER, PII_MODEL_PATH, PII_DEVICE auto|cpu|cuda, ...)
- providers.py: provider factory — the single model- and OCR-selection point
- detectors/model_manifest.py: SHA-256 manifest of a model directory; with PII_MODEL_MANIFEST
  set, a directory that differs is never loaded (`privacy-scan model manifest|verify`)
- pipeline.py: orchestration; scan_document() is the single detection loop
  for uploads and scheduled runs (span validation, dedup, classify, fingerprint)
- policy/policy.py: entity -> traits -> candidate mappings and internal labels
- policy/reviews.py: policy versions locked to their content's SHA-256, and legal review sign-offs
  per version and framework (gap T70; none recorded yet); `privacy-scan policy status`
- policy/catalog.py: UI data-type catalog and regulation packs derived from policy
- policy/engine.py: the policy file (first-match rules: data type, category, risk tier,
  source type, jurisdiction -> action; default_action) for SQL copies and folder redaction;
  `privacy-scan policy check`; config/policy.example.yaml
- audit/normalize.py: per-entity value normalization before fingerprinting
  (bump NORMALIZATION_VERSION on any rule change)
- audit/keys.py: HMAC key ring (fingerprints, finding identity) and named API keys, each
  with an optional role (viewer < reviewer < admin; api.py holds the one route table);
  the pseudonym key (its own file, never the key ring)
- schema.py: public contracts

### Upload scan + redaction
- api/routes.py: authenticated REST interface (/v1/upload-scans/*, /v1/catalog,
  /v1/limits, /v1/health); per-file and per-upload size limits
  Callers are an X-API-Key header or a browser session (/v1/session: HttpOnly
  cookie plus a per-session CSRF value on every write).
  Saved policies (/v1/policies): named starting points for Configure Detection.
- store/storage.py: encrypted at-rest storage (AES-GCM-HKDF streaming AEAD);
  plaintext never touches disk. A file over 8 MiB arrives in pieces (web W20: /uploads,
  UploadAppender seals whole blocks as they come; resumable for an hour, migration 0030)
  Parser children get an ObjectAccess (one object's subkey), never the master key.
- server.py: production entry point (`uvicorn pii_app.server:create_app --factory`): the API
  and the built UI (PII_UI_DIR) on one origin, Host must be in PII_UI_HOSTS, /api has the
  Vite proxy's browser checks (web/src/proxyGuard.cases.json runs against both); only https
  (HSTS; PII_UI_ALLOW_HTTP=1 for a local trial); CSP runs only the app's own scripts, no
  framing (scripts/check-bundle.mjs refuses inline script); TLS ends at a proxy in front
  (deploy/proxy/) or in uvicorn (docs/plans/2026-11-17-tls-ui-serving-plan.md;
  docs/runbooks/upload-server.md)
- worker.py: `python -m pii_app.worker`; claims queued scans under a lease,
  honours pause/stop, then runs queued redactions and the retention sweep; when neither had
  work, one requested or due saved source (jobs/saved.py; gap T59, web W24)
- jobs/folders.py: folders on the scanning machine chosen in the web UI (gap T59): the
  admin-only folder picker (GET /v1/folders: subfolder names and supported-file counts, no
  links, PII_SCAN_ROOTS narrows it) and folder sources (/v1/folder-sources, store table
  folder_sources) read in place by the worker with jobs.run_job, uploads first
- jobs/oauth.py: signing in to a source in the browser (web W43c): authorization code with PKCE,
  state single-use, one person's, ten minutes; the app's /oauth/callback page (not /api: the proxy
  guard refuses cross-site) posts the code; the refresh token is swapped in on save ("grant:<state>"),
  never sent to the browser; Salesforce, Microsoft (SharePoint Online, OneDrive, Microsoft 365 Mail:
  web W44) and Google (Drive)
- jobs/saved.py: sources of every kind added in the web UI with their credentials (web W24):
  one pydantic form per kind (/v1/source-forms), database URLs built on the server,
  credentials AES-GCM under PII_SOURCE_KEY_FILE (their own key) bound to the source's name
  and kind, write-only, decrypted only into memory (connectors/base.secrets_in_memory); a
  change of where they go needs them again; PII_SOURCE_HOSTS limits hosts (IP ranges as CIDR,
  name patterns for names only; settings.source_hosts, saved.host_allowed); Test Connection
  (jobs.probe_source, SFTP host keys confirmed, never trusted on first use); each kind's sign-in
  methods (saved.METHODS, web W43a: the panel is built around them; settings `auth_method`);
  SavedScans runs them in the worker; store table folder_sources (migration 0023) and source_events;
  a Scan Now may carry choices for that scan only (web W113: jobs.ScanOptions, request_options, migration
  0035): objects not chosen keep their last read, other data types' findings are carried forward
- extract/isolation.py: child process with time/memory limits for untrusted parsing
- transform/results.py: results totals (detected = redacted + not redacted + awaiting)
  A finding that needs review starts as Keep (store._resolve, provenance
  default:needs_review); Preview marks it and offers Redact; results say kept_needs_review
- transform/preview.py: masked previews, computed on request, never stored
- transform/document.py: a file's text with its detections for the detection viewer (web W33):
  shapes by default; the original only for a reviewer who asks, recorded as `original_viewed`;
  with the redaction job's style, what the copy writes for each detection (web W34)
- transform/redaction_service.py: approve (refused if anything changed since preview)
  and run redaction; each output is re-scanned and verified
- transform/redact.py: per-format writers (WRITERS is the source for /v1/limits); four styles
  with per-scan StyleOptions (web/src/styleSamples.ts mirrors mask() exactly), plus
  generalize, and hash and pseudonymize (HMAC with the key in PII_PSEUDONYM_KEY_FILE;
  /v1/limits lists them only when it is set; pseudonymous, not anonymous)
- transform/redact_image.py: PNG/JPEG/TIFF/BMP/GIF/WEBP writer (HEIC/HEIF written as JPEG, web W110; BMP, GIF, WEBP
  web W122): black boxes over OCR word boxes, checked on
  the saved pixels (Tesseract only); the text read again must match the keyed hash the
  scan recorded (scan_files.segment_digests), or the file is refused
- transform/redact_pdf.py: PDF writer: boxes placed from PDFium character boxes that must match
  the scan's text (scanning unchanged). Pages stay vector (gap T71): the text objects holding a
  redacted character are removed and their area becomes an image patch with the box; whole-page
  images only for rotated pages, Form XObjects or /ActualText. The kept words of a patched line,
  and image pages' text, are an invisible layer (gap T69: Type 3 fonts, empty glyphs, ToUnicode).
  Pages keep an allowlist of keys; each page's text is checked on the saved bytes. Boxes are padded
  on every side. Kept text under a box refuses the copy, but `_` `.` `-` alone on the box's line
  judged across the way the characters run (a form's fill-in line), and, only where the text reads
  upright in the picture, a mark with no letter, digit or combining mark on the box's line, past
  the value's characters (gap T147); each check that refuses a copy names itself with a fixed detail code
  (redaction_files.reason_detail, migration 0054; gap T146)
- transform/vault.py: the tokenize vault (PII_VAULT_KEY_FILE, PII_VAULT_URL,
  PII_VAULT_RETENTION_DAYS, all or none): encrypted values behind `[TYPE tok_...]`;
  POST /v1/detokenize needs the `detokenize` key permission (no role implies it), audited
  and rate limited (docs/runbooks/vault.md)
- store/retention.py: "Delete Scan Files Now" and the retention sweep (PII_RETENTION_DAYS)

### Scheduled source scanning
- cli.py: `privacy-scan` (migrate | run --job | serve --job ... | report --job |
  runs --job | sources test --job | sources discover --parent)
- jobs/jobs.py: job file schema and runner (lease, heartbeat, skip unchanged assets,
  one fenced transaction per asset); a file past MAX_BYTES of a streamed type is read and
  committed in parts (jobs/files.py FileParts, gap T116): a local file in place, a remote one
  (a connector's stream(ref)) through extract/spool.py, AES-GCM under a key held only in memory
  (under PII_SPOOL_DIR when set: deploy/compose.yaml puts it on the store's disk; a spool that
  cannot be written fails the file as spool_unavailable)
  A read in parts that stopped part way is read again by the next run (gap T143).
  A file read in parts keeps the creation date it records for the doc_created clock (gap T137).
  Every full run records its baseline (gap T120: keyed scope digest, settings, cutoff, consistency
  method: versioned_object S3, baseline_plus_changes with `changes: delta`, else best_effort)
- jobs/scheduler.py: runs many jobs in one process so the model loads once; for jobs
  with `watch: true`, also runs "changes" runs between full runs; due jobs (and the worker's due saved
  sources) go by data class hot, warm, cold, then the risk tier found, then most overdue, and an
  `archive` source only when asked (gap T112: job `data_class:`, folder_sources.data_class, migration 0038); records its jobs' sources
  and schedules (job_sources, migration 0031) for the Sources page, and runs one at once on a
  Scan Now from the web UI (web W23)
- jobs/watch.py: which files changed, from OS file events (optional `watch` extra)
- connectors/: source connectors; locators are masked before storage
  - fs.py: local dir or SMB/NFS mount; no symlinks
  - sql.py: one asset per table; sampled (newest + random rows; on PostgreSQL a table over
    EXACT_COUNT_LIMIT is estimated from the catalogue and sampled with TABLESAMPLE; on MySQL
    and MariaDB from information_schema, with a RAND() filter) | full (a table past MAX_CELLS with a
    primary or unique NOT NULL key read in key ranges, sql.TableParts, each part committed on its own
    and the coverage reading:k/n until the last; parts of PART_CELLS, 100k cells; labels from a
    sample; gap T115) |
    metadata_only (column names only, tier NAME_BASED_CANDIDATE, never findings);
    read-only connection, URL from a secret file, binary columns skipped (and columns whose
    values are bytes: spatial types); with job `max_replica_lag_seconds` a replica read only while
    within it, each table and part waiting up to 60 s (gap T142); MySQL and MariaDB through PyMySQL
    (`mysql` extra; gap T57);
    Oracle through python-oracledb thin (`oracle` extra; gap T61): sql.oracle_dsn builds the
    descriptor (SQLAlchemy drops protocol=tcps), each transaction SET TRANSACTION READ ONLY;
    SQL Server through pymssql (`mssql` extra; gap T62): encrypt=verify by default, via a private
    FreeTDS config (sql.tds_section), and no commit ever (no read-only session);
    SAP HANA through sqlalchemy-hana + hdbcli (`hana` extra, hdbcli under SAP's developer licence;
    gap T104): sql.hana_args, encrypt + certificate check by default, each transaction SET
    TRANSACTION READ ONLY, M_TABLES estimate, TABLESAMPLE on column tables only
    schema drift (columns added/dropped, a column's new entities) alerts via jobs.py
  - db2i.py (`ibmi` extra; gap T53): DB2 for i (IBM i) tables through JTOpen, the open-source
    JDBC driver, via JPype1; same output as sql.py (sql.rows_result); read-only, TLS by
    default; the image adds Java and the pinned jar only with EXTRAS ibmi
  - sap_rfc.py (gap T105): SAP ECC / S/4 ABAP tables through RFC_READ_TABLE at the SOAP-RFC service
    (/sap/bc/soap/rfc, https, Basic with an RFC user, sap-client); fields from DDIF_FIELDINFO_GET
    (raw skipped and counted, strings and too-wide fields skipped); chunks of at most 512 characters,
    each with the key, no delimiter (sliced by OFFSET/LENGTH), joined by key, never position; rows
    changing between calls dropped and counted; sampled (ROWCOUNT, coverage N/N+) | full (ROWSKIPS
    pages; max_rows or the cell limit ends it partial with its pages kept, sap R14) | metadata_only; faults by RFC exception name, their text never kept; defusedxml, no DTD;
    not yet run on a real system
  - mongodb.py (`mongodb` extra, pymongo; gap T56): one asset per collection (not system
    databases, system.* or views); sampled ($sample) | full (past MAX_BYTES read in `_id` ranges of
    1 MiB, CollectionParts, each part committed; mixed `_id` types refused; gap T115) | metadata_only (field paths);
    each document a JSON line through the JSONL extraction (field paths, never an id);
    binary values left out; URL from a secret file; no drift alerts or retention by field
  - logs.py (gap T144): a folder of log files (job kind `logs`, job file only), each read from its
    last offset (identity, offset and keyed digests of its first bytes and the bytes before the
    offset, committed with its findings; earlier findings carried forward); rotated, truncated or
    replaced files read again from the start; rotated names and gzip archives; a half-written line
    waits (partial:log_line_incomplete, complete); not in ledger runs; `files: live | rotated`
    makes live traffic and the backfill two jobs, each its own lease (gap T145)
  - s3.py (`s3` extra): S3 and S3-compatible stores; etag skip; JSON key file or the
    default credential chain; a large object streamed in one GET, If-Match its ETag (gap T116);
    a plain read If-Match its listed ETag too (gap T120)
  - sftp.py (`sftp` extra): host key pinned by a known_hosts secret; no symlinks; a large
    file streamed with read's checks (gap T116)
  - sharepoint.py: Microsoft Graph, client credentials; Retry-After on 429/503; the
    download redirect is followed without the token; a large file streamed (gap T116); needs
    internet (no air gap); with job `changes: delta` (opt-in, changes_every_minutes; gap T117
    S9c) changes runs from Graph's drive delta between full runs: the checkpoint (delta link,
    folder ids with keyed name digests, never names; change_checkpoints, migration 0043) taken
    by a full run, deletes marked removed at once (assets.removed_run_id), a changes run that ends
    changes_partial keeps the checkpoint where it was, an expired link waits
    for the next full run (M365 mail too, gap T117 S9c2; Google Drive, S9c3); `privacy-scan run --changes` runs one
  - onedrive.py (gap T60): one user's OneDrive for Business, sharepoint.py's reading with the
    drive at /users/{user}/drive (Files.Read.All); error codes onedrive_*
  - spserver.py (gap T64): SharePoint Server (on-premises) through its REST API, NTLM with a
    service account (`spserver` extra: requests-ntlm), https only, certificate checked (tls_ca);
    no redirect followed, no environment proxy/.netrc; a large file streamed (gap T116); error
    codes spserver_*
  - m365mail.py (gap T63): the listed mailboxes only, via Graph Mail.Read (an application
    access policy narrows the app); each message whole as MIME, scanned as an .eml (bodies and
    attachments by type); change key skips; error codes m365mail_*; with `changes: delta` listed
    through Graph's folder and message delta feeds, changes runs between full runs (gap T117 S9c2;
    checkpoint links with the mailbox as a placeholder, a deleted folder's messages gone)
  - salesforce.py (gap T54): records through the REST API, Connected App client credentials;
    one asset per object read as a table (sql.rows_result); sampled = newest by
    LastModifiedDate + oldest by CreatedDate (SOQL has no random order); the token only to
    the login host; needs internet (no air gap). With `files: true`, Files (the latest
    ContentVersion) as documents, skipped when unchanged (T54b; jobs.reads_rows decides per asset);
    a large File streamed (gap T135)
  - hubspot.py (gap T97): CRM records through the CRM v3 API, a private app's access token (to
    api_url under /crm/v3/ only); one asset per object type (standard + custom) read as a table
    (sql.rows_result); objects without a scope not listed, none readable is hubspot_forbidden;
    sampled = search, newest by last modified + oldest by created; full = ids listed, then batch
    read; needs internet (no air gap)
  - outreach.py (gap T98): records through the REST API v2 as the person who signed in (OAuth
    code + PKCE, provider "outreach" in jobs/oauth.py); each refresh rotates the refresh token,
    kept with the saved source (a job file's mounted token works once); the callback URL kept in
    the settings (the panel sends its own); one asset per resource read as a table; links.next
    only on api_url/api/v2/; columns = the first record's attributes; a ledger run's workers share
    one token, refreshed one at a time under a store lock (connectors/tokens.py, jobs/credentials.py,
    run_credentials sealed under the ledger key, migration 0042; gap T117 S9b)
  - slack.py (gap T99): the channels the customer's internal app was added to (bot token; never
    joins, never DMs; channels it is not in counted); one JSONL document per channel per month
    (message text only, threads after their parent, a count line first); closed months skipped
    after one read, the open month every run; shared files as files (files_url host only; a large
    one streamed, gap T135);
    locators carry channel ids, never names; engine spec §1.2 changed for it
  - highspot.py (gap T100): the downloadable files of the spots the API user may view; no public
    API reference, so built to a working open-source client's shapes (HTTP Basic key/secret on the
    instance's *.highspot.com API host, "collection" lists by start/limit); links, undownloadable
    and unreadable types counted; date_updated change token; storage redirect followed without
    the credentials; an unknown answer shape is highspot_list_failed; not yet run on a real instance
  - firebase.py (gap T101): one project's Firestore (each collection id read as a collection group,
    subcollection ids found under the first documents; JSON lines as MongoDB, references and bytes
    left out), Authentication users (accounts:batchGet; password hashes and salts never kept),
    Storage files (md5 change token; <project>.firebasestorage.app then .appspot.com; a large one streamed,
    only the generation listed, gap T136) and Realtime
    Database top-level keys; a service account's JWT (gdrive.signed_assertion) with the chosen
    parts' scopes, viewer roles; a part not set up counted; not yet run on a real project
  - odata.py (gap T102, T103): the OData v2 and v4 JSON reader both SAP connectors share: the service
    document's entity sets, $top/$skip pages or __next / V4 nextLink (only under the service root, else
    next_link_unexpected), $count; rows through sql.rows_result, columns from the first record
    (no __metadata, no navigation), complex values as JSON text, /Date(ms)/ as ISO text; EDMX
    keys order the read and give keyed record identities; a full read past one read's limit is
    ODataParts (sap R6), its server cursor sealed under PII_LEDGER_KEY_FILE and resumed, a $skip
    offset never kept (a read on $skip pages restarts, and so does a resumed read whose $top window
    ends where more rows may follow; sap R9, the user 2026-12-07), the cursor bound to the root and the
    tenant (sap_client, company_id); without $metadata a metadata_only read keeps the earlier columns
  - s4hana.py (gap T102): S/4HANA's OData v2 or v4 APIs (`odata_version`, v2 default; default
    API_BUSINESS_PARTNER); one asset per
    entity set of each service; Basic or OAuth 2.0 client credentials (exactly one), sap-client;
    services missing or refused counted; not yet run on a real system
  - sap_contract.py (sap R4, R19): each SAP adapter's SapCapabilities (modes, bounded and
    resumable reads, snapshot, partitioning, resume strategy, contract version); the runner checks
    the mode against it and records the read plan; partition.py: the provider contract for
    snapshot-consistent partition reads (no SAP adapter declares one; docs/specs/sap-connector-spec.md)
  - successfactors.py (gap T103): SuccessFactors OData v2 (<api_url>/odata/v2, api_url on SAP's
    SuccessFactors hosts); one asset per entity (User, PerPerson, PerEmail...), one unreadable
    counted; OAuth 2.0 SAML bearer (assertion signed here, RSA-SHA256, exclusive canonical bytes
    written directly; the key never sent, /oauth/idp never used) or Basic; not yet run on a real
    instance
  - gdrive.py (gap T55): Google Drive files via the Drive API v3; a service account's JWT
    signed here (RS256, drive.readonly; optional delegated `subject`); a folder or shared
    drive, subfolders included; Docs/Sheets/Slides exported to DOCX/XLSX/PDF, other Google
    types and shortcuts skipped; md5/version change token; a large file streamed, an export
    never (gap T116); needs internet (no air gap); with `changes: delta` changes runs from
    Drive's changes feed (gap T117 S9c3: the start page token and a folder map of ids and keyed
    name digests; each folder whose files changed listed once for exact names)
  - http.py: the SaaS connectors' HTTPS client (https only, no redirects, 429/503 retried); a
    body short of its Content-Length refused; stream() a block at a time (gap T116)
  - budget.py (gap T117): a provider's Retry-After kept in the store for its scope (Graph: tenant
    and app; else the source), so no worker asks before then; waits up to 60 s slept, longer ones
    deferred, never slept (a plain run records the object throttled, a ledger task waits in the
    ledger, MAX_DEFERRALS); a job's opt-in requests_per_minute shared by every worker (store table
    provider_budgets, migration 0041; scopes as digests); jobs sharing a scope held to the strictest
    limit any declares (sap R8); http.py, spserver.py and HANA's query hook ask it
- transform/folder.py: `privacy-scan redact --source DIR --target DIR [--policy FILE]`: redacted
  copies of a folder's files (policy file, source type file; writer; re-scan) in a new or empty
  target outside the source; never in place; counts only
- transform/sql_copy.py: `privacy-scan transform --job`: a SQL job's tables copied to a separate
  target connection with found values transformed (the CSV writer and re-scan); replaces
  only tables the same job wrote (target registry table), never into a schema the source
  reads; `transform.after_each_run` runs it after each completed scheduled run
- policy/retention_policy.py: retention rules (job `retention_rules_ref`; clock mtime,
  doc_created (extract/properties.py: PDF, DOCX, XLSX) or column:<name>), evaluated for every asset on every run with the run's date; results are
  candidates for review, shown in the report; on a sampled table a rule keeps the entities
  earlier samples found (as the tier) and "no old row" is not_verified
- jobs/diff.py: finding status across runs (current | unverified | not_detected |
  asset_not_listed) and alert composition at send time, without suppressed findings
- audit/lookup.py: data-subject lookup (POST /v1/lookup): where a given value was found,
  in scheduled sources and, apart, in upload scans still holding their files, matched by its fingerprint; the value is never stored, logged or returned; sources
  not yet rescanned after a normalization change are named (awaiting_rescan)
- audit/person.py (web W112): one person by several identifiers (POST /v1/lookup/person), answered
  by place; a place's other data types listed apart; no stored profile, each identifier audited
- api/dashboard.py (web W111): the Overview's estate cards: sources by family (FAMILIES), objects by
  the inventory's shapes and object types (web W117), how far they were read; the Overview also says
  when the last scan finished and flags sources with no owner (web W117); an organization or department narrows
  its source figures (uploads left out), with Risk Hotspots and values by application (web W120);
  08a's key numbers (web W129): sources by hosting and application, data elements = tables' columns
  read of listed (inventory.columns_of), source values by the week first found, untagged elements
- jobs/discover.py: folders of a parent that no job scans (`sources discover`); names
  only, report by default, job files from a template on request
- jobs/alerts.py: at-least-once delivery, tracked per destination, from the store outbox to a webhook, syslog (RFC 5424
  with a CEF body; UDP, TCP or TLS) or email (SMTP with STARTTLS/TLS); masked paths only
  to a destination with include_paths
- jobs/report.py: inventory report (CSV or static HTML), always with coverage, finding
  status and suppressions; findings JSONL (keyed value hash, score, action) and a summary (gap T48);
  coverage with named denominators: objects apart from tables, columns as data elements, rows
  read of totals (estimates labeled), the latest listing apart (gap T140)
  (also the upload scan's Download Report CSV, /v1/upload-scans/{id}/report)
- api/inventory.py, api/inventory_export.py: the Data Inventory (web W60-W63): systems and their
  objects (latest listing only, mail rolled up per mailbox), object type and shape derived in one
  table, risk and "Needs action" from the findings still standing (unverified kept on incomplete
  reads, suppressed left out; never "low" for none found), "Column names only" and "Sampled"
  states, per-source caches keyed on the newest finished run; CSV/XLSX export with its caveats;
  an owner per source (store source_owners, migration 0033, admin only); applications (groups of
  sources: organization, department, owner) and a source's hosting and residency (web W119; store
  applications and source_context, migration 0036; hosting derived only from a SaaS connector or
  SharePoint Server, marked so); laid out as the Data Ecosystem design (web W114):
  Data Sources and Data Objects tabs (GET /v1/inventory/objects), a source's family, shape and
  recorded size, and the uploaded files as their own row and page (GET /v1/inventory/uploads,
  never added into the sources, web K15); the Data Ecosystem redesign (web W115): discovery status counts and filters (inventory.STATUSES),
  per-type finding counts and an object's data types in a dialog; the 08 key numbers (web W130):
  a source's data elements (inventory.columns_of: columns read of listed), sortable headers, an
  80% coverage target behind "needs attention"
- api/elements.py (web W121): a data object's elements (structural path and data type; a file's data
  types): identified, confirmed (a check as Strict counts evidence, context/column acceptance or a
  format_valid check; or a reviewer), tagged (the policy file at PII_POLICY_PATH, policy/engine.py,
  data type and source type; no file says so, a broken one is that error); a reviewer's Not
  Sensitive on an element suppresses its findings linked to the review (store element_reviews,
  element_review_events, suppressions.element_review_id, migration 0037), its undo lifts only those
- Source revocation (sap R18): POST /v1/sources/{name}/revoke writes a name tombstone, removes
  saved credentials, stops and fences the run, cancels queued work, hides the source's results and
  drops the reports that name it; nothing is purged (`purge: not_performed`). Deleting a saved
  source writes no tombstone (user decision 2026-12-07): it stops its run and queued work only;
  one that ran keeps its history and name (source_name_has_history, 409)
- Suppressions (reviewer false-positive marks): /v1/findings/{id}/suppression and
  /v1/sources/{job}/suppressions in api.py; named key only; never lower a tier

### Persistence
- store/store.py: owns every write (SQLAlchemy Core; SQLite WAL or Postgres via
  PII_STORE_URL). Lease generations fence writers; a stale writer gets LeaseLost.
  One object's findings go in statements of at most FINDINGS_BATCH rows, in its one transaction (gap T119).
  The Findings page's sources scope is filtered, counted (GROUP BY) and paged in SQL (gap T121), by
  keyset: `after` a row's id, answered with `next_after` (gap T132; offset still accepted); its CSV
  export streams a keyset page at a time.
  Each scheduled source's figures (objects read, values by type and tier, by week first found) are kept
  when a run of it ends or a reviewer's mark changes them, and read from there (store table
  source_summaries, migration 0044; gap T131): a run in progress shows in Active Scans, not the totals.
  A run's and a source's object and finding counts are 64-bit (migration 0045; gap T141).
  The task ledger (gap T114, PostgreSQL only, table tasks, migration 0039): claims with SKIP LOCKED,
  commits fenced on the claim's generation and the run's lease; raw object references sealed under
  PII_LEDGER_KEY_FILE (jobs/tasks.py), never stored plain, and dropped as the task ends; ready tasks
  claimed through a partial index (migration 0046); a task's unexpected error is task_crashed, retried;
  a worker reading with other settings, copybooks or key hands the task back (ledger_config_mismatch
  only after MAX_DEFERRALS); a stale or paused holder is abandoned by the next start, its tasks
  cancelled; a task told to wait by its provider is
  deferred (not_before, tasks.deferrals, migration 0041; gap T117); a Pause or Stop gives out no
  more tasks, then pauses the run (Resume goes on as the same run) or cancels the rest (gap T118);
  a ledger run's alerts are enqueued as it ends and sent by the worker that ended it (gap T122);
  its retention rules judge every object against the date the run started (gap T123); bulk discovery
  stays read only: a job copied after each run is refused (gap T128, infra R29); copybooks' layouts
  are in the run's settings hash, checked by each worker (gap T125); a changes: delta job's
  discovery takes the change checkpoint, kept as the run ends (changes runs stay plain; gap T126); while its tasks wait (on its provider or for a free worker), live workers renew its lease (gap T127); `serve --ledger` queues due
  full runs, its changes runs waiting while a run holds the source (gap T129); a ledger worker waits
  out a database that drops, and drills kill a worker, cut the database and restore it mid-run (gap T133);
  a ledger run's summary keeps the connector's counters as run_job's does, and S3 ledger runs are
  compared with plain ones as file shares are (gap T134)
  SAP work (docs/specs/sap-connector-spec.md): expiring provider concurrency permits (migration 0047),
  provider partition plans and manifests (0048), provisional partition findings (0049), keyed record
  identities on findings (0050), source revocation tombstones (0051), partition plan outcomes
  (0052) and Retry-After on partition claims (0053)
- store/migrations/: Alembic schema versions

### Other
- web/: React 19 + Vite UI (pages: Upload, Configure, ScanProgress,
  ScanResults, DetectionReview, RedactionStyle, RedactionPreview; detection and redaction are
  separate flows, web W32; and the rail's sections: Overview, Sources, Scans, Findings, Policies,
  Redaction, Reports, from api/overview.py, sources.py, findings.py, redaction_overview.py and
  reports.py: upload items and source values never added, web K15); the look is the design
  canvas's Original Design (DESIGN.md, web W81-W90: the design system's navy rail and cards,
  the canvas's section names and order, the 4-step new-scan wizard), and the Detection page
  (web W65); vitest + Playwright e2e
- data/gold/rules/: the rules corpus, gold and baseline (20+ gold per identifier rule, gap T86);
  data/gold/sensitive/: special categories in sentences about a person or only the topic (gap
  T86); data/regulatory/coverage.yaml: each regulation's categories, their data types and
  status (gap T85); data/gold/model/: names, addresses,
  dates, accounts..., to measure the model, and recorded results; data/benign/: no personal data,
  to measure false positives; config/: eval_gates.yaml and example label, training and verifier
  files; src/pii_app/eval/: the evaluation tools (python -m pii_app.eval.evaluate);
  tests/fixtures/: extraction fixtures;
  docs/eval/: recorded measurements (the Broad level: measured, not offered)
- bench/ocr/: Tesseract vs PaddleOCR comparison
- Dockerfile, deploy/: one image (CLI, API, worker, the built UI); deploy/compose.yaml is one
  Compose project, privacy-classifier (gap T79): the app (migrate, api over https, worker) by
  default, the scheduled scanner (profile scanner) and test databases (profiles test-db,
  test-oracle), each part its own store; deploy/local-up.sh runs the app on this machine at
  https://localhost:8443; Kubernetes manifests (Postgres, egress allowlist) and a Helm chart
  (deploy/helm) for the scheduled scanner; deploy/smoke.sh
- docs/specs/: the PRD (upload, scan control, redaction styles; each requirement has a
  build status), pii-engine-spec.md (the v1 engine plan, adopted through gap T21-T28) and
  README.md, the citation rules; docs/plans/: the requirements-gap plan
  (scheduled scanning) and the upload/UI eng + design review; docs/designs/: design docs.
  Code cites them with a prefix: `PRD X3`, `gap T10` / `gap eng D7`, `ui eng D15` /
  `ui design 3B`; tests/unit/test_spec_traceability.py fails on an unknown or unprefixed ID

## Commands
- Install: python -m pip install -e ".[dev,gliner2]"  (extras: train, paddle, postgres, watch, s3, sftp, columnar, msg, ibmi, mongodb, mysql, oracle, mssql,
  spserver, hana, heic, dicom, doc, ppt)
- Tests (no model): pytest  (tests/unit: in-process; tests/integration: model, PostgreSQL with
  PII_TEST_POSTGRES_URL, local servers, spawned processes; tests/fixtures: synthetic files)
- Lint: ruff check .
- Types: mypy  (--strict over all of src/, no exemptions; gap T50, T50b)
- Coverage: pytest --cov  (fails under 85%)
- Store schema: privacy-scan migrate
- API: uvicorn pii_app.api:app --host 127.0.0.1 --no-access-log
- Worker: python -m pii_app.worker
- Scheduled jobs: privacy-scan run --job job.yaml | privacy-scan serve --job a.yaml --job b.yaml
- One changes run from a job's change feed (gap T117 S9c; job `changes: delta`, SharePoint and OneDrive):
  privacy-scan run --job job.yaml --changes
- One run shared by many workers (gap T114; PostgreSQL and PII_LEDGER_KEY_FILE): privacy-scan run --job a.yaml --ledger,
  then python -m pii_app.worker --role all on each machine (jobs/ledger.py); on a schedule: privacy-scan serve --job a.yaml --ledger
  (gap T129: due full runs queued for the workers, watch and change-feed runs kept in serve); or per job,
  `ledger: true` in the job file (gap T130: fs, s3; sap R9: also sql, s4hana, successfactors, sap_rfc; jobs.LEDGER_KINDS): plain run and serve queue that job's full runs
- Inventory report: privacy-scan report --job job.yaml [--format html|jsonl|summary] [--out file]
- Operations: privacy-scan runs --job job.yaml | privacy-scan sources test --job job.yaml
- Where the data is, before a large scan (gap T111): privacy-scan sources estate --job a.yaml [--job b.yaml] (listing counts and bytes; SQL tables' and MongoDB collections' catalogue estimates and bytes apart, gap T139; reads no content)
- Transformed copy of a SQL source: privacy-scan transform --job job.yaml (job `transform:`)
- Redacted copy of a folder: privacy-scan redact --source DIR --target DIR [--policy config/policy.example.yaml]
  (runbooks in docs/runbooks/)
- Production UI + API (https): docker compose -f deploy/compose.yaml up -d (deploy/local-up.sh on
  this machine), or
  uvicorn pii_app.server:create_app --factory (README "The web UI on a server")
- Full local stack (API + worker + UI): scripts/start-local
  (needs PII_STORE_URL, PII_DATA_DIR, PII_STORAGE_KEY_FILE, PII_HMAC_KEYRING,
  PII_API_KEYS_FILE; PII_UI_API_KEY is optional and skips the sign-in page;
  PII_PSEUDONYM_KEY_FILE is optional: without it the hash and pseudonymize styles are refused;
  PII_SOURCE_KEY_FILE is optional: without it sources with credentials cannot be saved in the UI;
  PII_SECRET_REF_PREFIX / PII_SECRET_REF_DIR are optional: what a source may name instead of a
  typed secret, web W43b)
- Web: cd web && npm test | npm run build | npm run check:bundle | npm run e2e
- Image: deploy/smoke.sh (builds it; checks non-root and a scan with no network)
- Kubernetes: deploy/k8s-check.sh (throwaway kind cluster; own kubeconfig)
- Helm: helm lint deploy/helm/privacy-scan && python3 deploy/helm-check.py (must equal deploy/k8s);
  deploy/helm-check.sh (install, scan, upgrade, uninstall on a throwaway kind cluster)
- Cloud connectors against real test accounts (gap T58; skipped unless set; docs/runbooks/real-service-tests.md):
  PII_TEST_<SERVICE>_* (SALESFORCE, HUBSPOT, OUTREACH, SLACK, HIGHSPOT, FIREBASE, S4HANA, SUCCESSFACTORS, SAP_RFC, SHAREPOINT, ONEDRIVE, M365MAIL, GDRIVE, S3) pytest tests/integration/test_real_services.py -rs
- MongoDB tests against a real server: PII_TEST_MONGODB_URL=mongodb://root:pw@127.0.0.1:27018/?authSource=admin
  pytest tests/integration/test_mongodb_connector.py (a disposable mongo:7 in Docker)
- MySQL and MariaDB tests (gap T57; disposable mysql:8.4 and mariadb:11 in Docker):
  PII_TEST_MYSQL_URL=mysql+pymysql://root:pw@127.0.0.1:33061/piitest
  PII_TEST_MARIADB_URL=mariadb+pymysql://root:pw@127.0.0.1:33062/piitest
  pytest tests/integration/test_sql_connector.py tests/integration/test_transform.py
- SAP HANA tests (gap T104; skipped unless set; a test system, the `hana` extra installed):
  PII_TEST_HANA_URL=hana://piitest:pw@hana.internal:30015?sslValidateCertificate=false
  pytest tests/integration/test_hana_connector.py (docs/runbooks/sap-hana.md)
- Integration tests (after provisioning the model):
  PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... pytest tests/integration/test_model_integration.py
- Training data: privacy-scan datagen --n 5000 --hard-negative-ratio 0.25 --seed 1 --out data/synthetic/train.jsonl
  (data/synthetic/ and artifacts/ are git-ignored); held-out dev split (gap T80b): add --dev
- Fine-tune (needs the `train` extra and a local model): privacy-scan train --config config/train.example.yaml
  (format in src/pii_app/train/finetune.py); then PII_MODEL_ADAPTER_PATH=<output_dir>/final
  (with dev_data, gap T83a: <output_dir>/best, the checkpoint with the lowest dev loss)
- Verifier (needs the `train` extra and a local deberta-v3-small): privacy-scan train-verifier --config config/verifier.example.yaml
  (format in src/pii_app/train/verifier.py); then PII_VERIFIER_PATH=<output_dir>/final
- Model accuracy (same env): python -m pii_app.eval.evaluate --provider [--benign] [--write]
- Gates (config/eval_gates.yaml; exits 1 when one fails): python -m pii_app.eval.evaluate --gates
  (rules) | --provider --gates (rules + model, same env)
  (--write records data/gold/model/results/<provider>.json)
- Release gate with the model (gap T66; docs/runbooks/release-gate.md): PII_NER_PROVIDER=gliner2
  PII_MODEL_PATH=... scripts/release-gate (fails on a regression or a limit passed before; records
  data/gold/model/results/release.json, commit it); python -m pii_app.eval.release_gate --check
  (no model; CI and deploy/smoke.sh) fails when detection, scoring, gates or corpora changed since
- Adapters side by side (gap T80c; same env as the model; trains nothing): scripts/compare-adapters
  NAME=ADAPTER[,ADAPTER...] --release ADAPTER (min and median seed; the proposed adoption rule);
  every false positive and miss per document: python -m pii_app.eval.errors [--model-only] (gap T80a)
- Regulatory coverage (no model; gap T85): python -m pii_app.eval.regulatory (what each framework's
  categories map to and how far each is detected; tests/unit/test_regulatory_coverage.py holds it
  clean). Special categories on linked/unlinked sentences (gap T86):
  python -m pii_app.eval.sensitive_eval [--provider]
- Score calibration per data type (same env as the model; measured, never applied):
  python -m pii_app.eval.calibrate [--write]  (docs/eval/calibration.json)
- Span-level scores (gold JSONL, engine spec §6.3): privacy-scan eval [--gold FILE] [--format markdown]
  (data/gold/spans/gold.jsonl; rebuild with python -m pii_app.eval.spans --build)

## Model policy
- One model: GLiNER2 PII, fastino/gliner2-privacy-filter-PII-multi (Apache 2.0, self-hosted),
  per docs/specs/pii-engine-spec.md §1. PII_NER_PROVIDER is gliner2 (default) or none.
- openai/privacy-filter was removed (gap T29); do not add it or another model back without
  a spec change.
- Model selection happens ONLY in providers.py/settings.py via env vars.
- Model assets load local_files_only=True; scanning must never download.
- PII_MODEL_MANIFEST (optional): the model directory must match it exactly, or loading fails.
  `privacy-scan model manifest --revision R` records the revision; scans report it. With it set,
  an adapter or verifier in use needs PII_MODEL_ADAPTER_MANIFEST / PII_VERIFIER_MANIFEST (gap T52c).
- Provisioning (download) and inference are separate operations.

## Non-negotiable rules
- Never read or upload real customer documents.
- Never inspect .env, models/, uploads/, private-data/, or scan-results/.
- Never add external/hosted inference calls without explicit approval.
- Never log document text, matched values, filenames, tokens, or model inputs.
- Never return raw matched values by default.
- Preserve exact segment-relative Python character offsets.
- Never use text.find() to reconstruct model-returned entity locations.
- A detector or model failure must fail explicitly, never become zero findings.
- Never silently fall back to rules-only mode when a model is configured.
- Zero findings must never imply PUBLIC, compliant, anonymous, or safe to share.
- Keep detection, legal mapping, and internal classification separate.
- Do not map the model's broad labels to finer subtypes (a sensitive_date is not a date
  of birth; an account_number is not an SSN or bank account) without added evidence.
- Do not label generic identifiers as GDPR Article 9 data.
- Do not claim HIPAA applicability from health-related text alone.
- Do not silently truncate files, extracted text, or model inputs.
- Treat model scores as uncalibrated unless calibration is measured.
- Every behavior change requires regression tests.
- Do not claim tests passed unless they were actually run.

## Change workflow
1. Read the relevant module and tests, and the spec item behind them (docs/specs/README.md).
   A new feature starts as a spec item (PRD row or plan task); a departure from one is
   recorded in that spec first.
2. State the proposed change and security implications.
3. Implement one bounded change; cite the spec item in the code (`# PRD S4`, `# gap T11`).
4. Add or update regression tests, citing the same item. Update the PRD status when a
   requirement becomes Built or Partial.
5. Run pytest and ruff check .
6. Report changed files, test results, and remaining limitations.

## Production gaps
- Evidence beyond the synthetic corpora: the released model (GLiNER2 with the fine-tuned adapter
  lora-11, gaps T67, T68, T77 and T109, PII_MODEL_ADAPTER_PATH) passes all four gates by hand (CI has no model),
  but the corpora are small and written by the same hand as the training data
- PDF redaction: pages stay vector (gap T71) except a redacted line, drawn as an image patch, and
  pages that fall back to a whole-page image; some layouts are refused (see TODOS.md)
- Source connectors tested only against fakes (moto, a local paramiko server, a fake Graph
  for SharePoint Online, OneDrive and mail, a JDBC-shaped fake for DB2 for i, a fake Salesforce
  org, a fake HubSpot account, a fake Outreach org, a fake Slack workspace, a fake Highspot instance, a fake Firebase project, a fake S/4HANA system, a fake SuccessFactors instance, a fake SAP SOAP-RFC service, a fake Drive API, a fake SharePoint Server with real NTLM; real-account tests exist (T58,
  tests/integration/test_real_services.py) but run only with PII_TEST_<SERVICE>_* set);
  MongoDB, MySQL, MariaDB, Oracle and SQL Server run against real servers in Docker with
  PII_TEST_MONGODB_URL, PII_TEST_MYSQL_URL, PII_TEST_MARIADB_URL, PII_TEST_ORACLE_URL and
  PII_TEST_MSSQL_URL; SAP HANA only against a fake dialect so far (PII_TEST_HANA_URL runs it
  against a real one; none has been)
- Legal review of the policy: versions and sign-offs are recorded (gap T70), but no sign-off
  exists yet: every mapping is a candidate without legal review (DPDP first, TODOS.md)

## Design System
Read DESIGN.md before visual or UI work: it defines the fonts, colors, spacing, and
aesthetic direction. Ask the user before departing from it. When reviewing or QA-ing
UI, flag code that doesn't match DESIGN.md.

## Harness: privacy-classifier

**Goal:** take each request to a reviewed, tested change, a verified app flow, or an evidenced
answer about a run, within the rules above.

**Spec process:** this repo's own (docs/specs/ and the task IDs in docs/plans/, citation rules in
docs/specs/README.md); the orchestrator finds or writes the spec item in its prepare phase and
asks the user what the spec cannot settle.

**Entry point (applies to every prompt in this repo):** Invoke the `privacy-classifier-orchestrator`
skill before responding to any request: new work, a follow-up, a re-run, a question, or a change to
a previous result. It is the single entry point, so one place stays responsible for privacy-classifier
work and its history. It is also cheap for small requests: the orchestrator answers trivial or
off-topic prompts directly and runs the full team only when the work warrants it. The rules
above still override it.

**Change history:**
| Date | Change | Target | Reason |
|------|--------|--------|--------|
| 2026-12-07 | Initial setup: four agents, orchestrator, tools registry, setup check | All | user ran harness-setup |



## Privacy Transformation Engine — Development Instructions

The authoritative specification for the Privacy Transformation Engine is located at:

`docs/specs/privacy-transformation/spec.md`

Before implementing any privacy transformation capability:

1. Read the master specification and existing repository documentation.
2. Inspect the existing detection, classification, redaction, policy, vault, worker and connector implementations.
3. Reuse existing capabilities rather than creating duplicate services.
4. Follow spec-driven development.
5. Maintain backward compatibility with existing APIs, CLI commands, database schemas and frontend workflows.
6. Never modify original source data by default.
7. Never expose raw personal data, encryption keys or secrets in logs.
8. Preserve local-first and on-premises deployment capabilities.
9. Implement feature flags for incomplete transformation capabilities.
10. Do not classify transformed data as anonymous without appropriate privacy-risk validation and release approval.
11. Maintain separate semantics for finding suppression and data suppression.
12. Do not remove existing SQL tokenization restrictions without implementing and validating safe vault coordination.
13. Add unit, integration, security and frontend tests for every capability.
14. Update the implementation plan, task tracker and acceptance criteria after each milestone.

Do not implement all transformation capabilities in a single pull request. Deliver incremental, independently testable changes.