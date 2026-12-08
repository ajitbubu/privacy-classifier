# Recommendation Infra

Distributed infrastructure and implementation specification for 500 TB through 2000 TB and beyond

| Field | Value |
|---|---|
| Specification version | 1.2 |
| Date | 2026-12-05 |
| Status | Proposed for implementation; requirements and work items are not built under this spec |
| Repository | ajitbubu/privacy-classifier |
| Review baseline | Commit ff083cd on feat/w129-dashboard-08a |
| Canonical source | docs/specs/recommendation-infra.md |
| Word companion | docs/specs/recommendation-infra.docx |
| Citation prefix | infra; examples are infra R4, infra D2, infra T3 and infra F1 |

## 1 Purpose and recommendation

Process an initial approximately 500 TB distributed across laptops, filesystems, MongoDB, SQL databases, SaaS platforms and historical web logs as quickly as source access, available compute and detection quality permit. The architecture shall support expansion to at least 2000 TB, equivalent to 2 PB, and larger campaigns without redesigning connector or task contracts. Establish an initial baseline while continuing to capture new changes. Keep a central inventory and dashboard, and place collectors and processing workers near the data inside each permitted network or region.

Use independently scalable pools for source reads, document extraction, optical character recognition (OCR), model inference and result ingestion. On AWS, use an existing Kubernetes platform or Amazon EKS, SQS work queues, EC2 CPU and NVIDIA GPU workers, managed PostgreSQL and object storage. Existing equivalent infrastructure may satisfy the same contracts. Deploy local workers where content cannot leave a site or laptop.

The recommended initial capacity envelope is sixteen extraction nodes and eight GPU workers across the deployment, with capacity available to expand. These quantities are initial measurement inputs, not a fixed fleet for 2000 TB. Production sizing and any completion forecast must follow representative measurements. SaaS quotas, offline laptops, source bandwidth and OCR can dominate the elapsed time regardless of GPU count.

This specification authorizes a design for implementation. It does not represent a cloud purchase, a deployed cluster, a completed performance benchmark or a guarantee of a 24 or 72 hour scan.

## 2 Scope and operating assumptions

The baseline includes supported files and records reachable through configured connectors, historical logs up to a recorded cutoff, and the changes needed to reconcile that baseline. The system must report unsupported, inaccessible, encrypted, offline, excluded and failed content separately. Metadata inspection and sampling provide early findings but do not establish full content coverage.

Automatic redaction, source modification and bulk remediation are outside this initial discovery program. Existing review and redaction workflows remain available through their established authorization paths. Bulk discovery must not trigger an existing after scan transformation automatically.

The cloud provider, budget, permitted content movement, number of devices, source volume distribution, OCR proportion and required completion deadline remain open. Proposed defaults in this specification allow implementation planning to continue without treating those choices as approved production settings.

Use decimal units for capacity planning: 500 TB is 500 trillion source bytes and 2000 TB is 2 quadrillion source bytes. The volume target covers aggregate campaign data across many sources, not the size of an individual file or database record. Track compressed source bytes, expanded bytes, records, pages and extracted text separately. Database storage bytes, filesystem bytes and SaaS record estimates are different measurements and must not be added without recording their basis.

## 3 Repository evidence

The following observations describe the reviewed code. They are not claims that the proposed distributed features already exist.

| Component | Observed behavior | Consequence at scale |
|---|---|---|
| src/pii_app/worker.py | ScanWorker processes one scan at a time and files sequentially; a model is retained in the worker | Additional workers can serve independent scans but do not partition one large scan |
| src/pii_app/jobs/jobs.py | run_job materializes connector.list_assets and iterates assets sequentially | Discovery blocks processing and large inventories consume memory |
| src/pii_app/store/store.py | start_run obtains a fenced lease for the source | Parallel tasks need their own leases under a coordinating source run |
| src/pii_app/connectors/base.py | Base contract exposes list_assets and read returning bytes; some connectors additionally implement scan | A capability based streaming and partition contract is required |
| src/pii_app/connectors/sql.py | Full reads collect rows in memory and reject reads beyond MAX_CELLS, currently one million cells | Large tables cannot be fully scanned through the current path |
| src/pii_app/connectors/mongodb.py | Full reads build JSON lines in memory and reject content above MAX_BYTES, currently 10 MiB | Large collections require bounded streaming and partitioning |
| Remote file connectors | S3, SFTP, Graph and Drive paths include MAX_BYTES based reads or checks | Remote file handling does not inherit all upload streaming capabilities |
| src/pii_app/extract/core.py | Selected upload formats have a streaming path up to 2 GiB; other format and safety limits remain | Extend connector access to streaming without removing parser safeguards |
| src/pii_app/detectors/detect.py | GLiNER2 inference runs over overlapping windows individually | Benchmark compatible window batching while preserving offsets and results |
| src/pii_app/connectors/http.py | HTTP calls retry locally and cap Retry After waits at sixty seconds | A distributed provider budget and deferred retries are required |
| src/pii_app/jobs/watch.py | Local filesystem events are an acceleration signal with periodic reconciliation | A managed laptop fleet and durable log collection are additional work |
| deploy/k8s and deploy/helm | Existing deployments provide a foundation for scheduled jobs | They are not a measured distributed 500 TB deployment |

The connector modules cover filesystem, SFTP, S3, MongoDB, SQL, DB2 for i, SharePoint Online and Server, OneDrive, Microsoft 365 Mail, Google Drive, Salesforce, HubSpot, Outreach, Slack, Highspot, Firebase, SAP S/4HANA, SuccessFactors and SAP RFC. The SQL connector supports SQLite, PostgreSQL, MySQL, MariaDB, Oracle, SQL Server and SAP HANA through installed drivers.

Highspot, SuccessFactors and SAP RFC runbooks explicitly record that those implementations have not yet been validated against a real instance or system. Validate every connector actually used by the deployment, beginning with these sources. A connector module is not evidence of production account access or completeness.

## 4 Architecture and responsibilities

The control plane owns source registration, policy, scheduling, coverage, device enrollment, budgets and operator actions. A regional or site data plane owns credentials, source reads, temporary content, extraction and inference. Only permitted masked findings and operational metadata cross into the central control plane.

```mermaid
flowchart TB
    CP[Central identity policy registry and dashboard]
    LAP[Laptops] --> AG[Local endpoint agents]
    DB[SQL MongoDB and SAP] --> COL[Collectors near replicas or snapshots]
    SAAS[SaaS platforms] --> API[Workers sharing provider quotas]
    LOG[Historical and live logs] --> ING[Collectors with durable offsets]
    COL --> Q[Cell task ledger and per stage queues]
    API --> Q
    ING --> Q
    Q --> EXT[Extraction normalization and rules]
    EXT --> OCR[OCR when required]
    EXT --> GPU[Warm GPU inference workers]
    OCR --> EXT
    GPU --> RES[Resolution fenced publication and read models]
    AG --> RES
    RES --> CP
    CP -. coordinates .-> Q
    CP -. coordinates .-> AG
```

Each permitted boundary has its own queues and temporary content storage. Queue messages carry opaque task identifiers and references, never source credentials or raw personal data. Small workloads may execute extraction and inference in the same worker; the task and result contracts must also support separate pools.

The architecture decisions and complete stage contracts in section 14 refine this overview. OCR text returns for normalization and rule detection; it does not request OCR again. The operational task ledger is authoritative, while broker messages provide recoverable delivery. Cell result commits feed separately authorized read models for the dashboard and findings explorer.

A pipeline worker must load model artifacts locally and reuse them. Transporting an allowed work item between stages is separate from running detection. Detection itself retains the existing no outbound network behavior. A remote inference RPC must not silently replace the current local model adapter; introducing that mode would require an explicit amendment to the existing engine inference contract.

Laptops communicate outbound to their authorized controller. They do not expose a public inbound scanning service. An agent may use regional inference only when its source policy permits extracted content to leave the device; local processing is the default until that policy is set.

## 5 Infrastructure and capacity

### Initial deployment envelope

The following allocations are starting configurations for measurement. The CPU and GPU totals are deployment wide, not a mandatory allocation in every region. Split capacity according to source locality and permitted data movement.

| Component | Initial allocation | Scaling input |
|---|---|---|
| Application services | Three replicas at about 4 vCPU and 16 GiB RAM each | API latency and scheduled work volume |
| Site collectors | Two instances per substantial site, each 8 to 16 vCPU and 32 to 64 GiB RAM | Source bandwidth and allowed source concurrency |
| Extraction pool | Sixteen nodes, each 32 vCPU and 128 GiB RAM | Pending estimated extraction seconds and memory use |
| GPU pool | Eight single GPU workers; arrange capacity to expand to sixteen or more | Pending model windows, measured inference time and GPU memory |
| GPU candidate | NVIDIA L4; AWS g6.4xlarge has 16 vCPU, 64 GiB RAM and one 24 GB L4 | Measured GLiNER2 throughput and cost per processed unit |
| OCR pool | Independently scheduled workers using an explicit share of CPU capacity initially | Pending pages and measured seconds per page |
| Operational database | PostgreSQL primary and standby; begin load testing around 16 vCPU and 64 GiB RAM | Transactions, connection count, checkpoint writes and retained metadata |
| Work transport | Regional SQS queues on AWS, or an equivalent durable broker | Task age, stage backlog and provider budgets |
| Detailed results | Partitioned Parquet objects with committed manifests | Findings volume, retention and query requirements |
| Temporary data | Encrypted local SSD and permitted encrypted regional staging | Maximum admitted in flight bytes and retry duration |
| Laptop fleet | One signed agent per enrolled device | Device availability and configured resource budgets |

Keep coordinators and operational databases on dependable capacity. Use interruptible workers only after restart and replay verification. Request GPU quota and check regional capacity early; quota approval does not reserve capacity. Reuse existing Kubernetes or container infrastructure when doing so shortens deployment. AWS Batch remains an optional backfill executor behind the same task contracts, rather than a second mandatory scheduler.

Use private service connectivity, read only source identities and a secret manager. Size local storage for the maximum concurrent admitted tasks, including parser expansion and retry overlap. A separate full campaign staging copy is not required at either 500 TB or 2000 TB. Where a restored database snapshot is selected, account for its storage and restore time explicitly.

For on premises processing, retain the same worker and task contracts with local CPU and NVIDIA GPU servers, PostgreSQL and a durable local broker. A 25 GbE worker fabric with an appropriately sized backbone is a candidate to benchmark for large local backfills. Network selection must follow actual aggregate throughput and source constraints, not this topology alone.

### Throughput and completion estimates

| Baseline deadline | 500 TB GB/s | 2000 TB GB/s | 4000 TB GB/s |
|---|---|---|---|
| 30 days | 0.193 | 0.772 | 1.543 |
| 7 days | 0.827 | 3.307 | 6.614 |
| 72 hours | 1.929 | 7.716 | 15.432 |
| 24 hours | 5.787 | 23.148 | 46.296 |

These values are arithmetic lower bounds for reading each volume once, in decimal gigabytes per second. Reading 2000 TB in 24 hours alone requires approximately 185.2 Gbit per second of aggregate payload bandwidth; in 72 hours it requires approximately 61.7 Gbit per second. They exclude expansion, repeated reads, parsing, model inference, OCR, retries and unavailable sources. Source request overhead can dominate small files. OCR must be sized in pages per second, database reads in records and bytes per second, and model inference in actual model windows or text units per second.

Estimate each stage separately using its measured work units, effective worker throughput and available worker time. The completion lower bound is the slowest of source access, extraction, OCR, inference, result ingestion and required change reconciliation. Add measured retry and tail behavior before publishing a forecast. Do not divide source bytes by GPU throughput measured on extracted text.

Run a stratified 1 to 5 TB pilot, or an equivalent representative record and page sample, across all significant source classes. Include small files, large files, scans, long tables, compressed logs, languages, malformed inputs and realistic throttling. Process available baseline work while benchmarking; do not wait for every connector to finish onboarding.

### Expansion to 2000 TB and larger campaigns

500 TB is the initial deployment profile. At least 2000 TB is a required supported design profile. A 4000 TB profile shall exercise the extension path beyond that minimum. Campaign size, partitions, worker counts, queue routes and metadata placement shall be configurable; neither 500 TB nor 2000 TB shall be a hard coded aggregate limit. Existing per file, record and parser safeguards still apply.

Scale through independently routed processing cells within permitted boundaries. A cell comprises source readers, stage queues, worker pools, bounded staging and partitioned operational state. Begin with one cell where practical and add cells as source count, request rate, metadata volume or locality requires. A large source must be splittable across cells when its access rules allow it; locality alone must not force one oversized source through a single worker.

The central management service shall query paginated registries and precomputed summaries rather than process every task heartbeat or finding. Route task leasing, checkpoints and high volume commits to the owning cell. Partition operational tables and history by stable campaign, tenant, source and time identifiers; add database shards or cells before measured connection, I/O, lock or storage thresholds are reached. PostgreSQL primary plus standby is the initial operational layout, not a permanent requirement for one database to hold all task state.

Measure object, record, task and finding cardinality independently from bytes. Two datasets of 2000 TB can have very different metadata costs. Capacity worksheets shall include these counts, source read budgets, change rates, retained history, staging expansion, result writes and recovery duration. At the same deadline, 2000 TB requires four times the aggregate work of 500 TB only when the work mix is identical; this does not guarantee linear worker scaling.

For every expansion, select worker and cell counts from measured stage throughput, actual scaling efficiency and downstream headroom. Support online addition and draining of workers and cells, with task ownership transfers fenced by generation. Existing baselines must resume without a global restart or an unnecessary rescan. Set resource and budget ceilings high enough for the selected profile only after capacity qualification.

Growing beyond 2000 TB requires a new capacity qualification at the requested volume and deadline, not a change to connector semantics. Logical scale simulation verifies counts and scheduling; representative sustained data path tests verify measured throughput. Neither alone proves that a full physical 2000 TB scan has completed.

## 6 Functional and reliability requirements

Every requirement in this section starts as Not built under this spec. Each acceptance statement is part of the implementation contract. Existing capabilities may be reused, but a requirement is complete only when its distributed behavior is verified.

### R1 Processing boundaries

The scheduler shall assign every source, task, credential and staging reference to an explicit tenant and permitted processing boundary. Workers shall reject work outside their assigned boundary. Extracted laptop content shall remain on the device unless an explicit source policy permits regional processing.

Acceptance: a task addressed to a worker in a different boundary is rejected without source access, content transfer or credential disclosure.

### R2 Baseline manifests

A baseline shall record its source scope, inventory generation, configuration fingerprint and per source cutoff or consistency method. A mutable source without a stable snapshot shall declare its consistency limits and use a change reconciliation strategy where available.

Acceptance: a resumed baseline uses the same recorded scope and cutoff; new live logs do not increase the historical baseline indefinitely.

### R3 Streaming discovery

Discovery shall emit bounded pages of durable tasks before enumerating the entire source. Discovery cursors shall advance only after their tasks are committed or durably scheduled. Persist an enumeration complete marker for each partition.

Acceptance: scanning starts while discovery is still running, and a restart neither loses a discovered page nor requires the complete inventory in memory.

### R4 Partition planning

The planner shall split work into independent files, record key ranges, supported SaaS partitions or log segments. Partitions shall preserve record and parser boundaries, support skewed workloads and avoid giant OFFSET queries. A format requiring whole file parsing shall use bounded seekable staging rather than arbitrary byte splitting.

Acceptance: the union of partitions equals the synthetic baseline manifest, with no missing records; oversized partitions can be subdivided without duplicate authoritative results.

### R5 Task leases and fencing

Each runnable partition shall have its own lease, generation and heartbeat beneath a source coordinator. Result commits shall check the active task generation and baseline identity. A stale coordinator or worker shall not finish another generation's work.

Acceptance: kill a worker after partial progress, reclaim its task and reject a later commit from the stale worker. Source coordination shall allow several valid task leases concurrently.

### R6 Replay and acknowledgement

Task execution shall tolerate duplicate and out of order delivery. Authoritative task completion and result visibility shall be committed before broker acknowledgement. A transactional outbox or equivalent reconciliation shall close database and broker publication gaps.

Acceptance: crashes before and after result commit and before acknowledgement produce one logical committed result without missing work.

### R7 Run aggregation and deletion

A coordinator shall aggregate task outcomes and reconcile inventory only after discovery and all required tasks have settled. A partial partition or failed listing shall not mark unseen assets or findings as removed. Pause and cancel shall propagate to child tasks at bounded checkpoints.

Acceptance: one failed partition preserves prior findings for its unread scope; successful siblings remain visible, and the baseline remains partial.

### R8 Bounded streaming contracts

Connector adapters shall expose capability discovery, resumable inventory, partition planning and bounded record or content streams. Legacy connectors may use an explicitly limited adapter until migrated. Workers shall apply backpressure and incremental result persistence.

Acceptance: processing a synthetic dataset larger than worker RAM stays within configured memory, staging and in flight limits, without materializing a complete collection or findings list.

### R9 Large files and parsing limits

Remote file readers shall support streamed downloads, source version checks, seekable staging when required and format appropriate extraction. Keep parser isolation, memory, time, page, pixel and decompression limits. Introduce configurable bulk limits with explicit coverage reporting rather than raising global constants indiscriminately.

Acceptance: supported files above the old remote read cap are fully scanned within configured limits; unsupported or over limit files receive an explicit coverage outcome, never silent truncation.

### R10 SQL and relational sources

SQL readers shall stream bounded rows using indexed key ranges, native partitions or a verified engine export path. Prefer dedicated replicas or restored snapshots. Handle composite keys, null boundaries and keyless tables explicitly. Throttle reads using database health and replica lag, and avoid mandatory exact COUNT queries on huge tables.

Acceptance: a table beyond the existing cell cap completes with bounded memory; range edges appear once in authoritative coverage; source writes remain disabled. A keyless table declares its verified fallback or blocked status.

### R11 MongoDB and document sources

MongoDB readers shall stream bounded document batches and partition using compatible indexed identifiers or shard keys. Mixed identifier types require a tested ordering strategy. Preserve binary field exclusions as partial coverage. Record the snapshot or reconciliation method and persist change positions durably.

Acceptance: a collection larger than 10 MiB completes without whole collection serialization; inserts, updates and deletes during the baseline are reconciled or explicitly reported as a consistency gap.

### R12 Shared provider budgets

SaaS workers shall coordinate request and concurrency budgets at all applicable provider, application, tenant, user, resource and method scopes. Honor the full Retry After interval, including supported date values. Persist deferred retries instead of holding a worker asleep; use backoff with jitter when no interval is supplied.

Acceptance: two workers share one configured allowance; neither retries before the provider's requested time, including intervals above sixty seconds. Retry exhaustion produces an actionable deferred or failed outcome.

### R13 Credential lifecycle

Workers shall obtain short lived, scoped credential references at execution time. Serialize refresh of rotating OAuth tokens per credential identity and update stored token versions atomically. Queue messages, logs and task manifests shall not contain secrets.

Acceptance: concurrent Outreach token refresh requests do not invalidate each other's token state; replayed tasks resolve current credentials without exposing them.

### R14 SaaS baseline and changes

Use provider supported bulk reads, durable pagination and change tracking where available. Add Graph delta and Drive change feeds for supported resources, Salesforce bulk query for supported objects and durable modified watermarks elsewhere. Track deletes, permission changes, cursor expiry and partial API scope.

Acceptance: pagination restart, expired change cursor, removed access and deleted records have explicit tested outcomes. Unsupported bulk or delta capabilities use a declared fallback, not an assumed API.

### R15 Endpoint agents

Managed agents shall support authenticated enrollment, signed updates, outbound control connections, encrypted local checkpoints, scheduled scans and CPU, memory, disk, network and battery budgets. Track offline devices and resume work after reconnection. Protect controller credentials and prevent arbitrary remote command execution.

Acceptance: disconnect and restart a device mid scan; progress resumes without lost committed coverage. An offline device remains outstanding and a cross device task cannot access its files.

### R16 Historical and live logs

Log ingestion shall support durable file identity and offsets or broker partition offsets, record boundary preservation, rotation, truncation and supported compressed archives. Separate baseline backfill from live traffic and reserve capacity for both. Acknowledge input only after durable acceptance and respect provider or stream retention.

Acceptance: rotate and truncate a growing log, replay offsets and restart during decompression; synthetic records are accounted for without gaps. Backfill can complete while new events continue arriving.

### R17 Model batching

Model workers shall load pinned artifacts once per process and batch compatible windows within measured memory and latency budgets. Preserve overlapping windows, segment offsets, labels, thresholds, merge rules and provenance. Split or retry a batch safely on GPU memory exhaustion.

Acceptance: compare against the existing adapter on golden and benign corpora; precision and recall gates pass and positional references remain correct. No raw text appears in telemetry or error payloads.

### R18 OCR routing

Extraction shall route pages requiring OCR to a separate capacity budget and record OCR coverage. Avoid forced OCR of usable digital text unless the scan configuration requests it. Benchmark engine, language and CPU or GPU settings on representative pages.

Acceptance: mixed digital and scanned PDFs preserve page identity and offsets, failed OCR pages remain partial, and OCR saturation does not exhaust extraction workers.

### R19 Detection quality

Keep existing release evaluation, policy and privacy gates. A rule miss shall not automatically suppress model scanning of contextual personal data. Sampling, metadata inspection, quantization or reduced model coverage shall not silently replace the configured full scan.

Acceptance: distributed, batched and replayed results pass the release gates and a differential comparison with the supported single worker reference. Intended numerical tolerance or nondeterminism is documented and evaluated before adoption.

### R20 Reuse and deduplication

Reuse content results only within the same allowed tenant and security boundary and compatible extractor, model, labels, policy and normalization versions. Keep separate location, permission and review metadata for every occurrence. Cheap change tokens may skip unchanged assets under existing semantics, but are not sufficient proof for cross location content reuse.

Acceptance: identical approved content avoids repeated inference; changed policy or model invalidates the cache; no result is reused across tenants. Content hash calculation is included in measured I/O cost.

### R21 Content and metadata protection

Queue payloads shall contain opaque references. Raw content and source locators requiring confidentiality shall remain in permitted storage with scoped access and encryption. Preserve keyed fingerprints and locator masking. Temporary staging shall have configured size, access, lifetime and deletion controls; detection workers shall not make outbound model service calls.

Acceptance: inspect queue payloads, logs, metrics, exceptions and result exports using planted synthetic values; prohibited raw values and credentials are absent. Expired temporary objects are reclaimed, including after a crash.

### R22 Result persistence

Persist task results in bounded commits with stable identities. Keep operational state, review decisions and summaries in PostgreSQL. Store detailed occurrence history in partitioned objects with committed manifests and an authorized query path. Late events and replay shall not double count summaries or overwrite newer authoritative results.

Acceptance: a partial object upload is not visible as a complete result; replay does not increase counts; review decisions survive compatible rescans and remain scoped to their finding identity.

### R23 Baseline consistency

Each connector shall declare snapshot, versioned object, baseline plus change reconciliation or best effort consistency. Do not hold an unbounded database transaction for a multiday scan. Persist changes before expiring source history can remove them; an expired cursor or missing history shall trigger explicit recovery or a new baseline.

Acceptance: concurrent source edits, lagging replicas, source history expiry and snapshot expiry cannot produce a successful full coverage claim without a valid recovery path.

### R24 Coverage and completion

Report discovered and read assets, records or ranges, data elements, pages, failures, partial reads and outstanding devices using clearly named denominators. Preserve the current distinction that database columns are data elements while files, collections and mailboxes are objects. Show inventory enumeration completeness separately from content coverage.

Acceptance: a skipped column, binary exclusion, sampled collection, failed page or offline device prevents a full coverage claim for its required scope. Estimates remain labeled estimates.

### R25 Autoscaling and admission

Scale stages from backlog age and estimated work, not task count alone. Cap workers by source health, provider quotas, GPU capacity, connection budgets and downstream throughput. Bound staged bytes and total in flight work; isolate malformed or expensive tasks.

Acceptance: under an artificial downstream slowdown, upstream processing remains bounded; a hot source does not starve other admitted sources; scaling stops at configured resource and cost limits.

### R26 Observability and forecasting

Emit per source and stage bytes, records, OCR pages, model windows, queue age, retries, task attempts, throughput, GPU utilization, memory, replica lag and measured cost units. Avoid high cardinality raw locators in metric labels. Forecast completion from remaining work and effective observed rates, showing blocked source tails separately.

Acceptance: injected source, OCR, GPU and persistence bottlenecks are distinguishable on the dashboard. A forecast does not imply completion for devices or accounts that are unavailable.

### R27 Deployment and recovery

Define infrastructure and worker deployment declaratively. Separate service accounts, secrets and network permissions by role and boundary. Test worker interruption, coordinator failover, database restore and artifact availability. Keep model loading offline after provisioning.

Acceptance: a worker node interruption loses no committed coverage; a restored control database reconciles its task and object manifests before resuming. Record recovery time and recovery point outcomes.

### R28 Cost controls

Every bulk campaign shall declare resource ceilings, temporary storage bounds and a cost reporting model. Include compute, OCR, database replicas or restores, object requests, retention, transfer, network gateways and retries. Activate a deployment budget before production scale out; no dollar estimate is a requirement until region and rates are selected.

Acceptance: reaching a configured ceiling stops new admissions safely while committed work and recovery state remain accessible. Operators can attribute usage to a campaign and source class.

### R29 Migration and compatibility

Introduce distributed mode behind an explicit configuration choice and migrate connectors incrementally. Preserve existing CLI, API, review, privacy and source lease semantics for legacy mode. Keep bulk discovery read only and prevent automatic after scan transformations.

Acceptance: the legacy regression suite passes; enabling and disabling distributed scheduling does not let both modes own the same source generation or repeat an authorized transformation.

### R30 Spec traceability

Code implementing a requirement shall cite its infra ID, and tests proving it shall cite the same requirement or its acceptance scenario. The repository citation checker shall resolve infra IDs. Work items shall remain unchecked until evidence is recorded. Extend status enforcement when implementation status begins to be tracked automatically.

Acceptance: an unknown infra citation fails CI, known IDs resolve, and implementation work records requirement links, verification results and any approved departures in this spec.

### R31 Aggregate scale profiles

The system shall support campaign profiles of 500 TB, at least 2000 TB and larger configured volumes through horizontal expansion. Aggregate volume shall not be limited by fixed fleet counts, a single in memory inventory or a hard coded 2000 TB ceiling. Preserve per asset safety limits and all detection, privacy and coverage semantics.

Acceptance: configure 500 TB, 2000 TB and 4000 TB logical profiles without changing connector or task code. Report the resources and validation evidence required for each; never interpret an accepted configuration as a completed physical scan.

### R32 Distributed operational state

High volume task leasing, heartbeats, checkpoint writes and result commits shall be partitionable across processing cells and operational database shards. Central management shall consume paginated inventory and aggregated status. Avoid a global campaign row lock or a scan of all tasks on each update. Partition routing shall identify its owning boundary and generation.

Acceptance: distribute a campaign across at least two cells, isolate a cell failure and continue unrelated work. Draining a cell transfers unfinished ownership without losing committed results; central status remains consistent without fetching every task.

### R33 Cardinality and numeric accuracy

Capacity, persistence and APIs shall handle byte totals, record counts, offsets and finding counts beyond 32 bit ranges without overflow. Use suitable database numeric types and exact serialization; values beyond a client's exact integer range shall use a documented decimal representation. Bound page sizes, index growth, connection pools and metric cardinality independently of campaign bytes.

Acceptance: round trip totals for 2000 TB and 4000 TB, counts above 2 to the power of 31, and values above 2 to the power of 53 through storage and APIs without rounding. Unsupported numeric limits fail explicitly. Inventory tests include both many small objects and fewer large objects at equivalent aggregate volume.

### R34 Expansion qualification

Before declaring a 2000 TB or larger profile production supported, verify logical scheduling and metadata cardinality at its target profile, sustained representative end to end throughput, scaling efficiency, backpressure, recovery and budget controls. Include concurrent change traffic and result ingestion. Record measured, simulated and extrapolated evidence separately, with source constraints and a chosen deadline.

Acceptance: at minimum qualify a 2000 TB profile and exercise a 4000 TB logical extension. Demonstrate adding and draining capacity during an active baseline with stable coverage. Publish measured limits and resource requirements; a full physical scan claim requires an actual completed scan and reconciled coverage for that volume.

### R35 Durable stage execution

Represent each required pipeline stage and dependency in the owning cell's durable task ledger. Queue messages shall be recoverable notifications, not the only record of outstanding work. An outbox and reconciler shall republish eligible work after message expiry or delivery failure. Store long deferred retries with a next eligible time and split or checkpoint tasks before broker visibility limits. Poison work shall have an explicit quarantined outcome and bounded redrive.

Acceptance: expire or remove delivery messages, restart the dispatcher, and delay a source beyond broker retention; required work remains discoverable and resumes once eligible without duplicate logical completion.

### R36 Publication and read model consistency

Publish bounded immutable result objects, verify their identity and checksum, and commit a fenced manifest pointer and outbox event in the owning database transaction before acknowledging work. Readers shall use committed pointers, not object listings. Build summaries and indexed current finding views from idempotent commit events. Accept an authoritative asset generation only after its required partitions and semantic reduction complete; keep partial progress visible separately.

Acceptance: inject crashes at object upload, database commit, event publication and read model update. Readers see a complete committed generation or the previous valid generation, never a mixture. Replayed events do not inflate counts, resurrect deleted data or clear unread findings.

### R37 Semantics across partitions

Preserve stable row, cell, page and span identities independently of task boundaries and delivery attempts. For tables, aggregate unique settled evidence and non null denominators across the declared read scope before applying column priors to review band findings. Review band findings shall not supply evidence for their own prior. Select bounded encrypted spooling or a second pass against the same stable snapshot before admission; account for its storage or repeated read cost.

Acceptance: repartition and reorder a synthetic table whose local partition ratios disagree with its global ratio. Final column labels and resolved findings match the supported single worker reference, including nulls and duplicate deliveries. Staging exhaustion cannot deadlock a table waiting for its own remaining partitions.

### R38 Authorization and revocation

Enforce tenant, role, source scope and permitted processing boundary on work claims, queries, previews, exports and review mutations. Resolve sensitive locators within their owning boundary. Apply source permission changes and access revocation to current views, cached results and future work. Export requests shall use an authorized snapshot and an audited manifest.

Acceptance: cross tenant and unauthorized source queries return no findings or counts. Revoking a source prevents new claims and further reads after the configured authorization expiry; cached views and in progress exports follow the recorded revocation policy.

### R39 Isolated processing and encrypted staging

Separate source readers, parsers, model workers and result publishers by workload identity and minimum access. Parser children shall receive access only to their current object, with no source credentials, storage master key or general network access. Preserve application encrypted seekable storage with in memory decryption for document stages; encrypted disks alone shall not silently replace the existing no plaintext file storage contract.

Acceptance: a hostile synthetic document cannot reach source secrets or another staged object. Crashes and GPU memory errors leave no plaintext stage files, crash dumps or content in logs. Any format that cannot meet these constraints has an explicit unsupported outcome or a separately specified policy exception.

### R40 Versioned execution contracts

Pin extractor, connector, model, adapter, label, policy, normalization and task schema versions in the campaign execution manifest. Validate artifact hashes before workers become ready. Support a declared compatibility window during rolling upgrades, and reject incompatible work with a recoverable outcome. Changing a release shall create a new execution generation rather than mutate running task semantics.

Acceptance: mix old and new workers, withdraw an artifact and replay an earlier task. Workers do not substitute an unpinned model or apply a newer policy silently; compatible work continues and incompatible work remains accounted for.

### R41 Bounded autonomy and recovery

Cells shall continue already admitted work during a control plane interruption only while cached authorization, policy and budget grants remain valid. Pause new admissions when those grants expire. Define recovery point and recovery time objectives per component before production, and test restores of cell state, manifests, artifacts, change checkpoints and review decisions. Fence restored ownership before replay.

Acceptance: interrupt central management, fail a cell and restore a database older than recent result objects. Resume only after manifest and task reconciliation, preserve unrelated cell progress, and report actual data loss and recovery duration against configured objectives.

### R42 Retention and deletion lifecycle

Apply separate retention classes to staged content, source mappings, current findings, history, review decisions, audit events and backups. Revoke query access before asynchronous deletion, propagate tombstones to projections and caches, and track cleanup to completion. Invalidate derived caches when their source, policy or retention state changes. A replay or restore shall reapply deletion state before serving data.

Acceptance: expire a campaign and delete a source during active processing, then replay old events and restore a backup. Expired data does not reappear in authorized views; cleanup status and any backup expiry window remain explicit and auditable.

## 7 Connector implementation profiles

### Files laptops and mounted shares

Reuse filesystem extraction in a managed agent or site collector. Enumerate directories incrementally, preserve file identity and versions, reject symlink escapes and detect changes during reads. Use operating system notifications to accelerate changes while retaining periodic reconciliation. A device that is asleep, disconnected or denied access remains an outstanding source. Scan locally unless its content transfer policy allows regional processing.

### Relational databases and DB2 for i

Partition by indexed primary or composite keys, native database partitions or verified exports. Record range boundaries without exposing sensitive keys in central metadata. Choose consistent restored snapshots or replicas with a declared reconciliation strategy. Avoid whole table materialization, sorting by random values for full reads and giant OFFSET scans. Keyless tables require a tested engine specific path. Retain explicit skipped binary column coverage and read only credentials.

### MongoDB and Firebase

Stream records into bounded extraction documents and preserve field paths. Validate indexed range planning against actual key types and sharding. For MongoDB, secondaryPreferred may still read a primary; a deployment requiring secondary only reads must configure and verify that separately. Establish change capture before the baseline where supported. Firebase collection discovery also needs a coverage review because current nested collection probing is bounded; do not infer that all nested data was inventoried from a successful top level probe.

### Microsoft 365 and Google Drive

Use durable inventory pages for drives, folders and mailboxes, stable identifiers, conditional or version checked downloads, and resource supported delta feeds. Reconcile removed files, changed access and expired cursors. Google native document exports and mail attachments retain format specific coverage limits. Coordinate token refresh and tenant budgets across workers.

### CRM and collaboration SaaS

Salesforce should use supported bulk query for large record baselines and retain a separate files path. HubSpot and Outreach should stream supported object pages or batches with durable watermarks. Slack should partition historical reads by channel and time window while coordinating workspace and method budgets. Validate app scopes, retention access and provider limits. Use permitted exports when they provide a faster complete baseline; export preparation and delivery time count toward completion.

### SAP and Highspot

Prefer supported OData filters, stable keys, bulk exports and delta mechanisms where available. SAP RFC ROWSKIPS paging over changing tables does not establish stable snapshot coverage; select a supported consistency method before claiming a full baseline. Validate SuccessFactors authentication and effective dated entity scope. Validate Highspot listing, download, access and version behavior against a real permitted account before scaling it.

### Object storage SFTP and logs

Use object inventory or paginated listing plus change events and periodic reconciliation. Treat ETags as provider change tokens, not universal content checksums. Add streaming and retry safe downloads with version checks. Plain logs can be divided at record boundaries; compressed logs need format aware decompression or supported indexes before parallel splits. Integrate an existing log pipeline when available, preserving its offsets and retention contracts. Alert sinks named syslog or CEF do not constitute log ingestion connectors.

## 8 Proposed interfaces and state

### Connector capabilities

A proposed ConnectorV2 surface comprises capabilities, discover_page, plan_partitions, stream_records or open_content, and read_changes where supported. This names responsibilities, not a mandatory final Python signature. Every capability shall declare resume support, consistency mode, partition kinds, source limits and coverage exclusions. A compatibility adapter may call the current list_assets and read or scan methods only inside declared size limits.

### Durable entities

| Entity | Required state |
|---|---|
| Campaign | Tenant, policy, scope, desired deadline, resource ceiling, budget and campaign status |
| Capacity profile | Target source bytes, object and record estimates, task and finding cardinality, change rate, deadline, measured stage rates and qualification evidence |
| Processing cell | Boundary, cell identity, operational shard, queue routes, resource budgets, admission thresholds and generation |
| Baseline | Campaign, source, cutoff, inventory generation, consistency method and configuration fingerprint |
| Partition | Stable source identity, partition kind, encrypted or opaque range reference and enumeration state |
| Task | Baseline, partition, stage, input version, idempotency key, state, attempt, lease generation, heartbeat and checkpoint reference |
| Credential reference | Boundary, secret identity, current version and refresh coordination state |
| Result commit | Task identity, input version, configuration fingerprint, generation, manifest and committed counts |
| Change checkpoint | Source, feed position, durable capture position, applied position and history expiry state |
| Agent | Device identity, enrollment, permitted roots, capabilities, availability and last committed checkpoint |
| Execution manifest | Immutable connector, parser, model, adapter, label, policy and task schema versions with hashes |
| Stage object | Owning boundary, encrypted object reference, input version, integrity data, expiry and cleanup state |
| Projection checkpoint | Cell, ordered commit position or deduplicated event identity, applied generation and view freshness |
| Authorization grant | Tenant, source scope, worker identity, policy version, budget allowance, expiry and revocation generation |
| Deletion record | Source or campaign scope, tombstone generation, affected stores, cleanup status and backup expiry policy |

Use explicit task states such as pending, leased, running, retry_wait, succeeded, failed, blocked and cancelled. A pause is a campaign or task control condition that prevents new work and stops active work at a safe checkpoint. Preserve a separate outcome for partial content coverage even when task execution itself succeeded.

The logical idempotency key shall incorporate tenant, source, baseline or approved reusable input identity, partition, input version, extractor and detector configuration, and stage. Keep delivery attempt separate from identity. Lease fencing is additionally required because an idempotency key alone does not prevent stale writes.

Proposed APIs cover campaign creation and status, partition and task listing, pause and resume, bounded retry, coverage export and agent enrollment. Endpoint paths and wire schemas shall be defined with the implementing work item. Operators must be able to filter by boundary, source, stage and failure reason without exposing raw content.

## 9 Decisions and unresolved inputs

| ID | Decision or input | Current position |
|---|---|---|
| D1 | Processing topology | Recommend central management with regional or site processing |
| D2 | Cloud provider | AWS reference mapping; actual provider remains open |
| D3 | Content movement | Device or site local by default; regional transfer requires source policy |
| D4 | Initial capacity | Sixteen CPU nodes and eight GPU workers are provisional measurement inputs |
| D5 | Scan deadline | As soon as possible; no numerical SLA has been agreed |
| D6 | Budget | Open; select campaign ceilings and rates before production scale out |
| D7 | Completion semantics | Baseline scope plus declared reconciliation, with explicit partial and blocked coverage |
| D8 | Model quality | Existing release gates continue to govern optimizations |
| D9 | Findings query layer | PostgreSQL operational state and partitioned history; add a low latency analytical engine only if measured query needs require it |
| D10 | Source isolation | Prefer replicas or restored snapshots; each source owner must supply access and acceptable read limits |
| D11 | Fleet inputs | Device counts, supported operating systems, management tooling and availability windows remain open |
| D12 | Volume inputs | Per source bytes and records, average file size, OCR proportion, languages and ongoing change rates remain open |
| D13 | Required expansion | User requirement dated 2026-12-05: support at least 2000 TB and larger campaigns; qualify 2000 TB and exercise a 4000 TB logical extension |
| D14 | Delivery authority | Proposed: cell task ledger is authoritative and broker delivery is reconstructible |
| D15 | Table resolution | Proposed: global evidence reduction precedes final column prior resolution |
| D16 | Stage storage | Proposed: preserve application encryption and object scoped parser access |
| D17 | Read access and lifecycle | Proposed: enforce source authorization on all views and propagate revocation and deletion |
| D18 | Execution and recovery | Proposed: immutable execution manifests, bounded cell autonomy and tested restores |

D1 through D12 record recommendations and unresolved inputs rather than user approval of purchases or external data movement. Implementation may progress on interfaces and synthetic validation while deployment dependent choices remain unresolved. Record subsequent decisions here with their date and effect on requirements.

D13 establishes the required scale target. It does not select a cloud budget, numerical completion deadline or permission to move source content. Version 1.2 adds the architecture refinements in D14 through D18 and section 14 while retaining all earlier requirement and work item IDs. These decisions are proposed implementation defaults.

## 10 Implementation work items

All work items start unchecked. Complete each item only after its requirement and verification evidence is recorded. Dependency order does not establish calendar estimates.

- [ ] **T1 Discovery and measurement** — Inventory source classes and access, obtain representative samples, record source and model throughput, OCR share and source limits. Covers R2, R24, R26 and R28. Begin SaaS access validation and laptop enrollment planning early.
- [ ] **T2 Task model and coordinator** — Add baselines, partitions, task identities, coordinator aggregation, leases and source generation fencing. Covers R2 through R7 and R23. Depends on agreed contracts from T1.
- [ ] **T3 Durable delivery and persistence** — Implement outbox or reconciler, replay safe result commits, acknowledgement ordering and bounded findings writes. Covers R6, R8 and R22. Depends on T2.
- [ ] **T4 Streaming SQL and MongoDB** — Implement range planning, streaming reads, snapshot or reconciliation strategy and source health budgets. Covers R8, R10, R11 and R23. Depends on T2 and T3; prioritize the largest reachable database sources.
- [ ] **T5 Remote file streaming** — Connect remote readers to bounded and seekable extraction, source version checks and explicit bulk limits. Covers R8 and R9. Depends on T2 and T3.
- [ ] **T6 SaaS coordination** — Implement shared rate budgets, deferred retries, serialized OAuth refresh, durable pagination and supported bulk or delta readers. Covers R12 through R14. Depends on T2 and T3; account validation can begin during T1.
- [ ] **T7 Warm model and OCR pools** — Add compatible batching, stage routing, overlap and offset verification, memory recovery and measured OCR scheduling. Covers R17 through R19. Depends on T3 and a representative T1 benchmark corpus.
- [ ] **T8 Endpoint agents** — Build enrollment, signed distribution, local execution, resource controls and resumable checkpoints. Covers R1, R15 and R21. Prototype packaging and operating system support during T1; scheduling integration depends on T2.
- [ ] **T9 Log ingestion** — Implement historical manifests, rotation and truncation handling, durable offsets, decompression and separate live capacity. Covers R2, R16 and R23. Depends on T2 and T3.
- [ ] **T10 Result queries and coverage** — Implement committed history manifests, review compatibility, incremental summaries and distinct object and element coverage. Covers R7, R20, R22 and R24. Depends on T3.
- [ ] **T11 Deployment and admission** — Add regional infrastructure definitions, workload identities, secrets, network policy, GPU scheduling, resource budgets and stage autoscaling. Covers R1, R21 and R25 through R28. Depends on T2 and selected deployment decisions; quota discovery starts in T1.
- [ ] **T12 Migration and verification** — Add distributed mode selection, legacy ownership compatibility, discovery only safeguards, failure drills and reference comparisons. Covers R19, R23, R27, R29 and R30. Depends on the source classes selected for the first rollout.
- [ ] **T13 Representative rollout** — Run the 1 to 5 TB stratified pilot or equivalent representative sample, validate capacity and cost measurements, then progressively admit baseline partitions. Covers R19, R24 through R28. Requires the applicable T4 through T12 acceptance evidence.
- [ ] **T14 Full campaign and reconciliation** — Execute the reachable baseline, maintain live change capture, resolve blocked tails, reconcile inventory and publish final coverage. Covers R2, R7, R23, R24 and R26. Depends on T13 and operational source access.
- [ ] **T15 Expansion architecture** — Implement capacity profiles, processing cell routing, partitioned operational state, bounded central summaries, exact counters and online draining. Covers R31 through R33. Depends on T2, T3, T10 and T11; complete before qualifying a 2000 TB rollout.
- [ ] **T16 Expansion qualification** — Exercise 2000 TB logical scheduling and metadata loads, representative sustained processing, online expansion, failure recovery and a 4000 TB logical extension. Covers R31 through R34 and F13 through F15. Depends on T15, T20 and applicable connector and worker verification. Required before T14 admits a 2000 TB or larger campaign.
- [ ] **T17 Stage delivery and publication** — Implement the stage ledger, bounded dispatch, deferred scheduling, message expiry reconciliation, immutable object commit protocol and idempotent read models. Covers R35 and R36. Depends on T2, T3 and T10 and is required for the distributed rollout.
- [ ] **T18 Partition semantics** — Implement stable logical anchors, global table evidence reduction and a bounded spool or stable snapshot second pass. Verify OCR text follows normalization and rules. Covers R17 through R19 and R37. Depends on T4 and T7 and is required before full table scans are called equivalent.
- [ ] **T19 Access and content isolation** — Implement source scoped authorization, revocation, export manifests, separate worker identities, encrypted stage storage and object scoped parser grants. Covers R38 and R39. Depends on T8 and T11 for the deployed source classes.
- [ ] **T20 Versioning recovery and lifecycle** — Implement versioned execution contracts, bounded cell autonomy, component recovery objectives, restore reconciliation and retention tombstones. Covers R40 through R42. Depends on T15 and T17 through T19. Include its evidence in T16 qualification before a 2000 TB campaign is production supported.

The initial implementation sequence is T1, T2 and T3, followed by streaming SQL and MongoDB and remote file paths. Onboarding SaaS accounts and devices begins immediately alongside that work because access and connectivity often determine the final tail. Start processing validated partitions without waiting for every source to become available.

## 11 Verification scenarios and release criteria

Use synthetic data for automated tests and approved representative production data only within its permitted processing boundary. Retain requirement IDs with test evidence. No application behavior is implemented merely by adding this specification.

| ID | Scenario | Required evidence |
|---|---|---|
| F1 | Complete distributed baseline | Partition manifest and committed results reconcile to the synthetic reference dataset |
| F2 | Crash and duplicate delivery | No missing or duplicate authoritative findings across commit and acknowledgement failure points |
| F3 | Fenced takeover | Stale coordinator and worker commits are rejected after generation changes |
| F4 | Large source streaming | Oversized SQL table, MongoDB collection and supported remote file complete within configured memory and storage bounds |
| F5 | Provider throttling and refresh | Shared allowance, Retry After beyond sixty seconds, restart during wait and rotating token concurrency pass |
| F6 | Offline laptop recovery | Reconnection resumes committed work; outstanding coverage remains visible while offline |
| F7 | Log continuity | Rotation, truncation, decompression restart and baseline plus live replay have no unexplained gaps |
| F8 | Change reconciliation | Edits, deletes, access changes and expired history produce valid reconciliation or explicit incomplete status |
| F9 | Detection equivalence | Golden and benign release gates pass; offsets, overlaps and provenance survive batching and replay |
| F10 | Boundary and content protection | Cross boundary work fails; planted values and credentials are absent from prohibited outputs |
| F11 | Backpressure and cost ceiling | Slow persistence and exhausted source budgets bound staging, connections, work and spend admissions |
| F12 | Recovery and legacy behavior | Database restore and worker interruption recover; existing relevant regression checks and legacy scans pass |
| F13 | Aggregate volume and cardinality | 2000 TB and 4000 TB logical profiles schedule bounded work; large counters round trip exactly; metadata load reflects object and finding counts |
| F14 | Online expansion and cell failure | Add and drain cells during an active baseline, reject stale ownership and recover a failed cell without interrupting unrelated partitions |
| F15 | Capacity qualification | Sustained representative processing including live changes and result writes provides measured stage rates, scaling efficiency, resource requirements and an explicit volume and deadline forecast |
| F16 | Stage delivery recovery | Expired broker messages, long deferred retries and dispatcher restarts recover required work from the task ledger |
| F17 | Result publication | Every upload and commit failure point preserves one valid visible generation and replay safe summaries |
| F18 | Partition semantics | Global table priors, row identities, OCR rules and span offsets match reference results under repartition and replay |
| F19 | Access and content isolation | Revoked scopes stop reads and exports; parser and inference roles cannot access unrelated objects or credentials |
| F20 | Upgrade restore and deletion | Mixed versions, control loss, database restores and replayed deleted data obey execution, recovery and retention contracts |

A connector is ready for rollout when its applicable scenarios pass, its real account authentication and scope are verified, and its consistency and exclusions are recorded. A worker pool is ready when measured throughput and resource use support an admission ceiling and interruption recovery is verified. A campaign is ready when its scope, source policies, budget, capacity and completion method are configured.

A 2000 TB or larger production campaign additionally requires R31 through R34 and F13 through F15 qualification. Logical fixtures may represent aggregate byte totals without storing petabytes, but their report must identify simulated volume and actual processed volume separately. A recorded 4000 TB extension validates the expansion mechanism, not unlimited capacity or an unmeasured throughput promise.

Distributed production readiness also requires the applicable R35 through R42 and F16 through F20 evidence. Table scans must pass R37 before claiming that partitioned results preserve existing column resolution behavior. Define operational latency, queue age, source lag, recovery and budget objectives for the chosen deployment and verify them under concurrent baseline and live traffic.

A baseline may be reported as fully scanned only when enumeration is complete, every required partition has a committed full coverage result for the declared baseline method, required change reconciliation is complete, and no outstanding device, unread required scope or unacknowledged consistency gap remains. Otherwise publish an accounted partial result with reasons. Explicit exclusions remain visible and shall not be described as content scanned.

No global completion time is committed until measurements cover all material source classes and unavailable source tails. Publishing early findings is encouraged and does not change the completion criteria.

## 12 Risks and operational responses

| Risk | Operational response |
|---|---|
| SaaS export or API limits dominate elapsed time | Begin authorized baseline retrieval early, coordinate quotas, use supported bulk paths and forecast that source separately |
| Laptops remain asleep or disconnected | Enroll early, resume locally and keep device coverage outstanding |
| Source databases become overloaded | Use replicas or restored snapshots, monitor lag and latency, reduce admission automatically |
| Scan outlasts change or snapshot history | Durably capture changes from the start, monitor retention margin and explicitly rebaseline on a gap |
| OCR becomes the longest stage | Measure pages early, isolate OCR capacity and route only required pages |
| GPUs are unavailable or poorly utilized | Check capacity early, keep models warm, batch measured workloads and expand only when inference is the bottleneck |
| Findings volume overwhelms the operational database | Use bounded commits, partitioned history, incremental summaries and measured query isolation |
| Concurrent modes corrupt ownership or coverage | Fence source and task generations, retain manifest reconciliation and migrate behind explicit mode selection |
| Cost grows through transfer or staging | Enforce locality, bounded staging, campaign ceilings and source attributed reporting |
| More than 2000 TB overwhelms central state or metadata | Route task writes to cells, partition operational state, bound central summaries and qualify cardinality as well as bytes before expansion |

## 13 Sources and maintenance

Repository references are relative to this Markdown file. Recheck symbols and limits when implementation changes them.

- [Worker](../../src/pii_app/worker.py), [source runner](../../src/pii_app/jobs/jobs.py), [store and leases](../../src/pii_app/store/store.py), [connector contract](../../src/pii_app/connectors/base.py).
- [SQL connector](../../src/pii_app/connectors/sql.py), [MongoDB connector](../../src/pii_app/connectors/mongodb.py), [HTTP client](../../src/pii_app/connectors/http.py), [extraction](../../src/pii_app/extract/core.py), [detector](../../src/pii_app/detectors/detect.py).
- [Deployment](../../deploy/README.md), [engine contract](pii-engine-spec.md), [spec citation rules](README.md), [real service validation](../runbooks/real-service-tests.md).
- [Highspot validation](../runbooks/highspot.md), [SuccessFactors validation](../runbooks/successfactors.md), [SAP RFC validation](../runbooks/sap-rfc.md).

The following provider documentation supported the recommendations and was consulted on 2026-12-05. Revalidate limits, supported resources, regional availability and pricing during deployment.

- [Amazon EC2 G6 specifications](https://aws.amazon.com/ec2/instance-types/g6/).
- [Amazon EKS features](https://aws.amazon.com/eks/features/).
- [AWS Batch GPU jobs](https://docs.aws.amazon.com/batch/latest/userguide/gpu-jobs.html).
- [Amazon SQS standard queue delivery](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html).
- [KEDA AWS SQS scaler](https://keda.sh/docs/2.22/scalers/aws-sqs/).
- [Microsoft Graph throttling](https://learn.microsoft.com/graph/throttling) and [delta queries](https://learn.microsoft.com/en-us/graph/delta-query-overview).
- [Google Drive change tracking](https://developers.google.com/workspace/drive/api/guides/manage-changes).
- [Salesforce Bulk API query](https://developer.salesforce.com/docs/platform/api-asynch/guide/query-bulk-api-2-0.html).
- [MongoDB change streams](https://www.mongodb.com/docs/manual/changestreams/) and [snapshot read concern](https://www.mongodb.com/docs/manual/reference/read-concern-snapshot/).
- [Slack API rate limits](https://docs.slack.dev/apis/web-api/rate-limits).
- [SQS retention visibility and delay settings](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-configure-queue-parameters.html) and [visibility timeout behavior](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html).
- [S3 data consistency](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html) and [Kubernetes resource quotas](https://kubernetes.io/docs/concepts/policy/resource-quotas/).

Change requirements and decisions in this Markdown source first, then regenerate the Word companion from the same revision. Record implemented work, validation and departures here; do not edit the Word copy as an independent specification.

## 14 Complete architecture refinement

### Management and processing responsibilities

Use one logical management plane for identity, source registration, campaign policy, capacity profiles, artifact versions and operational views. Run several replicas for availability. It assigns bounded grants and records cell ownership; it does not handle every file, heartbeat or model request. Central services receive masked operational metadata permitted by each boundary, with authorization applied to counts as well as detailed findings.

A processing cell owns its task ledger, delivery queues, source quotas, worker pools, encrypted stage objects and result commits. Deploy cells near source networks and in permitted regions. Several cells may share a physical cluster at first, provided isolation, budgets and failure ownership are explicit. Give a large source multiple partitions and distribute them across eligible cells through generation checked routing.

Use the existing container and Python stack. The AWS reference remains EKS, SQS, EC2 CPU and L4 candidate GPU nodes, managed PostgreSQL and S3 compatible stage and history storage. Reuse an existing Kafka or other log pipeline when it already supplies reliable log ingestion. Kafka, a second workflow engine and a new distributed database are not mandatory starting dependencies. Add infrastructure when measurements identify a requirement that the current deployment cannot meet.

### Stage sequence and backpressure

Discovery creates durable inventory pages and partition tasks while the rest of the pipeline runs. The planner admits work using source health, provider budgets, remaining staged bytes and estimated stage cost. Keep distinct capacity budgets for interactive work, historical backfill and live changes so one class cannot starve the others. Set these budgets from measured objectives and adjust them with observed backlog age.

The complete processing sequence is discovery, partition planning, source read, isolated extraction, optional OCR, text normalization and rules, configured model inference, table evidence aggregation where needed, resolution, fenced publication and read model projection. Digital text and OCR text join before normalization and rule detection. A rules only profile may bypass model inference only through an explicit scan configuration. A negative rule result does not imply that model scanning can be skipped.

Each asynchronous stage uses a durable task and a stage specific delivery route. Messages contain opaque references to encrypted content or source partitions. Transfer bounded batches and reuse warm models; do not create a pod for every small file or attach a complete document to a queue message. Co locate compatible stages when that reduces overhead, while retaining their checkpoints and resource accounting.

Stop upstream admission when downstream staging or commit throughput is saturated. Split expensive partitions using measured work while preserving parser and record boundaries. A table requiring global priors must choose an encrypted spool sized for its admitted work or a stable snapshot second pass; it cannot consume all staging and then wait indefinitely for unread partitions needed by its own reducer.

### Task ledger and broker recovery

Persist planned work, stage dependencies, attempts, lease generation and next eligible time in the cell database. Publish only a bounded ready window through the transactional outbox. A reconciler detects eligible tasks without successful delivery and republishes them. Queue depth is an operational signal, not the authoritative amount of remaining work.

AWS SQS retention is at most fourteen days, visibility is at most twelve hours from receipt, and message delay is at most fifteen minutes under the consulted settings. Store long retry schedules and long campaign backlogs in the durable ledger, and checkpoint or split long running tasks. Recheck provider limits at deployment. Dead letter queues isolate repeated failures but do not remove them from required campaign coverage.

### Result authority and query paths

Workers write immutable bounded result objects under generation specific keys and verify their integrity. The database transaction checks the active lease and source version, commits the manifest pointer and outbox event, and advances task state. A crash before that transaction leaves an orphan object for cleanup. A crash after it causes replay of an already committed logical result. S3 object consistency does not make the object store and PostgreSQL one atomic transaction; the manifest protocol supplies that boundary.

Keep operational state, current finding indexes and review decisions in the owning PostgreSQL shard. Keep detailed historical occurrences in partitioned Parquet objects. Build central summaries and authorized current views incrementally from commit events. Expose a freshness or projection position so operators can distinguish committed work from views still catching up. Use keyset pagination for large current result lists and a query layer over partitioned history for exports and historical analysis.

Publish a new authoritative asset generation only after the required partitions and resolution steps complete. Streaming partial findings may appear earlier with an explicit provisional status. Subtract or replace a previous generation's aggregate contribution once, using commit identity and generation. A failed scan, sampled read, permission change or incomplete listing must not clear prior findings as if a complete rescan found nothing.

### Source consistency and semantic aggregation

Capture a baseline boundary and change position before scanning where the source supports it. Persist the change journal while baseline partitions run. Record captured and applied positions separately, process changes with stable identifiers, and reconcile deletes and permission changes after the baseline. Mutable sources without a supported consistent method retain an explicit best effort status. No distributed design can manufacture a source snapshot or history that the provider does not expose.

For SQL and table shaped SaaS, preserve unique row and cell evidence across partitions. Aggregate settled hits and non null denominators over the same declared read scope as the reference classifier, then resolve uncertain findings with the resulting column priors. Record sampled profiling separately from full scope profiling. A change to profiling scope or resolution semantics requires a new version and release evaluation rather than silently substituting per partition labels.

### Worker access and data lifecycle

Source readers obtain narrowly scoped credentials from the boundary's secret service. Parsers receive one encrypted object's access grant and run with bounded resources. Inference workers receive permitted text batches and pinned artifacts without source credentials. Publishers receive result commit permissions. Deny unnecessary network egress and preserve the engine's local inference contract.

Treat filenames, database keys, source mappings and extracted text as potentially sensitive. Preserve masked central locators and keyed fingerprints; use application encrypted stage objects with in memory decryption. Apply separate retention to temporary content, current state, history, audit and backups. Revocation stops access promptly, while tombstones coordinate asynchronous cleanup and prevent replay from resurrecting deleted views.

Cells may continue admitted work while their authorization and budget grants remain valid during a management outage. When those grants expire, stop new claims safely. Test cell loss, broker expiry, partial object writes, database restore, model version skew and deleted data replay. Record actual recovery outcomes against the deployment's chosen objectives before declaring a capacity profile ready.

### Rollout and performance decisions

Start source access validation, laptop enrollment and log retention checks immediately. Calibrate the data path with a small representative CPU and GPU subset, then admit more work toward the sixteen CPU node and eight GPU worker initial envelope as measurements and budget allow. This avoids treating an unmeasured GPU count as a completion promise while source onboarding proceeds.

Implement the durable partition ledger and streaming SQL, MongoDB and remote file contracts first. Introduce stage publication and semantic reduction before calling distributed results authoritative. Add agent rollout, SaaS quota coordination, access isolation and lifecycle recovery for the source classes entering production. Then qualify the 2000 TB profile, exercise the 4000 TB extension and increase cells or workers at the limiting stage.

For each proposed expansion, record source throughput, OCR pages, model windows, result writes, object and finding cardinality, projected duration and total cost. At 2000 TB, a 72 hour read requires at least 7.716 GB/s and a 24 hour read requires at least 23.148 GB/s before processing overhead. Reserve capacity for ongoing changes and recovery; SaaS allowances and offline devices remain separate forecast tails.
