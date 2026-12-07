# Scale to 2,000 TB and beyond: code changes and data classes

| Field | Value |
|---|---|
| Date | 2026-12-05 |
| Status | Proposed. Built: S0 (web W135), S1 (gap T111) |
| Asked for | "infrastructure to process the data asap up to 2000 TB and above ... scalable ... for different tiers of data ... laptop, mongodb, saas platform, different database, weblog ... a detail plan and architecture changes you recommend in the code" (the user, 2026-12-05) |
| Builds on | [recommendation-infra.md](../specs/recommendation-infra.md) (cited `infra R…`, `infra T…`, `infra D…`): its architecture, requirements R1-R42, work items T1-T20 and decisions stand. This plan does not restate them |
| Adds | 1. Where each connector stands today, with file and line. 2. Data classes (hot, warm, cold, archive): how each is read, how often, on what compute, where its results live. 3. The code changes: modules, Python interfaces, tables, worker roles. 4. A slice order with tests, each slice mapped to an infra work item |

The infra spec names responsibilities "not a mandatory final Python signature" (its §8). This plan
proposes the signatures and the files. When a slice is built it is recorded against its infra work
item there; this file is the design note behind it.

## 1 What the load test already showed (central read path)

The dashboard is the part every user touches, and it was measured first (the Postman load test
on a throwaway local API, 2026-12-05, about 470 upload scans):

| Run | Users | rps | p95 | Errors |
|---|---|---|---|---|
| Smoke, fixed 1 min | 2 | 55 | 137 ms | 0% |
| Reads, ramp 3 min | 1 to 30 | 13 | 7.3 s | 0.93% |
| Reads + upload scans, ramp 3 min | 1 to 10 | 15 | 2.3 s | 0.29% |

Overview (331 ms idle) and Findings (161 ms idle) did several queries per upload scan; everything
else answered in under 12 ms. Slice S0 (web W135) reads all scans in a few queries; its rerun is
in §7. What remains for scale is structural: the Overview and Findings still recompute from the
rows on every request, and one uvicorn process serves the API. At 2,000 TB the findings tables
hold billions of rows, so the central pages must read precomputed summaries (infra R36,
"read models") and the API runs as several processes on PostgreSQL (§4.7).

## 2 Where the connectors stand

Read from the code on 2026-12-05 (paths under src/pii_app/). These are facts about the code, not
measurements of a deployment.

**Shared limits.** The contract is `list_assets() -> Iterator[AssetRef]` and `read() -> bytes`
(connectors/base.py:47-49); an asset's `digest` is its change token. Content is capped at
MAX_BYTES = 10 MiB and tables at MAX_CELLS = 1,000,000 cells (extract/core.py:19, 24); only
uploaded files have the 2 GiB streaming path (core.py:933). connectors/http.py retries 429 and
503 five times and waits at most 60 s for a Retry-After (http.py:21-22); each connector has its
own client, so no allowance is shared between workers. No connector uses a delta feed (Graph
delta, Drive changes, S3 inventory, Mongo change streams, CDC); unchanged assets are skipped by
digest and configuration (jobs/jobs.py:1458-1469), table-shaped sources are re-sampled every
run, and every 7th run is a full rescan.

| Source | Listing | Read and limit | Change token | What blocks 2,000 TB |
|---|---|---|---|---|
| Laptops, shares (fs) | generator, folder by folder (fs.py:54-75) | whole file ≤ 10 MiB (fs.py:131) | size:mtime | no agent; one process; files over 10 MiB refused |
| SQL (7 engines), DB2 for i | whole catalogue as a list (sql.py:470-476) | rows held in memory; refused over 1 M cells (sql.py:545-548); DB2 samples ORDER BY RAND | none (re-sampled) | no key-range partitions; a large table cannot be read in full |
| MongoDB | collection list (mongodb.py:136-139) | JSON lines in memory, refused over 10 MiB (mongodb.py:177-194) | none (re-sampled) | no `_id` ranges, no change stream |
| Firebase | per part; Firestore ids probed from 5 docs, 3 levels (firebase.py:71-72) | pages of 300, refused over 10 MiB (firebase.py:526-531) | Storage md5 only | nested collections only partly found |
| S3 | generator, paginator (s3.py:74-92) | refused over 10 MiB (s3.py:105-113) | ETag:size:mtime | large objects refused; no inventory |
| SFTP | generator, per folder | ≤ 10 MiB | size:mtime | a lost connection fails the run (sftp.py:180-183) |
| SharePoint Online, OneDrive | generator, nextLink (sharepoint.py:142-180) | whole file ≤ 10 MiB | eTag | no delta query; one user per OneDrive source |
| SharePoint Server | per folder, every page loaded (spserver.py:120-138) | ≤ 10 MiB | ETag:size | own retry copy, no shared budget |
| Microsoft 365 Mail | per mailbox, 100 a page (m365mail.py:63-93) | whole message ≤ 10 MiB | changeKey | no delta; one message = one asset |
| Google Drive | per folder, loaded and sorted (gdrive.py:177-194) | ≤ 10 MiB, exports checked after | md5 or version | no changes API |
| Salesforce | objects as generator; Files all versions loaded (salesforce.py:181-183) | records accumulated, 1 M cells (salesforce.py:288-294) | Files only | no Bulk API 2.0 |
| HubSpot | list then yield | search capped at 10,000 (hubspot.py:50), 1 M cells | none | full baseline of large objects impossible |
| Outreach | fixed resources | pages accumulated, 1 M cells | none | same |
| Slack | channels loaded; assets are channel-months (slack.py:151-162) | a month's messages in memory ≤ 10 MiB | closed months skipped | already partitioned; workspace budget not shared |
| Highspot | spots, then items per spot loaded | ≤ 10 MiB | date_updated | unverified on a real instance |
| S/4HANA, SuccessFactors (odata.py) | entity sets | records accumulated, 1 M cells (odata.py:123-147) | none | no delta, `$skip` paging |
| SAP RFC | tables from config | ROWSKIPS pages of 2,000 accumulated, 1 M cells | none | no WHERE ranges (sap_rfc.py:327); no stable snapshot |
| Web logs | **none**: syslog and CEF are alert sinks (jobs/alerts.py:162); `.log` files are read only as files | | | needs a connector (§4.9) |

**Runners.** `run_job` puts the whole asset list in memory (jobs.py:1187) and reads assets one
after another (jobs.py:1200) under one source lease (heartbeat 15 s, stale at 120 s), holding an
asset's findings until one fenced `record_asset` transaction. Scheduled extraction runs
in-process, without the upload worker's isolated child (jobs.py:1419-1424). The upload worker
runs one scan at a time, one isolated child per file (300 s, 2 GiB), the model loaded once
(worker.py:451-458); saved sources run in that process only when no upload waits. The
scheduler runs one job at a time on one thread (scheduler.py:85-104). GLiNER2 runs windows of
280 words every 240 words, one call at a time (detectors/detect.py:888-900), and the pipeline
loops segments by detectors serially (pipeline.py:143-146).

So every source is one unit of work for one process, read whole into memory under a 10 MiB or
1 M cell cap. That is the core change: partitions, streaming and many workers.

## 3 Data classes

"Tier" already means the risk tier in this code (RESTRICTED, CONFIDENTIAL..., `jobs.tier_for`,
policy/policy.py). The hot/warm/cold idea is therefore a **data class**, kept apart from it:
a data class says how often data changes and how costly it is to read; the risk tier says how
sensitive what was found is. The planner uses both.

### 3.1 The classes

| Class | What it is | Examples in this estate | Default depth | How changes are read | Cadence | Compute route | Budget share (start) |
|---|---|---|---|---|---|---|---|
| hot | Changes every day; new data arrives continuously | Live web logs, Microsoft 365 mail, Slack, CRM records (Salesforce, HubSpot, Outreach) | Full on new data only | Change feed, delta token or durable offset; never a full re-read | Continuous (minutes) | Site collector or SaaS worker, then the shared extract and GPU pools | 20% "live" (infra §14: live work must not starve) |
| warm | Changes weekly; read often by people | Laptops, file shares, OneDrive, SharePoint, Google Drive, operational databases, MongoDB | Full baseline, then changes | Delta feeds where the source has them (Graph delta, Drive changes, Mongo change streams), else etag/mtime skip plus a periodic reconciliation | Baseline once, changes daily, reconciliation weekly | Endpoint agent (laptops), collectors near replicas (databases), SaaS workers | 60% "baseline" |
| cold | Rarely changes; large and cheap to keep, slow or costly to read | Old log years, S3 Infrequent Access, archived shares, database backups and exports | Metadata first, then a sample, then full where the sample or the names call for it | Listing etag or size+mtime only | One baseline; re-read only what changed | Batch extraction on interruptible CPU nodes; GPU only for text found worth a model pass under the scan's configuration | 20% "backfill" |
| archive | Offline or needs a restore to read | Glacier / Deep Archive, tape, offline backups | Inventory only (names, sizes, counts) | Not read | On request, with an approved restore budget | None until restored; then as cold | 0 until approved |

The shares are starting points for admission (infra R25), set per campaign and adjusted from
measured backlog age.

### 3.2 The depth ladder

The connectors already have three depths for tables (`mode: sampled | full | metadata_only`,
jobs/jobs.py). The plan makes depth one field for every source and adds a step:

```
metadata_only  ->  sampled  ->  full  ->  full + OCR
```

- A cold source starts at `metadata_only` or `sampled`. It moves up when a sample finds a
  RESTRICTED or CONFIDENTIAL data type, when column or field names point at one (the existing
  NAME_BASED_CANDIDATE tier), or when an operator asks.
- A step down is never a claim. A sample that found nothing is reported as "sampled, none
  found", never as clean (CLAUDE.md: zero findings never imply PUBLIC, compliant or safe). The
  coverage states the Data Inventory already shows (Sampled, Column names only) carry it.
- OCR is its own step because pages, not bytes, set its cost (infra R18). Images are routed to
  OCR only at that depth, and a page not read is counted as not read, as today.

### 3.3 Where results live, by temperature

| Store | Holds | Kept for |
|---|---|---|
| PostgreSQL (per cell, infra R32) | Current findings per asset generation, review decisions, suppressions, the task ledger, read models (summaries per source, application, data type, week) | While current |
| Object storage, Parquet, partitioned by campaign / source / day | Every committed result object and the history of earlier generations (infra R22) | The history retention set per campaign |
| Archive class of the same store | History past its hot window | Until the retention rule deletes it, with tombstones so a replay cannot bring it back (infra R42) |

The dashboard reads only PostgreSQL read models. Exports and history queries read Parquet.

### 3.4 In code

- `data_class: Literal["hot", "warm", "cold", "archive"]` on `Job` and on a saved source
  (jobs/jobs.py, jobs/saved.py; a migration adds the column to `folder_sources`). Default `warm`,
  so every job file that exists today keeps its behaviour.
- `depth` on every source model, with `mode` kept as an alias for the table connectors so job
  files still load. `full_ocr` is the new step.
- The planner (§4.2) orders admission by data class share, then by the risk tier earlier runs
  found on the source, then by age of the oldest unread partition.
- An `escalate` rule in the campaign: which findings in a sample raise a source's depth. It is
  checked when a sampled read commits, and a raise creates new partitions; it never re-labels
  the sample.

## 4 Code changes

The single-process path stays: `privacy-scan run`, `serve`, the upload worker and every test keep
working, because each new piece is a stage the old path can call in-process (infra R29). The
distributed path is chosen per campaign and needs PostgreSQL.

### 4.1 Connector contract (connectors/base.py)

```python
@dataclass(frozen=True)
class Capabilities:
    paged_discovery: bool          # discover() pages, never one list
    partitions: tuple[str, ...]    # "key_range", "id_range", "prefix", "channel_month", "byte_range", "folder", "mailbox"
    streaming: bool                # open() yields bounded batches, never the whole asset
    changes: Literal["none", "token", "delta_feed", "change_stream", "offset"]
    consistency: Literal["snapshot", "replica", "best_effort"]
    budget_key: str | None         # provider budget shared by every worker of a tenant (Graph tenant, Slack workspace...)

@dataclass(frozen=True)
class Page(Generic[T]):
    items: list[T]
    cursor: str | None             # opaque; None when done; stored in the ledger, never a value

@dataclass(frozen=True)
class Partition:
    asset_id: str
    kind: str
    ref: bytes                     # opaque range; encrypted at rest (key bounds can be personal data)
    estimate: WorkEstimate         # bytes, records, pages: measured units, never mixed (infra §2)

class ConnectorV2(Protocol):
    def capabilities(self) -> Capabilities: ...
    def discover(self, cursor: str | None) -> Page[Asset]: ...
    def plan(self, asset: Asset, target: WorkEstimate) -> Iterator[Partition]: ...
    def open(self, partition: Partition) -> Iterator[ContentBatch]: ...   # bytes chunks or record batches, each bounded
    def changes(self, checkpoint: str | None) -> Page[Change]: ...
```

`LegacyAdapter(connector)` gives every existing connector this shape: one page with today's
`list_assets()`, one partition per asset, `open()` = today's `read()` or `scan()`, inside today's
size limits. Connectors move to native implementations one at a time (S3-S6), largest sources
first.

### 4.2 Campaign, planner and task ledger (new: jobs/campaign.py, jobs/planner.py, jobs/tasks.py)

- `campaign.py`: campaign and baseline records (infra §8 "Durable entities"); the baseline cutoff
  and the change checkpoint taken before the first partition is read (infra R2, R23).
- `planner.py`: pages discovery into partitions while the rest of the pipeline runs (infra R3,
  R4); admits ready tasks by data class share, provider budget, staged bytes and downstream
  backlog (infra R25).
- `tasks.py`: claim, heartbeat, checkpoint and commit with a lease generation, the pattern
  `store.start_run` already uses for sources and the upload worker uses for scans, moved down to
  the task (infra R5). Claims use `SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL; the
  distributed mode refuses SQLite.
- Delivery: the ledger is the authority; a `Dispatcher` protocol has two backends. `DbQueue`
  (workers poll the ledger: no broker to run, enough for one cell) and `SqsQueue` (an outbox
  relays ready tasks; infra §14). Start with `DbQueue`.

### 4.3 Worker roles (worker.py becomes a role runner)

`python -m pii_app.worker --role {uploads,read,extract,ocr,infer,publish,all}`. `uploads` is
today's worker, unchanged. The rest are the stages of infra §14, each claiming its own tasks:

| Role | Takes | Gives | Holds |
|---|---|---|---|
| read | a partition | encrypted stage objects (bounded) | source credentials for its boundary only |
| extract | a stage object | segments + rule findings | one object's key (as `ObjectAccess` today) |
| ocr | page images | text for the extract step (never another OCR pass) | nothing else |
| infer | text windows in batches | model findings | the pinned model, no credentials |
| publish | stage results | one fenced commit + read model events | commit rights only |

`all` runs every role in one process with in-memory hand-off: the small-site and laptop shape.

### 4.4 Pipeline stages (pipeline.py)

`scan_document()` stays the single detection loop. It is split into four functions with
serializable results: `extract_stage -> SegmentBatch`, `rules_stage -> RuleHits`,
`model_stage(SegmentBatch) -> ModelHits`, `resolve_stage(...) -> list[StoredFinding]`.
`scan_document()` composes them, so uploads and scheduled runs give the same findings; the
distributed roles call them apart. Offsets stay segment-relative Python character offsets,
carried in the batch, never recomputed with `text.find()`.

### 4.5 Model batching (detectors/detect.py)

`GLiNER2Detector.detect_batch(windows)` runs windows from many documents in one forward pass
on the GPU, then maps each result back to its window's offsets. Batch size is measured on the
GPU in use (L4 first). It changes how inference runs, not what it finds: the release gate
(`scripts/release-gate`) and the golden and benign gates must give the same results before it is
used, and a mismatch fails the batch explicitly, never as zero findings (infra R17, F9).

### 4.6 Provider budgets (connectors/http.py)

Today's HTTPS client retries and sleeps inside the worker. The change:

- `ProviderBudget(budget_key)`: a token bucket in a PostgreSQL row per tenant and provider,
  taken with one atomic `UPDATE ... RETURNING`, so every worker of a tenant shares one allowance
  (infra R12).
- A `Retry-After` longer than a few seconds defers the task (`next_eligible_ms` in the ledger)
  instead of sleeping, so a throttled tenant holds no worker (infra F5).
- OAuth refresh behind a per-source advisory lock, because Outreach rotates its refresh token on
  every refresh (infra R13).

### 4.7 Store and read models (store/)

- Distributed mode requires PostgreSQL (`PII_STORE_URL=postgresql+psycopg://…`); SQLite stays
  for single-process use.
- New tables, one migration each slice: `campaigns`, `baselines`, `partitions`, `tasks`,
  `result_commits`, `change_checkpoints`, `provider_budgets`, `agents`.
- Findings and occurrences partitioned by source (hash) on PostgreSQL; history leaves for
  Parquet (§3.3).
- Read models: `source_summary`, `type_summary`, `week_summary`, updated in the same
  transaction that commits a result, keyed by commit id so a replay adds nothing twice
  (infra R36). The Overview, Data Ecosystem and Findings counts read these; the row lists use
  keyset pagination. This finishes what S0 started.
- The API runs as several processes (`uvicorn --workers N` or gunicorn) behind the proxy once
  the store is PostgreSQL; the load test's single process saturated near 22 rps.

### 4.8 Endpoint agent (new: src/pii_app/agent/)

A small signed program on each laptop: the fs connector and the pipeline in `--role all` mode,
enrolled with a one-time token, talking outbound only to `POST /v1/agents/*` (enroll, claim
work, heartbeat, commit). It sends what a scheduled run already stores (masked locators, keyed
fingerprints, counts), never content, unless the source policy allows regional processing
(infra D3). It honours a CPU and battery budget, checkpoints per file and resumes after sleep.
An offline device stays an outstanding source on the dashboard (infra R15, F6).

### 4.9 Web logs (new: connectors/logs.py)

There is no log ingestion connector today (§2): syslog and CEF in jobs/alerts.py send alerts out.
The new connector reads:

- **Historical**: files and objects (plain, gzip, zstd), split at record boundaries for plain
  text, one partition per file for compressed streams unless an index exists; a manifest up to
  the baseline cutoff (infra R16).
- **Live**: a durable offset (file inode + offset, or a consumer group on an existing Kafka or
  Fluent Bit stream), committed with the result, so rotation and truncation leave no gap
  (infra F7).
- Each line is a record through the existing structured path (JSON logs as key: value
  segments, common log format split into fields), so an IP address, email or token is found
  with its field name.

### 4.10 Per-connector work

| Source | Change | Data class (default) | infra item |
|---|---|---|---|
| fs | Native `discover` pages; files over 10 MiB through the streaming extractor (core.py's 2 GiB path), with byte-range partitions only for formats split at record boundaries (text, CSV, logs); the agent (§4.8) for laptops | warm | T5, T8 |
| sql, db2i | `plan()` by primary or unique key ranges (keyset: `WHERE pk > :last ORDER BY pk LIMIT n`), never OFFSET or ORDER BY RAND for full reads; rows streamed as record batches; a table without a key gets an engine-specific stable path (PostgreSQL ctid ranges on a snapshot, Oracle ROWID ranges) or stays sampled, saying so; read from a replica or restored snapshot; column priors reduced across partitions before resolution (infra R37) | warm | T4, T18 |
| mongodb | `_id` range partitions from `$bucketAuto` or the shard chunks; streamed cursor batches; a change stream opened before the baseline | warm | T4 |
| firebase | Firestore collection groups paged by `__name__` ranges; nested discovery widened, what was not explored counted | warm | T4 |
| s3 | S3 Inventory reports when configured, else the paginator; ranged GETs streamed to extraction; version id kept with the read | cold | T5 |
| sftp | Streamed reads resumed by offset; reconnect per partition instead of failing the run | warm | T5 |
| sharepoint, onedrive, m365mail | Graph delta tokens per drive and per mail folder as the change checkpoint; one source for many OneDrive users (the user list as discovery pages); the tenant's budget shared | hot (mail), warm (files) | T6 |
| spserver | Its own retry folded into http.py so it shares the budget; folder pages yielded as they arrive | warm | T6 |
| gdrive | Drive changes API page token as the checkpoint; folder listings yielded as pages | warm | T6 |
| salesforce | Bulk API 2.0 query jobs for record baselines (CSV results streamed); LastModifiedDate watermark for changes; Files as today | hot | T6 |
| hubspot, outreach | Pages yielded, not accumulated; HubSpot's 10,000-result search cap replaced by the list endpoint plus an updatedAt watermark | hot | T6 |
| slack | Already channel-month; add the shared workspace budget per method tier | hot | T6 |
| s4hana, successfactors | `$filter` key ranges and LastModified deltas where the service has them; `__next` pages streamed | warm | T6 |
| sap_rfc | Key-range OPTIONS (WHERE) per partition; best effort said until a consistent method exists (infra §7) | warm | T6 |
| highspot | Verify against a real instance before any scale work | warm | T1 |
| logs (new) | §4.9 | hot (live), cold (history) | T9 |

## 5 Infrastructure

The infra spec's §5 holds the starting envelope (three API replicas, 16 extraction nodes of
32 vCPU, 8 single-L4 GPU workers, PostgreSQL primary and standby, regional queues) and the
arithmetic: reading 2,000 TB once takes at least 7.7 GB/s for 72 hours or 0.77 GB/s for 30 days,
before parsing, OCR and inference. This plan adds where each data class runs:

| Data class | Runs on | Why |
|---|---|---|
| hot | Always-on collectors and SaaS workers per site or tenant; reserved (not interruptible) | Offsets and delta tokens must not lapse |
| warm | Endpoint agents (laptops), collectors next to database replicas or restored snapshots, SaaS workers sharing the tenant budget | Reads close to the data; laptops never move content by default |
| cold | Interruptible CPU nodes for extraction (after replay is verified, infra §5), GPU pool shared with warm | The bulk of bytes; cheapest compute per byte |
| archive | Nothing until a restore is approved; then cold | Restore cost and time are their own forecast |

One cell per region or site to start (infra T15). Add cells when a measured limit is reached
(connections, locks, request rate, metadata volume), not by volume alone. The completion
forecast is the slowest stage (source read, extraction, OCR, inference, result writes) measured
on the 1-5 TB pilot (infra T13), never source bytes divided by GPU speed.

## 6 Slices

Each slice is one bounded change with its tests and a measurement, in the order that gets
findings soonest. The infra work item it serves is in brackets.

| Slice | Change | Files | Proves it | infra |
|---|---|---|---|---|
| S0 | Overview and Findings read all upload scans in a few queries (**built**, web W135) | store/store.py, transform/results.py, api/overview.py, api/findings.py | test_batched_results.py; load test rerun (§7) | R36 (first step) |
| S1 | Measure before building (**built**, gap T111): `privacy-scan sources estate --job …` reports per job its objects by shape, files by extension and listed bytes, names never printed, no content read; catalogue sizes and row estimates for tables and collections come next | jobs/estate.py, cli.py | test_estate.py; run on real sources only when the user asks | T1 |
| S2 | `data_class` on jobs and saved sources (**built**, gap T112): due sources read hot, warm, cold, then by the risk tier earlier reads found, then most overdue; Scan Now first; archive read only when asked. `depth` as one field for every source (and `full_ocr`) moved to the slice that gives file sources a depth other than full: on its own it would only rename `mode` | jobs/jobs.py, jobs/scheduler.py, store/store.py, api/routes.py, migration 0038 | test_data_class.py: today's job files load unchanged (warm); ordering in `serve` and the worker | T2 (part) |
| S3 | `run_job` takes `discover` pages instead of `list(list_assets())` (**built**, gap T113): `Page`, the `Discovery` protocol and `LegacyAdapter` over every connector; each page read before the next is listed. Capabilities, partitions, `open()` and `changes()` come with the slices that call them (S4-S6) | connectors/base.py, jobs/jobs.py | test_discovery.py: 1 M-object listing paged under 5 MB; a run never more than a page ahead of its reads; every connector test unchanged | T2, T3 |
| S4a | Task ledger on PostgreSQL (**built**, gap T114): tasks table, claims with SKIP LOCKED, generation-fenced commits on the claim and the run's lease, stale-claim sweep, dead after 3 attempts; raw references sealed under PII_LEDGER_KEY_FILE (the user's choice); refused on SQLite | store/store.py, jobs/tasks.py, audit/keys.py, migration 0039 | test_task_ledger.py on a disposable postgres:16: crash and duplicate delivery (infra F2, F3), concurrent claims, a lost run lease | T2, T3, T17 |
| S4b | Discovery tasks, run finish, `worker --role all`, `run --ledger` (**built**, gap T114; workers poll the ledger, no broker). Not yet in ledger runs: alerts, retention rules, transforms, watches, copybooks, saved sources | jobs/ledger.py, worker.py, cli.py, migration 0040 | test_ledger_runs.py: a ledger run finds exactly what run_job finds; a discovery that dies lists again with no second task; partial and failed runs | T2, T3, T17 |
| S5a | SQL tables past MAX_CELLS read in key ranges (**built**, gap T115): a primary or unique NOT NULL key, parts of at most MAX_CELLS cells each in its own short transaction and committed on its own (`reading:k/n` until the last part, which retires what no part saw); column labels from a sample; no snapshot; a table with no such key still refused (the user's four choices). In ledger runs the parts go under the task's claim | connectors/sql.py, jobs/jobs.py, jobs/ledger.py, pipeline.py, store/store.py | test_sql_parts.py: equal to one read, unverified never gone mid-read, retired at the last part; 1.08 M cells peak 38 MB and 2.16 M also 38 MB (one read of 1.08 M: 451 MB), on SQLite and the Docker PostgreSQL and MySQL | T4, T18 |
| S5b | MongoDB collections past MAX_BYTES read in `_id` ranges (**built**, gap T115): parts of 1 MiB of JSON lines in `_id` order, each committed; mixed `_id` types and one document past the part size refused; parts of tables and collections a tenth of the one-read caps (PART_CELLS, PART_BYTES); new findings kept as counts | connectors/mongodb.py, connectors/base.py, jobs/jobs.py | test_mongodb_parts.py on the Docker mongo:7: equal to one read, unverified then retired, numbers of several types one range; 60,000 documents (12 MB) in 1 MiB parts; parts of 1 MiB peak 108 MB for 10,000 and 20,000 documents, a 10 MiB part 1,046 MB | T4, T18 |
| S6 | Remote files streamed: S3 ranged reads, SharePoint, OneDrive and Drive downloads into the streaming extractor; per-format limits replace the flat 10 MiB. **S6a built** (gap T116): a file past MAX_BYTES of a streamed type read and committed in parts, fs in place, S3 and SFTP through the encrypted spool (extract/spool.py, jobs/files.py); a 12 MiB CSV peak 68 MB, one read 368 MB. **S6b built**: SharePoint, OneDrive, Drive and SP Server downloads streamed (connectors/http.py stream()); a body short of its Content-Length refused | connectors/s3.py, sharepoint.py, gdrive.py, extract/core.py | 100 MiB+ files on the fakes; parser limits still refuse bombs | T5 |
| S7 | Worker roles read / extract / infer / publish; pipeline split into stages | worker.py, pipeline.py | `scan_document` results identical; two extract workers and one infer worker share a queue | T7, T17 |
| S8 | Batched GLiNER2 inference | detectors/detect.py | release gate gives equal results; windows/s measured on CPU and L4 | T7 |
| S9 | Shared provider budgets, deferred retries; Graph and Drive delta checkpoints. **S9a built** (gap T117): a Retry-After kept for the provider scope in the store, waits past 60 s deferred (a plain run records the object throttled, a ledger task waits in the ledger), an opt-in requests_per_minute shared by every worker; a ledger run whose every task waits keeps its source while a worker lives (gap T127). **S9b built**: a ledger run's workers share one Outreach token, refreshed one at a time under the store's row lock, sealed under the ledger key (run_credentials, migration 0042). **S9c1 built**: SharePoint and OneDrive changes runs from Graph delta, opt-in per job (changes: delta), deletes gone at once, an expired link waits for the full run (change_checkpoints, assets.removed_run_id, migration 0043). **S9c2 built**: M365 mail through Graph's folder and per-folder message delta feeds, a deleted folder's messages gone. **S9c3 built**: Google Drive from the changes API (page token and folder map), S9 done | connectors/http.py, sharepoint.py, m365mail.py, gdrive.py | infra F5 on the fakes; a throttled tenant holds no worker | T6 |
| S10 | Log connector, historical then live | connectors/logs.py | rotation, truncation, gzip restart (infra F7) | T9 |
| S11 | Endpoint agent | agent/, /v1/agents routes | offline and resume (infra F6); no content leaves by default | T8 |
| S12 | Read models for the dashboard; API in several processes on PostgreSQL | store/, api/overview.py, inventory.py, findings.py | page reads constant as findings grow 100x; load test again | T10, T15 |

S1 can start at once and answers the question that sets everything else: where the 2,000 TB
actually is. S3 and S4 are the base the rest stands on. S5 and S6 give the largest sources a
full read; S7 and S8 make added GPUs pay. Onboarding SaaS accounts and laptops (access, scopes,
agent packaging) runs alongside from day one, because those tails usually set the finish date
(infra §12).

## 7 S0 regression check

The same Postman profiles on the same throwaway local API (one uvicorn process, SQLite), rerun
after web W135 (commit 29b684e). The store had grown from about 470 to 934 upload scans by then
(the mixed runs add scans), so the second measurement had twice the data.

| Run | Before W135: rps / p95 / errors | After W135: rps / p95 / errors |
|---|---|---|
| Reads, ramp 1 to 30 users, 3 min | 13.0 / 7.3 s / 0.93% | 18.8 / 5.3 s / 0.59% |
| Reads + upload scans, ramp 1 to 10 users, 3 min | 15.4 / 2.3 s / 0.29% | 33.3 / 0.91 s / 0% |
| Overview, one request, idle | 331 ms | 60 ms (65 ms at 934 scans) |
| Findings, one request, idle | 161 ms | 18 ms |

The errors in both runs were requests still in flight when the run ended
(ERR_NO_RESPONSE_BEFORE_RUN_END), not failed responses; no assertion failed. Every read now
answers in 3 to 65 ms on its own, yet 30 users still queue: one process serves them all, so
p95 is waiting time, not query time. The reads profile still fails its 500 ms p95 gate; that is
S12's part (the API in several processes on PostgreSQL, and read models), not more query work.

## 8 Decisions that are yours

These change what gets built first; until they are made the slices use the defaults shown.

| Decision | Default until decided |
|---|---|
| Cloud or on-premises, and which cloud (infra D2) | Build cloud-neutral: PostgreSQL, S3-compatible storage, `DbQueue`; SQS and EKS only as options |
| May content leave a laptop or a site? (infra D3) | No: agents and collectors process locally and send only masked findings |
| Budget ceiling and a target date (infra D5, D6) | None set: the pilot measures, then a forecast per stage |
| Which sources hold the bulk of the 2,000 TB (infra D12) | Unknown: S1's measurement reads sizes from listings only, no content |
| Data class of each source | `warm` unless set |

## 9 Infra work items T1-T20, in build order

Asked 2026-12-05 ("plan to implement the task T1-T20 one by one ... continue until complete").
Each row is built as one or more bounded slices (spec entry in the requirements-gap plan, tests,
docs, full suite, a commit to PR #116). An infra item is checked in recommendation-infra.md only
when every requirement it covers has its evidence; most items below are built in part by code
and finished only by a deployment, real accounts or a measured pilot, which the loop never
fakes. **Stop** marks where the loop halts for the user.

| Order | infra item | Slices (built or to build here) | What code can prove | Stop: needs the user | Status (2026-12-05) |
|---|---|---|---|---|---|
| 1 | T4 Streaming SQL and MongoDB | S5a (built), S5b MongoDB `_id` ranges | F4 on the Docker servers | none for the code; replicas and read limits per source (D10) before a real run | **Code built** (S5a 7a94cbc, S5b 1c96b42; gap T115 done). A replica read only while within a job's max_replica_lag_seconds (gap T142). Open: change positions (R11), keyless tables stay refused |
| 2 | T5 Remote file streaming | S6: S3 ranged reads, SharePoint/OneDrive/Drive downloads spooled encrypted into the streaming extractor, per-format limits | F4 on the fakes, parser limits kept | none | **Code built** (S6a 4c33176, S6b; gap T116 done). Salesforce Files and Slack shared files streamed (T135); Firebase Storage files streamed, only the generation listed (T136); the doc_created clock of a file read in parts (T137); the review export reads an object read in parts (T138). A read in parts killed part way is read again by the next run, never skipped as unchanged (T143). Open: Highspot files read whole up to 10 MiB (its listing has no size: a real instance needed); mail messages are .eml, not a streamed type |
| 3 | T6 SaaS coordination | S9: shared provider budgets in the store, deferred retries in the ledger (Retry-After past 60 s), serialized OAuth refresh, Graph and Drive delta checkpoints | F5 on the fakes | real-account validation (T58 runbooks) | **In progress**: S9a built (gap T117: shared budgets, deferred retries, opt-in per-minute limit); S9b built (a run's workers refresh Outreach's rotating token one at a time); S9c1 built (SharePoint/OneDrive Graph delta changes runs, opt-in); S9c2 built (M365 mail delta); S9c3 built (Drive changes). Code done; real-account validation waits for T58 accounts |
| 4 | T9 Log ingestion | S10: log connector with durable file identity and offsets, rotation, truncation, gzip; backfill apart from live | F7 on synthetic logs | which log stores exist (an existing pipeline is reused if there is one) | **Part built**: log files from a folder (gap T144: durable identity and offsets committed with the findings, rotation and truncation read again from the start, gzip archives, a half-written line waits, a killed read resumes); live files and rotated ones as two jobs, each its own lease (gap T145). Open: a broker's offsets (which log stores exist is the user's), numbered rotation chains re-read, zstd |
| 5 | T2 Task model, remainder | baselines (scope, cutoff, consistency method per source: R2, R23), pause and cancel reaching tasks (R7), retention rules, alerts and change watches in ledger runs | R2-R7 on postgres:16 | none | **Part built**: paged listing S3 (T113), ledger S4a/S4b (T114), Pause and Stop reaching tasks S4c (T118), baseline manifests S4d (T120), alerts in ledger runs S4e (T122), retention rules in ledger runs S4f (T123), transforms in ledger runs S4g (T124, then refused by T128: bulk discovery stays read only, R29), copybooks in ledger runs S4h (T125), change feeds in ledger runs S4i (T126; changes runs stay plain). watches through `serve --ledger` S4j (T129: due full runs queued, changes runs kept in serve and waiting while a run holds the source). Open: saved sources in ledger runs |
| 6 | T3 Durable delivery, remainder | the ledger is the authority and workers poll it (no broker yet); an outbox notifier only if a broker is chosen; findings written in bounded batches | F2, F3 (built), F16 against the ledger | none: the user chose no broker (2026-12-06, "go with your picks": workers keep polling the PostgreSQL ledger) | **Built** (no broker, by choice): fenced, replay-safe commits (F2, F3), per-part commits, findings in bounded statements (gap T119). No outbox notifier while there is no broker; occurrence history in objects is T17 |
| 7 | T7 Warm model and OCR pools | S7 worker roles read / extract / infer / publish; S8 batched GLiNER2 windows; OCR its own budget | `scan_document` identical; release gate equal (needs the local model) | **Stop** if the model is not provisioned on this machine: S8's release gate cannot run without it | Not started |
| 8 | T10 Result queries and coverage | S12 read models: summaries from commit events, keyset pages, objects and elements counted apart | page reads flat as findings grow 100x | none | **Part built**: S0 (web W135); the Findings page's sources scope counted and paged in SQL (gap T121); each source's figures kept when its run ends or a reviewer's mark changes them, the user's choice over per-commit summaries (gap T131, source_summaries, migration 0044); keyset pages for the Findings list (gap T132: `after` a row's id, `next_after`; the Findings page pages this way); the report's coverage with named denominators: objects apart from tables, columns as data elements, rows read of totals with estimates labeled, the listing apart (gap T140). Open: history manifests (with T17) |
| 9 | T17 Stage delivery and publication | result objects (Parquet) with a fenced manifest pointer, idempotent projections | F17 crash points | object store choice (D2); default S3-compatible (MinIO in tests) | Not started |
| 10 | T18 Partition semantics | global table evidence across parts before column priors (R37), stable row and cell anchors | F18: labels equal to one read under repartition | **Stop**: replaces S5a's sampled labels (the user's choice); needs the user to choose spool or second pass | Not started; Stop |
| 11 | T12 Migration and verification | a distributed mode switch, one owner per source generation, failure drills, reference comparisons | R29, F12 | none | **Built** (the user's choices, 2026-12-06: per job, file shares and S3 first): bulk discovery read only (T128), `serve --ledger` (T129), the per-job switch `ledger: true` (T130); one owner per source generation is the source lease, as in legacy mode; failure drills (T133: a worker killed, the database cut and restored mid-run, each run equal to a plain run; workers wait out a database that drops); reference comparisons for both kinds offered (T134: an S3 ledger run equal to a plain run, the connector's counters kept in a ledger run's summary). Other kinds join only when the user chooses them |
| 12 | T15 Expansion architecture | capacity profiles, cells and routing, partitioned operational tables, exact 64-bit counters, online drain | F13, F14 logically on postgres:16 | none for logical; shards are a deployment choice | **Part built**: 64-bit run and source counts (gap T141, migration 0045). Open: capacity profiles, cells and routing, partitioned operational tables, online drain, the API's representation past 2**53 |
| 13 | T20 Versioning, recovery, lifecycle | execution manifests pinned by hash, compatibility window, restore reconciliation, tombstones | F20 | recovery objectives (RPO, RTO) are the user's | Not started |
| 14 | T19 Access and content isolation | tenants and source scopes on claims, queries and exports; revocation; per-role worker identities | F19 | **Stop**: the tenant model and roles are product decisions | Not started; Stop |
| 15 | T8 Endpoint agents | S11: enrollment, signed updates, local scans, resource budgets, checkpoints | F6 | **Stop**: supported operating systems, signing keys, device management (D3, D11) | Not started; Stop |
| 16 | T11 Deployment and admission | infrastructure definitions, workload identities, GPU scheduling, autoscaling | manifests lint and kind-cluster checks only | **Stop**: cloud or on-premises, region, budget (D2, D6) | Not started; Stop |
| 17 | T1 Discovery and measurement, remainder | catalogue sizes and row estimates for tables and collections in `sources estate` | estate on test servers | **Stop**: measuring real sources needs the user to ask (no scan unless scheduled) | **Code built**: `sources estate` S1 (T111); catalogue row estimates and data bytes for SQL tables and MongoDB collections (T139). Open: real measurement is a Stop |
| 18 | T16 Expansion qualification | logical 2,000 TB and 4,000 TB profiles | F13 logical | **Stop**: sustained representative processing needs real infrastructure | Not started; Stop |
| 19 | T13 Representative rollout | the 1-5 TB pilot | none in code | **Stop**: real data, real infrastructure | Not started; Stop |
| 20 | T14 Full campaign and reconciliation | the campaign | none in code | **Stop**: real data, real infrastructure | Not started; Stop |
