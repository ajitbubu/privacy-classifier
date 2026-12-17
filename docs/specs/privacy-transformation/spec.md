# Data Safeguard — Privacy Transformation Integration Specification

**Target:** `ajitbubu/privacy-classifier` · `main` · reviewed 2026-12-09  
**Status:** Proposed architecture; no repository changes made.  
**Scope:** Extend existing data discovery, PII classification, redaction, and SQL copy capabilities with anonymization candidates, suppression, aggregation, synthetic data, tokenization, pseudonymization, and encryption.

## 1. Executive decision

**Extend the current Python/FastAPI + React/Vite repository. Do not introduce a parallel Next.js application or duplicate discovery pipeline.** The repository already has a sophisticated set of redaction writers, a working tokenization vault, keyed pseudonymization and hashing, generalization, policy evaluation, approval and re-scan verification, and SQL transformed copies. New transformation operations must integrate with these components, preserve existing API behavior and safety invariants, and differentiate data protection from anonymization outcomes.

Existing "suppression" in the review store means a *false-positive finding suppression* (migration `0006_suppressions.py`); it is **not** a data-cell suppression operation. Keep both with distinct names and endpoints.

### Grounding and current-state evidence

- `README.md`: local-first GLiNER2 + rules; `src/pii_app/` detection/extraction/policy/transform/connectors/store/jobs; FastAPI `/v1/*`; API keys and viewer/reviewer/admin; transform CLI and job SQL copies; safe single-origin production deployment.
- `src/pii_app/transform/redact.py`: `STYLES=(blackout, asterisks, label, hash, pseudonymize, tokenize, generalize, partial)`; source-coordinate-based file writers; keyed pseudonymization; verifying output positions and re-scan; `fpe` deliberately unimplemented.
- `src/pii_app/transform/vault.py`: distinct `PII_VAULT_URL`, `PII_VAULT_KEY_FILE`, AES-256-GCM + HKDF-derived subkeys, normalized-value HMAC lookup, random 128-bit tokens, per-actor audited detokenization, erasure, expiration and key checking.
- `docs/designs/tokenize-vault.md`: original threat and design; do not assume no vault exists.
- `src/pii_app/transform/redaction_service.py`: approval, isolated writing/verification, staged batch tokens committed only with verified copy.
- `src/pii_app/transform/sql_copy.py`: read-only SQL source, writes separate target tables; source and target separation; tokenization currently forbidden for scheduled SQL copies; CSV serialization can coerce numeric/date columns to text and does not preserve keys/constraints.
- `src/pii_app/policy/engine.py`: `ACTIONS=(redact,mask,hash,pseudonymize,tokenize,generalize,allow,fpe)`; `fpe` refused.
- `src/pii_app/store/migrations/versions/0006_suppressions.py`: suppresses reviewer findings only.
- `src/pii_app/api/routes.py`: API roles, `detokenize` permission; `/v1/limits` advertises capabilities according to readiness; session CSRF protections.
- `src/pii_app/worker.py`: existing scan/processing worker and vault expiration sweep.
- `web/package.json`, `web/src/pages/RedactionStyle.tsx`, `web/src/shell/sections.ts`: React 19 + Vite, TypeScript and React Router, existing style configurator and navigation. **Not Next.js**.
- `pyproject.toml`: Python 3.11–3.12, FastAPI, SQLAlchemy, Alembic, `cryptography`, pytest, strict mypy and Ruff.

## 2. Outcomes and boundaries

| Outcome | Definition | Reversible? | May claim anonymous? |
|---|---|---|---|
| Masking / redaction | Obscures or removes selected data in an output | Depends on approach and source retention | No automatic claim |
| Tokenization | Random surrogate with separate original mapping in secure vault | Yes with authorization | No |
| Pseudonymization | Persistent surrogate / keyed digest linking repeat occurrences | Often not readily invertible, but linkable | No |
| Encryption | Confidentiality using authenticated encryption | Yes with key | No |
| Suppression | Irreversibly omit designated values, columns, or records *from output* | No within output | Not necessarily |
| Generalization | Replace fine detail with bins / hierarchies | Not by itself | Not necessarily |
| Aggregation | Release grouped statistics, not row records | Not normally reversible, but small cells can leak | Only after disclosure-risk assessment |
| Randomization | Perturb records/numbers while controlling utility | Depends on seeds and data | Not automatically |
| Synthetic data | Generate artificial records matching fitted distributions | Not directly, but model can memorize | Only after leakage testing |
| Anonymization | Overall assessed release outcome, not a single operator | Intended not reasonably re-identifiable | Only after contextual review and approval |

**Privacy declaration:** `protected`, `pseudonymized`, `anonymization_candidate`, `anonymous_for_approved_release` (plus `rejected`). Never classify datasets as anonymous merely because K-anonymity is achieved, PII re-scan is clean, or synthetic generation completed. Approve based on residual linkage, singling-out, inference and auxiliary data risks in the anticipated release environment.

## 3. Target data-flow

```mermaid
flowchart TD
  A[Existing Connectors / Uploads] --> B[Existing Extract + Detect + Classify]
  B --> C[Findings + Evidence + Provenance]
  C --> D[Transformation Policy Builder]
  D --> E[Plan / Preview / Approve]
  E --> F[Transform Orchestrator]
  F --> G[Existing file redaction writers]
  F --> H[New typed table / JSON operators]
  F --> I[New aggregation + synthetic engines]
  F --> J[Existing vault / keyed services + new envelope encryption]
  G --> K[Quarantined output]
  H --> K
  I --> K
  J --> K
  K --> L[Format validation + Re-scan + Risk/Utility checks]
  L --> M{Approval criteria met?}
  M -->|No| N[Quarantine / Fail closed]
  M -->|Yes| O[Signed receipt + Approved release copy]
```

Keep original connectors read-only by default; write only to approved destinations. All new API-visible transformations must create separate outputs and support tenant/source authorization, immutability for completed artifacts, policy versioning, and evidence trails.

## 4. Integration map — files to extend

| Existing file | Action | Compatibility requirement |
|---|---|---|
| `src/pii_app/transform/redact.py` | Reuse `STYLES`, writers, `MASK_SHAPES`, span verification for existing text/document redaction. Do not insert row-level aggregation/synthetic operations into span writer. | Existing redaction jobs retain identical semantics |
| `src/pii_app/transform/redaction_service.py` | Reuse approval, isolated child, output verification, refusal semantics for new file-like transforms; add dispatch through a typed transformation orchestrator. | Preserve staged vault commit and fail-closed writes |
| `src/pii_app/transform/vault.py` | Reuse and **harden/extend** current vault for batch data workflows only after threat review. | No bulk detokenize by default; preserve audited per-token controls |
| `src/pii_app/transform/sql_copy.py` | Keep legacy SQL copy path. Introduce typed, table-aware copy v2 preserving schemas, numeric types and relationships and safely carrying tokens. | Never remove current `tokenize_not_for_sql_copies` guard until v2 has transactional vault coordination |
| `src/pii_app/policy/engine.py` | Add versioned transformation-policy schema and typed operation plans without breaking existing `Policy` mapping. | Old `ACTIONS`, CLI policy file and scan options remain valid |
| `src/pii_app/api/routes.py` | Add router inclusion for `/v1/transformations/*`, explicit permissions, tenant checks, idempotency. | Retain API-key/browser-session CSRF and `/v1/limits` feature flag behavior |
| `src/pii_app/worker.py` / `jobs/` | Separate scan tasks from copy-generation and synthetic jobs; state machine and leases. | Avoid starvation of detection queue |
| `src/pii_app/store/store.py` + migrations | Add transformation metadata, immutable policies, runs, approvals, artifacts and validation findings. | Forward-only Alembic migrations; start after current `0054` migration after checking branch head |
| `web/src/pages/RedactionStyle.tsx` | Keep existing redaction job wizard. Add a link or affordance to reusable Transformation Policies. | No replacing the already-working UI |
| `web/src/shell/sections.ts`, `web/src/App.tsx` | Add **Data Transformation** section/routes for policy builder, preview, runs and artifacts. | Follow existing React Router and DS components |
| `web/src/api/client.ts`, `web/src/api/types.ts` | Add typed API methods and response interfaces. | Backend remains capability source of truth |
| `web/src/ds/*` | Reuse design system controls, dialogs, tables, notices. | Accessible keyboard navigation and validation |

### New files (suggested)

```
src/pii_app/transform/
  operations/
    __init__.py
    base.py                 # typed Operation protocol, metadata, registered capabilities
    suppress.py             # distinct from review finding suppression
    generalize.py          # typed numeric/date/geographic hierarchies
    aggregate.py           # group + threshold controls
    randomize.py
    pseudonymize.py         # wraps existing keyed primitives
    tokenize.py             # wraps existing Vault under approved plan
    encrypt.py              # AES-GCM + envelope encryption/KMS abstraction
    synthesize.py           # optional plugin / isolated model worker
  planner.py               # schema-aware, dependency-aware plans
  executor.py              # orchestrate typed or positional operations
  risk.py                  # dataset + context risk assessment
  utility.py               # preservation metrics
  artifact.py              # quarantine, immutable release metadata
src/pii_app/api/transformations.py
src/pii_app/store/transformations.py
src/pii_app/store/migrations/versions/0055_transformations.py   # verify head first
web/src/pages/Transformations.tsx
web/src/pages/TransformationPolicy.tsx
web/src/pages/TransformationPreview.tsx
web/src/pages/TransformationRuns.tsx
web/src/api/transformations.ts
```

## 5. Operation contracts

Use a typed Pydantic discriminated union for `operator`, operator-specific `config`, schema selectors (`field` / JSONPath / column / file span), `input_kind`, `output_kind`, `deterministic`, `reversible`, `requires_secret`, and `risk_flags`. Registry must reject unknown operators/options; backend returns JSON Schema + capability/readiness to the UI. Operators must accept context with tenant, policy revision, canonical field identity, secret handles, privacy budget, and destination characteristics. No raw secret contents in policy JSON.

### 5.1 Suppression
- `null_cell`, `drop_column`, `drop_row`, `replace_literal` modes. Explicit consent for schema-changing behavior and dependent relationships. Distinguish from existing `suppressions` false-positive review records.
- Empty string is not NULL; suppressing key columns requires dependency plan and conflict check. No silent deletion of records from source.
- Acceptance: output matches mode exactly, counts in receipt, source unchanged, foreign-key implications validated, preview and rollback of unpublished copy.

### 5.2 Generalization
- Number bins `width` or explicit buckets; date granularity (year, month, quarter), location taxonomy, ZIP prefix length and configurable hierarchies.
- Type-preserving output where feasible; explicit conversion to categorical/range type otherwise. Nulls, negatives, out-of-bound values, timezone, leap day and 0-width bins validated.
- Acceptance: stable values and hierarchy provenance, re-identification testing based on *sets of quasi-identifiers*.

### 5.3 Tokenization
- Reuse current `Vault` interface, random `tok_` values, AES-GCM storage and HMAC lookup index. Extend only after isolation and batch-transaction design review.
- Scoped token domains (`tenant`, `dataset`, `entity`, `namespace`) must be included in lookup/index AAD to avoid unapproved cross-tenant joins. Do not silently alter legacy token semantics: version token metadata and implement migration plan.
- Streaming/batched issuance with idempotency; stage tokens until *verified artifact commit*; enforce erasure races, vault retries, and no orphan rows after failure; DB target and vault may need explicit compensating state machine/outbox.
- Never provide bulk detokenization through an ordinary transformation role. Existing `detokenize` remains explicit privileged permission with reason, rate limit and audit.

### 5.4 Pseudonymization
- Reuse `PseudonymKey` and keyed hash style for legacy file redaction. Add scoped HMAC-SHA256 with full-length or collision-checked output for join keys (existing visible redaction pseudonyms truncate to 48 bits and should not automatically become DB primary keys).
- Canonical normalization per data type; explicit namespace for same-person join across sources; key id/version and rotation behavior documented. Pseudonymized data remains personal data.
- Acceptable linkability scope approved by policy; never expose arbitrary HMAC oracle publicly.

### 5.5 Encryption
- Add new typed operator distinct from tokenization and keyed hash. AES-256-GCM with fresh 96-bit nonce per invocation, tenant-scoped envelope DEK and KMS/HSM-wrapped key references; AAD binds tenant, dataset, field, policy version and record identity.
- Store versioned envelope (`alg`, `kid`, `nonce`, `ciphertext`, `tag`, `aad_version`) without exposing keys. Authenticate before returning plaintext; decryption is a separate privileged, audited action. Metadata tamper and nonce reuse tests required.
- Deterministic encryption / searchable encryption not offered in v1. Do not describe encryption as anonymization. FPE remains unimplemented unless separately reviewed.

### 5.6 Aggregation
- Dataset-level operator only: approved group-by, `count`, `sum`, `avg`, percentiles with defined semantics; min group size, suppression of small cells, complementary-cell disclosure controls, join and differencing risk assessment, rounding/thresholds.
- No row-level transform API for aggregate output. Metadata defines unit, denominator, missing values and null handling. Optional differentially private aggregation is a **separate** future operator requiring privacy budget and composition accounting.
- Validate repeating queries and filtered views cannot reconstruct suppressed small groups.

### 5.7 Synthetic data
- Optional extra/isolated worker; begin with rule-constrained faker data for test fixtures, then schema-preserving tabular models (e.g., optional SDV) subject to licensing/offline model access review.
- Train only on allowed source/columns; tenant-isolated ephemeral training workspace; model artifacts are sensitive and retained/erased under policy. Evaluate validity, marginal/joint distribution, rare-row similarity, exact matches, nearest-neighbor distance, attribute inference and membership-inference leakage.
- Disallow real unique identifiers unless independently generated; preserve schema, constraints and useful relationships. Synthetic datasets are **not automatically anonymous**.

### 5.8 Randomization and existing redaction
- Numeric perturbation with bounds/distribution/seed policy, type validation and utility metrics. Random seed must not be a leaked reversal mechanism; simple noise is not differential privacy.
- Preserve existing blackout/asterisks/label/partial/hash/generalize/pseudonymize/tokenize/redact file paths.

## 6. Data model and migrations

Use existing SQLAlchemy/Alembic conventions; do not put raw values, tokens, encrypted secrets, input row data or arbitrary policy secrets in metadata store.

Suggested tables (add tenant or source-scope columns according to existing authentication model; **do not assume tenant isolation exists**):

- `transformation_policies(id, owner_scope, name, version, status, input_kind, policy_json, policy_digest, created_by, created_ms, approved_by, approved_ms)`; unique `(owner_scope, name, version)`.
- `transformation_rules(id, policy_id, ordinal, selector_json, operator, config_json)`; enforce operator schema centrally; optionally embed in immutable policy JSON instead.
- `transformation_runs(id, policy_id, source_ref, source_digest, destination_ref, actor, idempotency_key, state, created_ms, started_ms, finished_ms, failure_code, stats_json)`; unique idempotency within owner scope.
- `transformation_artifacts(id, run_id, storage_ref, checksum, encryption_key_ref, quarantine_status, released_ms, retention_deadline_ms, media_type, rows, bytes)`.
- `transformation_assessments(id, run_id, scope_json, model_version, criteria_json, results_json, classification, assessed_by, assessed_ms)`.
- `transformation_approvals(id, run_id, actor, decision, reason_code, notes_digest, created_ms)`.
- `transformation_events(id, run_id, sequence, actor, event_type, reason_code, event_json, prev_hash, entry_hash, created_ms)`.

Schema and event metadata must not expose sensitive sample values. Add indexes on `(owner_scope,status)`, `run_id`, `(policy_id,version)` and expiration; immutability of released artifacts and append-only evidence is an application + DB permissions invariant. Auditable delete/retention process needed. Ensure migrations run under supported SQLite/PostgreSQL before merging.

## 7. API contracts (FastAPI, existing `/v1` namespace)

| Endpoint | Authorization | Behavior |
|---|---|---|
| `GET /v1/transformations/operators` | viewer | Operators and feature readiness, schema, supported input/outputs |
| `GET /v1/transformations/policies` | viewer | List scoped and versioned policies |
| `POST /v1/transformations/policies` | admin or new `policy_author` | Create draft policy; JSON schema validation |
| `POST /v1/transformations/policies/{id}/validate` | reviewer | Validate against source schema and operation compatibility |
| `POST /v1/transformations/preview` | reviewer | Nonpersistent sampled output; minimized and authorized data exposure |
| `POST /v1/transformations/runs` | privileged operator | Idempotent queued run; immutable policy revision and source snapshot |
| `GET /v1/transformations/runs/{id}` | viewer with scope | Run state, counts, fixed reason codes |
| `POST /v1/transformations/runs/{id}/cancel` | operator | Cancel before publication; scrub temporary files |
| `GET /v1/transformations/runs/{id}/assessment` | reviewer | Residual disclosure, utility and validity metrics |
| `POST /v1/transformations/runs/{id}/approve` | separate approver | Release decision with reason and preconditions |
| `GET /v1/transformations/artifacts/{id}` | approved downloader | Artifact metadata; ephemeral authenticated download grant |
| `POST /v1/transformations/decrypt` | explicit `decrypt` permission | One authorized request, reason, audit, rate limit |

Keep existing `/v1/detokenize` behavior and security constraints; API responses use existing fixed error codes. Add input size and quota limits, CSRF on browser writes, destination allowlist, SSRF-resistant connector handling, request idempotency and freshness checks. Never expose sensitive raw values in errors, audit, job metrics or generalized frontend logs. Recommend dedicated capabilities instead of role hierarchy alone for `execute`, `release`, `decrypt`, `detokenize`, and `manage_keys`.

**Example policy**:

```json
{
  "name": "customer-analytics-safe-copy",
  "version": 1,
  "source": {"source_id": "approved-source-id", "table": "customers"},
  "destination": {"kind": "approved-copy", "target_id": "analytics-target"},
  "release_intent": "internal_analytics",
  "rules": [
    {"selector": {"column": "full_name"}, "operator": "suppress", "config": {"mode": "null_cell"}},
    {"selector": {"column": "age"}, "operator": "generalize", "config": {"width": 10}},
    {"selector": {"column": "customer_id"}, "operator": "pseudonymize", "config": {"key_ref": "tenant-pseudo-key", "namespace": "customer"}},
    {"selector": {"column": "account_number"}, "operator": "tokenize", "config": {"vault_ref": "tenant-vault"}},
    {"selector": {"column": "contact_email"}, "operator": "encrypt", "config": {"key_ref": "tenant-enc-key"}}
  ],
  "validation": {"require_rescan": true, "require_risk_assessment": true, "require_separate_approval": true}
}
```

These are **proposed** endpoints/schema and should not be advertised as presently implemented.

## 8. Worker and artifact state machine

`draft -> validated -> approved_for_execution -> queued -> running -> verifying -> assessed -> awaiting_release -> released`; alternate states `cancelled`, `failed`, `rejected`, `expired`. Distinguish execution approval from release approval, and abort on stale scan/policy/source snapshot.

1. Acquire scoped lease and read-only source cursor.
2. Resolve immutable plan, operations and destination, estimate resource budget.
3. Materialize to encrypted **quarantine** (separate location, no public downloads).
4. For tokens, reserve batch and perform versioned two-phase coordination; artifact release never happens before vault batch committed and verified.
5. Validate data type and schema, referential integrity, format, newly detected identifiers and residual sensitive data.
6. Run contextual privacy risk assessment and utility metrics. Failing or missing gate remains in quarantine.
7. Require independent signed release decision; publish immutable version, register checksum + receipt; purge staging by retention.
8. On errors, never fall back to weaker transform; clean sensitive temporary files; record fixed error codes.

**Design warning:** Existing SQL-copy implementation is CSV roundtrip and deliberately does **not** preserve keys/constraints, numeric/date types in transformed columns, or all binary values; it also forbids tokenization. Create typed SQL-copy v2 as a separate path. Never silently turn on tokenization for the old CLI.

## 9. React UI design aligned with repository

Use **React 19 + TypeScript + Vite + React Router** and `web/src/ds` components already present; do not scaffold Next.js. Integrate with existing sidebar `SECTIONS`:

- **Transformations** overview: policies, runs, pending release, transformation volume, blocked/quarantined records.
- **Policy Builder**: categorized selector (Anonymization Candidates: suppression/generalization/aggregation/randomization; Pseudonymization & Protection: masking/tokenization/HMAC/encryption; Advanced: synthetic); required warning that categories do not certify anonymity.
- **Dynamic per-operator forms** from `/v1/transformations/operators`: e.g., suppression mode, bucket width and hierarchy, HMAC namespace/key reference, token namespace/retention, KMS key reference, aggregate min-count/rounding, synthetic constraints/model.
- **Source preview**: schema awareness, masked samples, row-level preview only to authorized reviewers; original and output side-by-side; accessibility/keyboard support; no sensitive values retained in browser storage.
- **Risk and Utility Review**: k-anonymity/l-diversity/t-closeness when applicable; uniqueness, linkage and small-cell metrics, known limitations, risk acceptance; manual independent approval.
- **Job Monitor & Receipts**: queue, progress, failures, quarantine, verification, release and downloadable artifacts.

Keep current `RedactionStyle` as the fast path for document masking. Add a “Configure advanced transformation” option from Scan Results / Redaction flows. Continue to have backend-provided readiness, not static hardcoded UI claims.

## 10. Security, RBAC, audit and operations

- Maintain existing `viewer`, `reviewer`, `admin` for legacy API; add fine-grained permissions (`transform_policy_write`, `transform_execute`, `transform_release`, `transform_download`, `decrypt`, `detokenize`, `vault_manage`, `key_rotate`). Explicit named actor required for sensitive actions; use separation-of-duties release approver.
- Encrypt temporary copies and model artifacts; do not send personal data to external LLMs or services by default (local-first invariant). Optional generative synthetic model must be provisioned offline and explicitly reviewed.
- Keys: no plaintext in env, database or UI; prefer KMS/HSM for new encryption and domain-specific keys, and design a safe migration for existing file-backed keys. Rotate/decommission with dual-read and stable legacy pseudonym mapping strategy; rotation cannot break foreign-key joins silently.
- Validate batch concurrency, vault transaction isolation, race with erase/sweep/rotation, and key mismatch. Rate-limit decrypt/detokenize; every successful/failed request audited.
- Immutable event receipts with hash chain, policy digest, source snapshot digest, output digest, operator versions, reviewer identities and fixed error codes; keep raw identifiers out.
- Differential privacy not implied by random noise or aggregate thresholds; plan independent privacy-budget subsystem before offering differential-privacy labels.
- Source data must remain read-only; prohibit dangerous same-schema output, arbitrary path destinations and overwrite of unowned tables.
- Deny model training on sensitive data unless authorized and risk assessed; explicitly bind synthetic model artifacts to retention and erasure controls.

## 11. Test strategy and acceptance criteria

**Required suites:** unit, integration (SQLite and PostgreSQL), API contract, browser E2E, threat-injection, fault-injection, property-based / fuzz, performance, deterministic fixture-based regression and existing scan/redaction tests.

| ID | Acceptance criterion |
|---|---|
| AC-01 | Existing scan, redaction, pseudonymize, tokenize, generalize, CLI and browser workflows unchanged when feature disabled |
| AC-02 | `suppress` operation removes selected output cell/column/row; does not affect existing reviewer finding-suppression behavior |
| AC-03 | Source immutable; target is separate approved destination; rollback / quarantine on every partial failure |
| AC-04 | Typed table copies retain required scalar types, identities and referential integrity when policy requests them; unsupported cases fail explicitly |
| AC-05 | Deterministic pseudonyms maintain specified cross-source joins without collision at supported scale; no raw values or secrets leaked |
| AC-06 | Tokenization uses secure random surrogates and approved namespace, and release requires committed valid vault mapping |
| AC-07 | Vault unavailable, key mismatched, erasure race, expiring token and token conflict all fail closed |
| AC-08 | Encryption uses AEAD, unique nonces, scoped AAD, KMS key reference and authenticated decryption only |
| AC-09 | Aggregate small groups, complementary suppression, drilldowns and repeated-query disclosure checked before release |
| AC-10 | Synthetic dataset passes schema constraints; similarity/membership-inference tests run; output never labeled automatically anonymous |
| AC-11 | PII re-scan plus contextual disclosure risk performed; failure remains quarantined and blocks download |
| AC-12 | Execute and release approvals are distinct; no self-approval under enforced separation of duties |
| AC-13 | Audit captures successful/failed privileged actions without secrets or raw source values |
| AC-14 | Unauthorized user cannot read cross-scope policies, jobs, previews or artifacts (IDOR regression) |
| AC-15 | Browser dynamically hides unavailable operators based on `/v1/limits`/operators; server independently refuses unsupported ops |
| AC-16 | No default external network egress for personal-data transformations; offline install/test succeeds |
| AC-17 | Existing `pytest`, `ruff check .`, `mypy --strict`, frontend `npm test`, `npm run build`, E2E and CI pass |
| AC-18 | Database migrations upgrade on both supported store backends and preserve existing data; backup/restore verified |
| AC-19 | In-progress cancellation, retry and duplicate idempotency keys do not produce partial published output or orphan tokens |
| AC-20 | No anonymous-release certification solely from a successful transformation, PII re-scan or K threshold |

Add benchmark fixtures for 100k, 1m and multi-million row data, sustained memory budgets and large file streams. Performance SLOs must be baselined against current deployment rather than invented now.

## 12. Incremental delivery plan

**Milestone 0 — Compatibility audit and threat model.** Confirm route/model interfaces; trace store migrations, worker queue, auth/RBAC, vault commit and SQL copy. Define release risk policy, source/target destinations and approval duties. Capture existing tests as baseline.

**Milestone 1 — Foundation and UI.** Operation registry, Pydantic policy schema, new `/v1/transformations/operators`, persistence, preview API, design-system policy builder. Add source-typed strategies for suppression/generalization; feature-flagged.

**Milestone 2 — Secure reversible operations.** Wrapper for existing pseudonymization; key scope/version design; encrypted copy operator; vault namespace and batched token transaction redesign; explicit decryption permission; failure/race tests.

**Milestone 3 — Typed structured copy v2.** SQL/CSV/JSON planning, typed target schema, referential mapping, safe streaming and cutover. Keep current `sql_copy.py` intact; opt-in v2 only.

**Milestone 4 — Aggregation and synthetic output.** Dataset-level group/threshold plans; optional local synthetic model with memorization tests, utility/validity checks; artifact tracking.

**Milestone 5 — Privacy risk and governance.** Risk engine, independent approval, immutable receipts, quarantine/release gating, retention/erasure, dashboards, E2E and security audit.

**Recommended first PR:** docs-only architecture/feature matrix, operator registry and contract tests, with *no change to the existing redaction logic*. Follow with a suppression/generalization vertical slice before extending vault semantics.

## 13. Open design decisions (must be resolved, not guessed)

1. Is the intended release purely internal/on-prem, customer-export, or external/public? This materially affects de-identification risk threshold.
2. Is cross-source pseudonym linkage required, and at which tenancy / organization / data-subject scope?
3. Is reversible tokenization needed for scheduled SQL table copies, or would HMAC pseudonyms suffice?
4. Must SQL target constraints, indexes, foreign keys, types and source change tracking be preserved? Define connector-specific behavior.
5. Is a real KMS/HSM available on every on-prem customer installation? Define safe file-backed fallback, if any.
6. Are synthetic records for testing only, or for analyst/reporting release? Establish models, constraints and privacy assessment requirements accordingly.
7. Is multi-tenant support an existing hard guarantee? Review auth/store/source boundaries before adding `tenant_id` to data model.
8. Which privacy framework and human signoff defines “anonymous for approved release” for each destination? Document claim limits.

## 14. Repository links

- https://github.com/ajitbubu/privacy-classifier
- https://github.com/ajitbubu/privacy-classifier/blob/main/src/pii_app/transform/redact.py
- https://github.com/ajitbubu/privacy-classifier/blob/main/src/pii_app/transform/vault.py
- https://github.com/ajitbubu/privacy-classifier/blob/main/src/pii_app/transform/sql_copy.py
- https://github.com/ajitbubu/privacy-classifier/blob/main/src/pii_app/policy/engine.py
- https://github.com/ajitbubu/privacy-classifier/blob/main/web/src/pages/RedactionStyle.tsx
- https://github.com/ajitbubu/privacy-classifier/blob/main/docs/designs/tokenize-vault.md

**Limitations:** This is a source-inspection-based design review of selected representative modules and repository inventory. No tests were executed, no clone was made, and no repository files were changed. Full implementation should confirm operational behavior with local tests, trace complex call paths, and validate exact migration head before coding.

## 15. Normative requirement register

All entries are **Proposed**, not implemented. Use citations such as `pt R01` in code and tests once the prefix is registered. Acceptance IDs refer to section 11 and acceptance-criteria.md.

| ID | Requirement | Acceptance |
|---|---|---|
| R01 | Preserve legacy feature-off behavior, including existing suppression semantics | AC-01,02 |
| R02 | Typed deny-by-default operation registry, schema validation and safe preview | AC-02,04,15 |
| R03 | Immutable versioned policy and source snapshot; independent execution and release authorization | AC-12,19 |
| R04 | Source read-only; staged output, destination allowlist and atomic publication | AC-03,19 |
| R05 | Typed streaming structured copy, explicit schema changes and relationship validation | AC-04 |
| R06 | Scoped collision-resistant HMAC, versioned canonicalization | AC-05 |
| R07 | Scoped token vault with recovery and erase/rotation fencing | AC-06,07,19 |
| R08 | Managed AEAD encryption and independent decryption permission | AC-08 |
| R09 | Aggregate disclosure control across repeated releases | AC-09 |
| R10 | Optional local synthetic generation with leakage review | AC-10,16 |
| R11 | Contextual risk and utility assessment, independent release gates | AC-11,20 |
| R12 | Named actor, scope checks on all requests and workers | AC-12,14 |
| R13 | Minimal durable audit, retention and erasure | AC-13,19 |
| R14 | Dynamic accessible React UI, no client trust | AC-15 |
| R15 | Offline operation and constrained resources | AC-16 |
| R16 | Regression, migration, fault and security testing | AC-17,18 |
| R17 | Masking/redaction use verified output writers; reject unsupported formats | AC-01,11 |
| R18 | Random perturbation is bounded and never advertised as differential privacy | AC-11,20 |

## 16. Contract amendments for this package

The companion API and data-model documents are normative refinements of sections 6–8: separate policy revisions from runs; separate approval intent from release; use explicit permission and scope checks even for reads. The section 7 policy JSON is illustrative; the companion contract defines the actual proposed request shape. Existing named permission for legacy detokenization is unchanged. New scoped v2 token authorization must be decided before implementation. No release is enabled in M1–M4 except an internal protected-copy pilot after all applicable release, authorization and risk gates are implemented. No migration number is reserved until M0 confirms the actual current head. Any production security defaults below are proposals pending deployment-owner approval.
