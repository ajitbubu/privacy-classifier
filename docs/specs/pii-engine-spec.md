> **In this repo (added 2026-11-17).** This is the engine plan as the owner wrote it, unchanged below
> this note. It was written for a new, empty `pii-engine` repo. It is being adopted into this repo
> piece by piece instead: each piece is a task in
> [the gap plan](../plans/2026-11-11-requirements-gap-plan.md) (T21-T52), which records what was
> built, where it departs from this text, and why. Code cites the gap task (`gap T24`); the gap task
> quotes the requirement ID here (`plan R-DET-5`).
>
> | Here | Gap task | Status on 2026-11-19 |
> |---|---|---|
> | GLiNER2-PII as the model (§1) | T22 | Built |
> | §3.1 layout: packages, config/, data/gold, data/benign, tests/unit and integration | T35 | Built, keeping the package name `pii_app` (departures in T35a) |
> | R-ING-1: raw text as input | T51c | Built: `privacy-scan -` reads text from stdin (never an argument: it would land in shell history) |
> | R-ING-2: `.md` files | T42 | Built: read as text |
> | R-ING-5: maximum file size per job | T51d | Built: a folder job's `max_file_bytes`; a larger file is not read and is recorded as failed (file_size_limit) |
> | R-DET-2: checksums | T41, T67 | Built: Luhn, mod-97, SSN structure, ABA routing (SSN and routing with a label) |
> | R-DET-4, R-DET-6: labels and thresholds from configuration | T23 | Built |
> | R-DET-5: merge step | T24, T37 | Built: same entity; across entities only where a model finding adds nothing to a rule finding on the same span |
> | R-DET-7, R-DET-9: local resolution | T25, T28d1, T46 | Built; the verifier is trained with `privacy-scan train-verifier`; column priors for scheduled SQL tables (T46) |
> | R-DET-8: column classifier | T46 | Built for scheduled SQL tables: the rows the connector reads (`sample_rows`, default 1000, not 200), ratio 0.3, a fixed constant rather than configuration; not used by SQL copies |
> | R-DET-10: external adjudicator | T49 | Built as the plan's plug-in interface with a mocked test: `resolve.Adjudicator` after the verifier, given a bounded window around the span; `PII_EXTERNAL_ADJUDICATOR` off by default, on only with `PII_EXTERNAL_ADJUDICATOR_ALLOWLIST` (exact match). No implementation ships, so turning it on is refused at startup |
> | R-DET-11: `resolved_by` | T51a, T49 | Built: on every finding, from its validation code (threshold, context, verifier, adjudicator, policy; `rule` for rules evidence, not in the plan's list); `human` for a false-positive mark in the findings report |
> | R-POL-1, R-POL-5: YAML policy and default action | T44 | Built for the command-line paths (SQL copies; folder redaction with T45); uploads keep their style page |
> | R-POL-2 to R-POL-4: more actions | T26, T43 | Built: hash, pseudonymize, generalize, tokenize with a vault; `fpe` as an interface that refuses (T43) |
> | R-POL-6: redact to a target directory | T45 | Built: `privacy-scan redact --source --target`, by the policy file; no `--in-place` (the source is never written) |
> | R-POL-7: transformed copy of a PostgreSQL schema | T27 | Built: `privacy-scan transform` and after each scheduled run |
> | R-OUT-1, R-OUT-3: findings JSONL and summary | T48 | Built for scheduled sources: `privacy-scan report --format jsonl` (locator, label, detectors, score, validation, status, action, keyed HMAC-SHA256 of the value) and `--format summary`; upload scans keep their CSV report (PRD R8); `redact` and `transform` print counts |
> | R-API-1: CLI commands | T45, T47 | Built: `privacy-scan redact` and `privacy-scan eval` (the plan's `pii scan` is `privacy-scan run --job` and the upload API) |
> | R-EVL-1: evaluation against gold data | T21, T47 | Built: `privacy-scan eval`, span-level exact and partial P/R/F1 per label and source type, gold JSONL (§6.3) with this product's data type ids; data/gold/spans/gold.jsonl from the corpora. The gates stay value-level (evaluate.py) |
> | R-EVL-2, R-EVL-3, R-TRN-1 to R-TRN-5: gates, benign rate, training | T28, T31 | Built (no Faker, T28a); the artifact records the label configuration with thresholds and its hash (T51b) |
> | R-NFR-1: GPU when available | T51e | Built: `PII_DEVICE` auto (default: CUDA when torch sees a GPU, else CPU), cpu or cuda (fails without a GPU); not measured on a GPU |
> | R-NFR-2: no network at inference | T40 | Built: tests with sockets blocked, rules and the model |
> | R-NFR-4: mypy --strict and 85% coverage | T50, T50b | Built: `mypy` --strict over all of src/ (no exemptions) in CI and a test; coverage 90%, gated at 85% |
>
> Not adopted: the separate repo, the Typer CLI and the `/v1/detect`, `/v1/redact` and
> `/v1/labels` routes (R-API-2, §7), and the `CLAUDE.md` written for that repo. This repo's own
> CLI, API, working rules and architecture stay.

# SPEC: PII Detection & Redaction Engine (v1)

Status: Draft for implementation · Owner: Ajit (Director of Engineering, DSG) · Date: 2026-11-17
Source plan: "PII Detection & Redaction Model: Selection and Build Plan" (Claude Docs)

This spec is the single source of truth for the build. If code and spec disagree, stop and flag it; do not silently pick one.

---

## 1. Goal

Build a service and CLI that **discovers PII and confidential data** across files, databases, SaaS exports and email, then **redacts, masks, tokenizes or pseudonymizes** it according to a declarative policy.

Detection is hybrid:
- **Rules** (regex + checksums) for structured identifiers.
- **ML model**: `fastino/gliner2-privacy-filter-PII-multi` (GLiNER2-PII, Apache 2.0, ~0.3B params), later fine-tuned with LoRA on our data.
- **Column classifier** for database tables.
- **Local resolution of low-confidence spans**: context signals, then a small in-process verifier model, then a per-risk-tier uncertainty policy. No detected data leaves the process.

### 1.1 In scope for v1
- Phases A–E in §9 (core library, rules, model, file + Postgres connectors, policy + transforms, CLI, REST API, evaluation harness, training tooling scaffold).

### 1.2 Out of scope for v1 (design for, do not build)
- SaaS connectors (M365 beyond SharePoint, Google Workspace beyond Drive), IMAP/Graph mailbox connectors. Changed 2026-11-22 (user decision): Salesforce records and Google Drive files are built as scheduled sources (requirements-gap plan T54, T55). Changed 2026-12-01 (user decision, "complete all connector"): HubSpot CRM records (T97), Outreach records (T98) and Slack channels, those the customer's internal app was added to, never DMs (T99). Changed 2026-12-01 (user decision): Highspot content (T100). Changed 2026-12-01 (user decision): Firebase, a project's Firestore, Authentication users, Storage files and Realtime Database (T101). Changed 2026-12-01 (user decision): SAP S/4HANA business data through its OData APIs (T102) and SAP SuccessFactors employee data through its OData API (T103). Changed 2026-12-01 (user decision): SAP ECC / S/4 ABAP tables through RFC_READ_TABLE over the SOAP-RFC service, not PyRFC and the RFC SDK (T105).
- Format-preserving encryption (FPE). Interface stub only.
- Review UI. Findings store + export only.
- External or self-hosted LLM adjudicator: plug-in interface only, no implementation.
- Image OCR beyond a pluggable interface (implement with Tesseract only if installed; skip gracefully otherwise).
- Running fine-tuning in CI (GPU job, run manually).

---

## 2. Requirements (EARS format)

IDs are referenced by tasks and tests. Every requirement needs at least one test.

### 2.1 Ingestion
- **R-ING-1** The system shall accept input from: local files/directories, raw text, and a Postgres connection string.
- **R-ING-2** The system shall extract text from `.txt`, `.md`, `.csv`, `.json`, `.pdf` (text layer), `.docx`, `.xlsx`, `.eml` (headers, body, and attachments recursively).
- **R-ING-3** When text is extracted, the system shall preserve a mapping from every extracted character offset back to its location in the source (file + page/sheet/cell/part + offset).
- **R-ING-4** When a file type is unsupported or extraction fails, the system shall record a `skipped` finding with the reason and continue the scan.
- **R-ING-5** When scanning a directory, the system shall support include/exclude glob patterns and a max file size.

### 2.2 Detection
- **R-DET-1** The system shall run the rules detector, the ML detector and (for databases) the column classifier, each behind a common `Detector` interface.
- **R-DET-2** The rules detector shall validate checksums where defined: Luhn (payment cards), mod-97 (IBAN), ABA routing checksum, US SSN structural rules (area ≠ 000/666/900–999, group ≠ 00, serial ≠ 0000). A US SSN is reported only with a label just before it (gap T67, user decision 2026-11-29: "SSN", "social security", or a field or column so named): the shape alone is also an order or reference number's.
- **R-DET-3** The ML detector shall chunk text into overlapping windows that fit the model context, and map spans back to original offsets without duplication at chunk boundaries.
- **R-DET-4** The ML detector shall take the label set (names + descriptions) from configuration, not code.
- **R-DET-5** The merge step shall combine spans from all detectors: a checksum-validated rule hit beats a model hit on overlap; otherwise the longer span wins; ties go to higher score.
- **R-DET-6** The system shall apply a per-label confidence threshold from configuration; spans below threshold are dropped, spans between `review_threshold` and `threshold` are marked `needs_review`.
- **R-DET-7** The system shall resolve `needs_review` spans locally, in this order:
  1. **Context signals** adjust the score: per-label positive/negative keyword windows (from `labels.yaml`), column and document priors (e.g., the span sits in a column already classified with that label), and repetition (the same value hashed and accepted elsewhere in the same document or table).
  2. **Verifier model** classifies each remaining `needs_review` span from the span plus bounded context (default ±50 tokens): score ≥ `accept_threshold` → accepted; ≤ `reject_threshold` → rejected; otherwise unresolved.
  3. **Uncertainty policy** settles anything still unresolved per risk tier: default `high: accept` (redact when in doubt), `medium: review`, `low: review` (human review queue).
- **R-DET-8** The column classifier shall label a database column using column name, declared type, and a sample of N values (default 200); a column is labeled when ≥ `column_hit_ratio` (default 0.3) of non-null samples contain that label.
- **R-DET-9** The verifier shall run in-process on CPU with no network access. When no verifier artifact is configured, step 2 is skipped and spans go straight to step 3.
- **R-DET-10** An optional external adjudicator (e.g., a self-hosted LLM inside the customer boundary) may be plugged in behind the same `Resolver` interface. It shall be disabled by default and may only call endpoints listed in `resolution.external_adjudicator.endpoint_allowlist`.
- **R-DET-11** Every span shall record `resolved_by` (`threshold`, `context`, `verifier`, `policy`, `adjudicator`, `human`) for audit and for building training data.

### 2.3 Policy and transformation
- **R-POL-1** The system shall load a YAML policy that maps `label` (optionally scoped by `source_type` and `jurisdiction`) to an action.
- **R-POL-2** Supported actions in v1: `redact`, `mask`, `hash`, `pseudonymize`, `tokenize`, `generalize`, `allow`. `fpe` exists as an interface that raises `NotImplementedError`.
- **R-POL-3** `pseudonymize` and `hash` shall be deterministic per tenant secret (HMAC-SHA256), so the same input value yields the same output across files and tables (joins keep working).
- **R-POL-4** `tokenize` shall store the original value in a vault (SQLite for v1, behind a `Vault` interface) and return a reversible token; detokenization requires an explicit call.
- **R-POL-5** When no policy rule matches a detected label, the system shall apply the policy's `default_action` (default: `redact`).
- **R-POL-6** Transformation shall write output alongside or to a target directory and never modify the source in place unless `--in-place` is passed explicitly.
- **R-POL-7** For Postgres, the system shall support writing a transformed copy to a target schema; it shall never `UPDATE` the source tables in v1.

### 2.4 Output, audit, privacy of the engine itself
- **R-OUT-1** Every scan shall produce a findings report (JSONL) with: source locator, label, detector, score, status, action taken, and a **salted hash** of the matched value.
- **R-OUT-2** The system shall never write raw detected values to logs, findings, metrics or exceptions. Tests must enforce this.
- **R-OUT-3** The system shall produce a summary report (counts by label, source, detector, action).

### 2.5 Interfaces
- **R-API-1** CLI: `pii scan`, `pii redact`, `pii eval`, `pii datagen`, `pii train`, `pii train-verifier`, `pii export-reviews`, `pii detokenize`.
- **R-API-2** REST (FastAPI): `POST /v1/detect`, `POST /v1/redact`, `GET /v1/health`, `GET /v1/labels`.
- **R-API-3** The model shall load once per process and be reused across requests.

### 2.6 Evaluation and training
- **R-EVL-1** `pii eval` shall score any detector configuration against a gold set (JSONL, §6.3) and report span-level precision, recall, F1 (exact and partial-overlap), per label and per source type.
- **R-EVL-2** `pii eval` shall check results against gates in `config/eval_gates.yaml` and exit non-zero when a gate fails.
- **R-EVL-3** `pii eval` shall report a false-positive rate on a benign corpus (documents with no PII).
- **R-TRN-1** `pii datagen` shall generate synthetic labeled training data from templates + Faker, including a configurable share of hard negatives (default 25%).
- **R-TRN-2** `pii train` shall fine-tune the base model with LoRA from a config file and save adapter, label config and thresholds as one versioned artifact.
- **R-TRN-3** Training and gold data shall be kept separate; the tooling shall refuse to train on any file under `data/gold/`.
- **R-TRN-4** `pii train-verifier` shall train the verifier on (span, context, label, is_valid) examples drawn from synthetic hard negatives and exported review decisions, and package it as a versioned artifact.
- **R-TRN-5** `pii export-reviews` shall export resolved `needs_review` findings (verifier, policy and human decisions) as verifier training examples, built from the source document at export time; raw values never enter the findings store.

### 2.7 Non-functional
- **R-NFR-1** Inference runs on CPU by default; GPU used if available.
- **R-NFR-2** No network calls at inference time. The only exception is the optional external adjudicator (R-DET-10), and only to allowlisted endpoints when explicitly enabled.
- **R-NFR-3** Outputs are deterministic for the same input, config and model version.
- **R-NFR-4** Python 3.11+, full type hints, `ruff` + `mypy --strict` clean on `src/`, `pytest` coverage ≥ 85% on `src/pii_engine/` excluding model-loading glue.
- **R-NFR-5** All test data is synthetic. No real personal data in the repo.

---

## 3. Architecture

```
Sources ──► Connectors ──► Extract/Normalize ──► Chunker
                                                   │
                     ┌─────────────────────────────┼─────────────────────────┐
                     ▼                             ▼                         ▼
              RulesDetector                  ModelDetector           ColumnClassifier (DB)
                     └─────────────────────────────┼─────────────────────────┘
                                                   ▼
                                          Merger + thresholds
                                                   ▼
                         needs_review spans: context signals → local verifier → uncertainty policy
                                                   ▼
                                             PolicyEngine
                                                   ▼
                          Transformer (redact/mask/hash/pseudonymize/tokenize/generalize)
                                                   ▼
                                Writers (files, Postgres copy) + Findings/Audit (JSONL)
```

### 3.1 Repository layout

```
pii-engine/
├── CLAUDE.md
├── SPEC.md
├── pyproject.toml
├── config/
│   ├── labels.yaml          # taxonomy: name, description, category, risk tier, threshold
│   ├── policy.example.yaml
│   ├── engine.yaml          # chunk size, overlap, enabled detectors, model path
│   ├── eval_gates.yaml
│   └── train.example.yaml
├── src/pii_engine/
│   ├── models.py            # dataclasses / pydantic models (§4)
│   ├── connectors/          # base.py, filesystem.py, postgres.py
│   ├── extract/             # base.py, text.py, pdf.py, docx.py, xlsx.py, csv.py, eml.py, ocr.py
│   ├── chunking.py
│   ├── detectors/           # base.py, rules/, model.py, column.py, merge.py
│   ├── resolution/          # base.py (Resolver), context.py, verifier.py, uncertainty.py, external.py (plug-in stub)
│   ├── policy/              # engine.py, schema.py
│   ├── transform/           # actions.py, vault.py, writers.py
│   ├── audit.py             # findings writer, hashing of values
│   ├── pipeline.py          # orchestration
│   ├── eval/                # gold loader, metrics, gates, report
│   ├── train/               # datagen.py, templates/, finetune.py, verifier.py, export_reviews.py, export.py
│   ├── api/                 # FastAPI app
│   └── cli.py               # Typer CLI
├── data/
│   ├── gold/                # human-labeled eval set (never used for training)
│   ├── benign/              # no-PII corpus for false-positive rate
│   └── synthetic/           # generated training data (gitignored)
└── tests/
    ├── unit/  ├── integration/  └── fixtures/   # synthetic only
```

### 3.2 Dependencies (pin in pyproject; ask before adding others)
`gliner2`, `torch`, `transformers` (verifier; base `microsoft/deberta-v3-small`), `onnxruntime` (optional export), `peft` (if `gliner2` does not provide LoRA itself), `pydantic>=2`, `typer`, `fastapi`, `uvicorn`, `pyyaml`, `pypdf`, `python-docx`, `openpyxl`, `phonenumbers`, `psycopg[binary]>=3`, `faker`, `structlog`, `pytest`, `pytest-cov`, `ruff`, `mypy`, `testcontainers` (Postgres integration tests). Optional extra `[ocr]`: `pytesseract`, `pillow`.

---

## 4. Core data model

```python
class SourceRef:        # where a character came from
    source_type: Literal["file", "postgres", "text", "email"]
    uri: str            # path, or postgres://.../schema.table
    locator: dict       # e.g. {"page": 3}, {"sheet": "A", "cell": "B7"}, {"column": "email", "row_pk": "..."}, {"part": "attachment/1"}

class Document:
    doc_id: str
    text: str
    offset_map: OffsetMap   # extracted offset -> (SourceRef, original offset)
    source: SourceRef
    metadata: dict

class Span:
    start: int; end: int    # offsets into Document.text
    label: str
    score: float            # 0..1; rule hits with validated checksum = 1.0
    detector: Literal["rules", "model", "column"]
    validated: bool         # checksum passed
    status: Literal["accepted", "needs_review", "rejected"]
    resolved_by: Literal["threshold", "context", "verifier", "policy", "adjudicator", "human"] | None

class Finding:
    finding_id: str
    doc_id: str
    source: SourceRef       # resolved original location
    label: str; detector: str; score: float; status: str; resolved_by: str | None
    value_hash: str         # HMAC-SHA256(salt, value), hex; NEVER the raw value
    action: str | None
    created_at: datetime
```

`Detector` interface:
```python
class Detector(Protocol):
    name: str
    def detect(self, doc: Document, labels: list[LabelConfig]) -> list[Span]: ...

class Resolver(Protocol):     # context signals, verifier, uncertainty policy, external plug-in
    name: str
    def resolve(self, doc: Document, spans: list[Span], ctx: ResolutionContext) -> list[Span]: ...
```
Resolvers only touch spans with `status == "needs_review"` and run in the configured order.

---

## 5. Label taxonomy v1 (`config/labels.yaml`)

Each label has: `name`, `description` (fed to the model), `category`, `risk_tier` (high/medium/low), `threshold`, `review_threshold`, `detectors` (which detectors may emit it), `context_positive` and `context_negative` keyword lists (e.g., `us_ssn`: positive `["ssn", "social security"]`, negative `["order", "invoice", "ticket", "sku"]`).

| Category | Labels | Primary detector |
|---|---|---|
| Identity | person_name, date_of_birth, gender | model |
| Contact | email_address, phone_number, street_address, postal_code | rules + model |
| Government ID (high) | us_ssn, passport_number, drivers_license_number, national_id, tax_id | rules + model |
| Financial (high) | payment_card_number, bank_account_number, iban, routing_number | rules |
| Health (high) | medical_record_number, health_condition, health_insurance_id | model |
| Online | ip_address, mac_address, username, device_id | rules |
| Secrets (high) | api_key, password, private_key, access_token | rules |
| Confidential (custom) | customer_account_id, contract_value, internal_project_code | model (descriptions TBD by product) |

Default thresholds: high-risk 0.40 / review 0.25; others 0.55 / review 0.35. These are starting points and get recalibrated in Phase E.

---

## 6. Config and file formats

### 6.1 Policy (`config/policy.example.yaml`)
```yaml
version: 1
default_action: redact
tenant_secret_env: PII_TENANT_SECRET     # HMAC key for hash/pseudonymize
rules:
  - match: { label: payment_card_number }
    action: mask
    params: { keep_last: 4, mask_char: "*" }
  - match: { label: email_address, source_type: postgres }
    action: pseudonymize
    params: { format: "user_{hash8}@example.invalid" }
  - match: { label: us_ssn }
    action: tokenize
  - match: { label: date_of_birth }
    action: generalize
    params: { granularity: year }
  - match: { label: person_name, jurisdiction: EU }
    action: pseudonymize
  - match: { category: secrets }
    action: redact
    params: { template: "[REDACTED:{label}]" }
```
Rule order matters: first match wins. Matching keys: `label`, `category`, `risk_tier`, `source_type`, `jurisdiction`.

### 6.2 Engine (`config/engine.yaml`)
```yaml
model:
  id: fastino/gliner2-privacy-filter-PII-multi
  adapter_path: null          # path to LoRA artifact after fine-tuning
  device: auto
chunking: { max_tokens: auto, overlap_tokens: 64 }   # auto = read from model config
detectors: { rules: true, model: true, column: true }
resolution:
  context_signals: { enabled: true, window_tokens: 10, positive_boost: 0.15, negative_penalty: 0.20 }
  verifier: { enabled: true, artifact_path: null, context_tokens: 50, accept_threshold: 0.70, reject_threshold: 0.30 }
  uncertainty_policy: { high: accept, medium: review, low: review }
  external_adjudicator: { enabled: false, endpoint_allowlist: [] }   # plug-in only; never enabled by default
column_classifier: { sample_size: 200, column_hit_ratio: 0.3 }
audit: { salt_env: PII_AUDIT_SALT }
```

### 6.3 Gold / training data (JSONL, one document per line)
```json
{"doc_id": "g-0001", "source_type": "email", "text": "...", "spans": [{"start": 10, "end": 21, "label": "person_name"}], "meta": {"lang": "en", "synthetic": true}}
```

### 6.4 Eval gates (`config/eval_gates.yaml`)
```yaml
recall_high_risk_min: 0.95        # rules + model combined, span-level partial
precision_all_min: 0.85
benign_doc_flag_rate_max: 0.10
per_source_f1_max_gap: 0.05
```

---

## 7. Interfaces

### 7.1 CLI (Typer)
```
pii scan    <path|--pg DSN> [--config engine.yaml] [--labels labels.yaml] [--out findings.jsonl] [--include GLOB] [--exclude GLOB]
pii redact  <path|--pg DSN> --policy policy.yaml --out-dir DIR [--target-schema S] [--in-place] [--dry-run]
pii eval    --gold data/gold --benign data/benign [--detectors rules,model] [--report report.json]
pii datagen --templates src/pii_engine/train/templates --n 5000 --hard-negative-ratio 0.25 --out data/synthetic/train.jsonl
pii train   --config config/train.yaml
pii train-verifier --config config/verifier.yaml
pii export-reviews --findings findings.jsonl --out data/synthetic/verifier_reviews.jsonl
pii detokenize --token TOKEN            # requires vault access
```

### 7.2 REST
- `POST /v1/detect` body `{text, labels?, source_type?}` → `{spans: [{start, end, label, score, detector, status}]}` (no raw values echoed back beyond offsets).
- `POST /v1/redact` body `{text, policy_name?, jurisdiction?}` → `{text, findings: [...]}`.
- `GET /v1/labels`, `GET /v1/health` (includes model id + adapter version).

---

## 8. Training (Phase E)

1. **Datagen**: templates per document family (email, support ticket, invoice, contract clause, CSV row, log line, chat). Faker fills values; the generator records exact span offsets. Hard negatives: UUIDs, order numbers, ISBNs, version strings, timestamps, hex hashes, config/env lines, code snippets.
2. **Fine-tune**: LoRA on `fastino/gliner2-privacy-filter-PII-multi` (keep existing PII tuning). Config holds lr, epochs, batch size, LoRA rank/alpha, seed, label file.
3. **Calibrate**: per-label threshold sweep on a held-out split of synthetic data, written to the artifact.
4. **Artifact**: `artifacts/<version>/` with adapter weights, `labels.yaml`, `thresholds.yaml`, `train_config.yaml`, `data_manifest.json` (hashes of training files), eval report.
5. **Gate**: an artifact is promotable only if `pii eval` passes `eval_gates.yaml` on `data/gold`.
6. **Verifier**: binary classifier (`microsoft/deberta-v3-small`, MIT) over `[label] [SEP] left context [SPAN] candidate [/SPAN] right context`. First version trained on synthetic data: true spans plus hard negatives of the same shape (order numbers that look like SSNs, version strings that look like dates). Later versions add exported review decisions (R-TRN-5). Packaged under `artifacts/verifier/<version>/` and promoted only if it lowers the benign false-positive rate without dropping high-risk recall below the gate.

Bootstrapping: until the first verifier artifact exists, `artifact_path` is null and grey-zone spans go straight to the uncertainty policy (R-DET-9). The engine still works, with more spans in the review queue.

**Do not invent the `gliner2` training API.** Read the installed package source/docs and the GLiNER2 GitHub repo first; if LoRA is not native, wrap with `peft` and note it in the PR.

---

## 9. Implementation plan (tasks)

Work in order. Each task ends with tests passing, `ruff` and `mypy` clean, and a short summary of what changed. Stop at each ★ checkpoint for review.

### Phase A: Foundations
- **A1** Scaffold repo per §3.1, `pyproject.toml`, ruff/mypy/pytest config, CI workflow (lint, type, unit tests). *AC: `pytest` runs green on an empty suite; CI file present.*
- **A2** Data models (§4), `OffsetMap` with round-trip tests. *AC: R-ING-3 tests.*
- **A3** Config loading + validation (pydantic) for labels, engine, policy, gates. *AC: invalid configs raise clear errors.*
- **A4** Audit module: salted value hashing, findings JSONL writer, log redaction filter. *AC: R-OUT-1, R-OUT-2 (test that scans a log capture and asserts no fixture PII value appears).*

### Phase B: Rules detector ★
- **B1** Recognizers: email, phone (`phonenumbers`), payment card + Luhn, IBAN + mod-97, ABA routing, US SSN, IPv4/IPv6, MAC, secrets (AWS access key, generic bearer/JWT, PEM private key, high-entropy token with context keyword), postal code (US ZIP), date of birth with context keyword.
- **B2** Context-word boosting/penalty (e.g., "SSN", "card", "DOB").
- *AC: R-DET-2. ≥ 10 positive and ≥ 10 negative fixtures per recognizer, including near-misses (bad checksum, wrong length).*

### Phase C: Model detector + merge ★
- **C1** `ModelDetector` wrapping `gliner2`; loads once; labels + descriptions from config. Verify the real API by reading the package.
- **C2** Chunker with overlap and boundary de-duplication. *AC: R-DET-3, including an entity straddling a chunk boundary.*
- **C3** Merger + thresholds + `needs_review`. *AC: R-DET-5, R-DET-6 with table-driven tests.*
- **C4** Resolution stage: `Resolver` interface; context-signal resolver; verifier wrapper (loads an artifact if configured, otherwise skipped); uncertainty-policy resolver; external-adjudicator plug-in interface with a mocked test only. *AC: R-DET-7, R-DET-9, R-DET-10, R-DET-11, R-NFR-2 (a test runs the full pipeline with sockets blocked and asserts no network access).*
- Model tests are marked `@pytest.mark.model` and skipped when weights are unavailable.

### Phase D: Sources, policy, transforms, interfaces ★
- **D1** Extractors for all R-ING-2 types with offset maps; `skipped` handling. Fixtures generated programmatically (no binary blobs > 200 KB).
- **D2** Filesystem connector (globs, max size) and Postgres connector (schema introspection, sampling, streaming rows).
- **D3** Column classifier. *AC: R-DET-8.*
- **D4** Policy engine (first-match, scoping, default action). *AC: R-POL-1, R-POL-5.*
- **D5** Actions + SQLite vault + writers (files, Postgres target schema). *AC: R-POL-2..7; determinism test for pseudonymize across two tables; proof that source tables are unchanged.*
- **D6** `pipeline.py`, CLI, FastAPI app. *AC: R-API-1..3; integration test: scan + redact a fixture directory and a testcontainers Postgres DB end to end.*

### Phase E: Evaluation and training tooling ★
- **E1** Gold loader, span metrics (exact + partial), per-label/per-source breakdown, benign FP rate, gate checks, JSON + Markdown report. *AC: R-EVL-1..3 with hand-computed metric fixtures.*
- **E2** Synthetic datagen with templates and hard negatives. *AC: R-TRN-1; generated offsets verified by re-slicing text.*
- **E3** LoRA fine-tune script + artifact packaging + threshold calibration. *AC: R-TRN-2, R-TRN-3; a smoke test trains for a few steps on a tiny CPU dataset (marked `slow`).*
- **E4** Verifier: `pii train-verifier` and `pii export-reviews`; training set built from synthetic positives and hard negatives; artifact packaging; eval comparing pipeline with and without the verifier. *AC: R-TRN-4, R-TRN-5; a `slow` smoke test trains for a few steps on CPU.*
- **E5** Baseline report: run `pii eval` for rules-only, stock model, rules + stock model on whatever gold data exists; commit the report under `reports/`.

---

## 10. Definition of done (v1)
- All requirements have passing tests; coverage ≥ 85% on core.
- `pii redact` processes a mixed fixture folder (pdf, docx, xlsx, csv, eml) and a Postgres schema end to end with the example policy.
- No raw fixture values appear in logs, findings or reports (automated check).
- `pii eval` runs and produces a baseline report; gates config is wired (passing gates is a Phase E fine-tune outcome, not a v1 blocker).
- README covers install, config, CLI, API, and the training workflow.

## 11. Open questions (defaults in brackets; build with the default, flag if it blocks)
1. Custom confidential labels and their descriptions [use the three placeholders in §5].
2. Languages in scope [English first; keep labels language-agnostic].
3. Deployment target [container image; no cloud-specific code].
4. First SaaS source after v1 [undecided; keep `Connector` interface generic].
5. Uncertainty policy per risk tier [high: redact when in doubt; medium and low: human review]. Confirm with product and legal.
6. Self-hosted LLM adjudicator for customers who ask for it [plug-in interface only in v1; no external LLM ever by default].
7. Vault for production [SQLite in v1 behind `Vault` interface; KMS-backed later].
