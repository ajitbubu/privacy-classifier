# Data Safeguard — Data Privacy Transformation
## Production implementation specification (spec.md)

**Version:** 1.0 draft | **Date:** December 9, 2026 | **Owner:** Engineering  
**Target:** existing data-classifier project | **Audience:** backend, frontend, platform, QA, security, privacy reviewers

Normative terms MUST, SHOULD and MAY denote required, recommended and optional behavior. This is a proposed implementation contract, not a claim that the current repository has these components. No repository was supplied or inspected. Reconcile existing architecture, versions, authentication, tenancy and deployment conventions before coding. Examples are synthetic. All thresholds below are proposed defaults, not legal safe harbors.

## 1. Objective and scope

Build a policy-driven transformation layer that consumes existing discovery/classification outputs, supports field-level and entity-level transformations, creates a separate protected output dataset, quantifies disclosure risk and data utility, and records approval and release evidence. Support structured relational tables and CSV initially; extend to JSON/XML, documents and images through adapters. Operate on-premises/private cloud without external data transfer. Do not modify source data by default.

### 1.1 Outcomes and terminology

| Mode | Meaning | Release status |
|---|---|---|
| MASKING | Conceal values for a particular audience or extract | Protected personal data |
| PSEUDONYMIZATION | Replace identity using separate mapping or keyed transformation; linkage may persist | Personal data; controlled access |
| ANONYMIZATION_CANDIDATE | Remove or generalize identifying information; assess residual risk in context | Restricted until assessment |
| ANONYMIZATION_APPROVED | Candidate approved against documented threat model, evidence, release audience and policy | Approved for specified release only; not a universal legal conclusion |

Anonymization is a dataset-level outcome, not an operator. Pseudonymization is an outcome too: tokenization and keyed HMAC are possible mechanisms. Masking, encryption, unkeyed hashes, randomization and tokenization alone do not prove anonymity. Never label reversible data anonymous. Account for singling out, linkage, inference, auxiliary information and previous releases. Legal/privacy reviewers determine regulatory applicability and acceptable residual risk; do not auto-certify GDPR, DPDP, HIPAA or other compliance.

### 1.2 Non-goals

No automatic source deletion, irreversible source mutation, external LLM ingestion, custom cryptography, universal anonymity certification, or production detokenization by general users. Dynamic query masking, differential privacy and synthetic data generation are separate future capabilities with dedicated threat models.

## 2. Architecture and boundaries

```mermaid
flowchart TD
    A[Existing connector] --> B[Discovery snapshot]
    B --> C[Classification and profiling]
    C --> D[Policy compiler]
    D --> E[Preview and review]
    E --> F[Approved policy and run]
    F --> G[Isolated transformation workers]
    G --> H[Quarantined output]
    G --> V[Restricted token vault]
    H --> I[Risk and utility validation]
    I --> J{Release approved?}
    J -->|Yes| K[Authorized destination]
    J -->|No| L[Restricted quarantine]
    D --> M[Audit ledger]
    F --> M
    I --> M
    J --> M
```

- Next.js UI/BFF: authenticated session, policy authoring, bounded previews, approval and monitoring; no cryptographic keys, raw vault data or connector credentials in client.
- FastAPI control plane: authorization, object ownership, policy compilation, state machine, idempotency and metadata; never run heavy transformations synchronously.
- Worker plane: queue with at-least-once delivery, isolated tenant-scoped identity, streaming readers and staging writers; bounded CPU/memory/concurrency, network allowlist.
- Metadata PostgreSQL: tenant-scoped datasets, policy revisions, jobs, risk reports and approvals; no raw samples.
- Secure vault: separate service, DB and access policy, KMS/HSM-backed keys, per-tenant isolation.
- Output storage: encrypted staging and released artifacts, separate from source, lifecycle rules and authorization.
- Audit stream: append-only event store with immutable backup and integrity verification.
- Existing classification adapter provides snapshot ID, field path, entity type, confidence, discovery timestamp, schema fingerprint and row count estimate. Treat classifier labels as recommendations and validate compatible types. Never execute arbitrary expressions from classification output.

## 3. Functional requirements

| ID | Requirement |
|---|---|
| FR-01 | Select a classified dataset, immutable discovery snapshot, target mode, purpose and destination. |
| FR-02 | Recommend operators by classification, data type and use case; require human selection for low-confidence or unknown fields. |
| FR-03 | Configure rules with schema-driven parameters, priority and scope; explicit passthrough requires justification. |
| FR-04 | Validate type compatibility, schema drift, overlapping rules, required fields, dependencies and referential integrity. |
| FR-05 | Preview bounded synthetic or authorized masked samples, show before/after, warnings, estimated record impact. |
| FR-06 | Version and approve immutable policy revisions; approval binds policy hash, snapshot and destination. |
| FR-07 | Execute asynchronous copy-only jobs; support progress, cancel, retry, checkpoint and safe failure. |
| FR-08 | Compute dataset-level risk and utility before release; failed/unknown risk blocks anonymous release. |
| FR-09 | Require independent release approval, signed evidence and scoped destination authorization. |
| FR-10 | Maintain token mappings, key versions, rotation, controlled detokenization, audit and retention. |
| FR-11 | Export sanitized policy/risk reports; enforce access and prevent raw identifiers in reports. |
| FR-12 | Support structured, nested and document transformations through versioned adapters; block unsupported formats. |

## 4. Operator registry

Each operator declares ID, semantic version, compatible input/output types, parameter JSON Schema, reversibility, determinism, granularity, sensitivity of output, supported adapters, dependencies and test vectors. Operator selection is allowlisted; no dynamic imports or user scripts.

| Operator | Example | Parameters | Constraints |
|---|---|---|---|
| suppression | John Smith → null | scope: cell/column/row; replacement; predicate | row/column removal planned by dataset compiler; validate nullability, dependencies |
| generalization | 37 → [30,40) | interval, origin, date precision, taxonomy version, prefix length | use half-open numeric ranges; geographic hierarchies need approved mappings |
| masking | 123456789 → *****6789 | visible prefix/suffix, mask character, format template | avoid exposing short identifiers; masking is not anonymity |
| tokenization | CUST-1001 → TKN-random | namespace, stable mapping, key alias, vault policy | cryptographically random ≥128-bit tokens; atomic unique mapping |
| redaction | text containing name → text with [REDACTED] | entity allowlist, replacement, confidence threshold | validate offsets, scan residual content, remove hidden layers |
| randomization | 85000 → 87300 | relative/absolute noise, bounds, quantization | use secure RNG; no differential privacy claim; no repeated independent releases without review |
| pseudonymization | CUST-1001 → PSN-keyed digest | namespace, key alias, canonicalization version | HMAC-SHA256; preserve joins only within authorized linkage scope |

### 4.1 Rules and edge cases

- Null remains null unless explicit suppression or approved null behavior. Distinguish missing, blank and invalid; never silently coerce identifiers to numbers.
- Unicode normalization must be field-specific and versioned; preserve leading zeros and case unless domain semantics explicitly allow otherwise.
- Reject NaN, infinity, out-of-range parameters and unknown properties. Never silently fall back to raw data.
- Changes in output type require a schema migration/projection plan. Validate constraints, FK relations, composite keys, indexes, row counts, nested paths and outbound schema.
- For each direct identifier, require transformation or explicit restricted-mode passthrough. Unknown fields block anonymous release.
- Stable IDs support joins only if canonical identity, namespace, tenant key version and normalization agree. Cross-tenant linking forbidden.
- Regex predicates are not arbitrary code; use predefined safe predicates with bounded evaluation, no unsafe SQL interpolation.
- For redaction, merge overlapping detected spans; maintain original offset convention (Unicode code points versus bytes). PDFs require content removal, OCR-layer/metadata/attachments cleanup and independent verification; images require raster transformation and metadata stripping. Reject unsupported encrypted or malformed documents. A black overlay is insufficient.

## 5. Python strategy implementation contract

Python 3 version and dependency pins must follow the repository baseline. Use Decimal for numeric values, strict Pydantic models, and approved cryptographic libraries. The following reference is intentionally framework-independent; service adapters and persistence need integration. No production secrets included.

```python
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Protocol, Any
import secrets
import hmac
import hashlib
import json

class KeyProvider(Protocol):
    def mac(self, tenant: str, key_ref: str, message: bytes) -> bytes: ...

class Vault(Protocol):
    def get_or_create(self, *, tenant: str, namespace: str,
                      canonical: bytes, key_ref: str) -> str: ...

@dataclass(frozen=True)
class Context:
    tenant: str  # verified principal/job context only
    keys: KeyProvider
    vault: Vault

class Strategy(Protocol):
    def apply(self, value: Any, params: dict, ctx: Context) -> Any: ...

def decimal_value(v):
    if isinstance(v, bool) or not isinstance(v, (int, str, Decimal)):
        raise ValueError("Invalid numeric input")
    d = Decimal(v)
    if not d.is_finite():
        raise ValueError("Non-finite input")
    return d

def canonical_text(v):
    if not isinstance(v, str) or not v or len(v) > 4096:
        raise ValueError("Invalid identifier")
    return v.encode("utf-8")  # v1: exact value; domain normalization separate

class Suppression:
    def apply(self, value, params, ctx):
        return params.get("replacement", None)

class Generalization:
    def apply(self, value, params, ctx):
        if value is None: return None
        d = decimal_value(value)
        step = decimal_value(params["interval"])
        origin = decimal_value(params.get("origin", 0))
        if step <= 0: raise ValueError("Invalid interval")
        low = ((d-origin)/step).to_integral_value(
            rounding=ROUND_FLOOR) * step + origin
        return {"lower": str(low), "upper_exclusive": str(low+step)}

class Masking:
    def apply(self, value, params, ctx):
        if value is None: return None
        if not isinstance(value, str): raise ValueError("String required")
        n = params["visible_suffix"]
        char = params.get("character", "*")
        if type(n) is not int or n < 0 or len(char) != 1:
            raise ValueError("Invalid mask")
        if n >= len(value): n = 0  # never expose entire short value
        return char*(len(value)-n) + (value[-n:] if n else "")

class Tokenization:
    def apply(self, value, params, ctx):
        if value is None: return None
        return ctx.vault.get_or_create(
            tenant=ctx.tenant, namespace=params["namespace"],
            canonical=canonical_text(value), key_ref=params["key_ref"])

class Redaction:
    def apply(self, value, params, ctx):
        if value is None: return None
        if not isinstance(value, str): raise ValueError("String required")
        # spans generated by trusted classifier for the exact input hash
        spans = sorted(params["verified_spans"])
        merged = []
        for start, end in spans:
            if not 0 <= start < end <= len(value):
                raise ValueError("Invalid span")
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else: merged.append((start, end))
        for start, end in reversed(merged):
            value = value[:start] + "[REDACTED]" + value[end:]
        return value

class Randomization:
    def apply(self, value, params, ctx):
        if value is None: return None
        d = decimal_value(value)
        pct = decimal_value(params["percentage"])
        if not 0 <= pct <= 100: raise ValueError("Invalid noise")
        # discrete uniform step in [-1,1], denominator 1e6
        unit = Decimal(secrets.randbelow(2_000_001)-1_000_000)/1_000_000
        result = d + abs(d)*pct/100*unit
        low, high = map(decimal_value, (params["min"], params["max"]))
        if low > high: raise ValueError("Invalid bounds")
        return str(min(high, max(low, result)))

class Pseudonymization:
    def apply(self, value, params, ctx):
        if value is None: return None
        canonical_text(value)
        message = json.dumps(
            ["psn-v1", ctx.tenant, params["namespace"], value],
            ensure_ascii=False, separators=(",", ":")).encode()
        digest = ctx.keys.mac(ctx.tenant, params["key_ref"], message)
        if len(digest) != 32: raise ValueError("Unexpected MAC length")
        return "PSN-" + digest.hex()

REGISTRY = {
    "suppression": Suppression(), "generalization": Generalization(),
    "masking": Masking(), "tokenization": Tokenization(),
    "redaction": Redaction(), "randomization": Randomization(),
    "pseudonymization": Pseudonymization(),
}

def transform(operator: str, value, validated_params: dict, ctx: Context):
    if operator not in REGISTRY: raise ValueError("Unsupported operator")
    return REGISTRY[operator].apply(value, validated_params, ctx)
```

The compiler MUST validate strict per-operator models before calling strategies; verified spans must be injected server-side, never accepted directly from a UI rule. Date, taxonomy, ZIP, prefix and format masking adapters are additional implementations of the same interface. A KMS-backed HMAC provider must authorize key aliases and resolve immutable key versions at compile time. A local HMAC test double uses hmac.new(test_key, message, hashlib.sha256).digest(); never use local test keys in production.

## 6. Policy DSL

```json
{
  "name": "Customer analytics",
  "dataset_id": "ds_example",
  "snapshot_id": "snap_example",
  "mode": "ANONYMIZATION_CANDIDATE",
  "purpose": "Internal aggregate analytics",
  "destination_id": "dest_restricted_analytics",
  "expected_schema_hash": "sha256:example",
  "rules": [
    {"field_id":"f_name","operator":"suppression","version":"1","parameters":{"scope":"column"}},
    {"field_id":"f_age","operator":"generalization","version":"1","parameters":{"interval":10}},
    {"field_id":"f_zip","operator":"generalization","version":"1","parameters":{"kind":"prefix","visible":3}}
  ],
  "risk": {
    "quasi_identifier_field_ids":["f_age","f_zip"],
    "sensitive_field_ids":["f_diagnosis"],
    "k_min":5,
    "l_min":2,
    "max_suppression_fraction":0.05
  }
}
```

Use stable field IDs resolved only against the approved snapshot; JSON Pointer for nested paths and bounded array traversal. Canonicalize JSON with a documented canonicalization method before hashing. Revision immutable once submitted. Schema, classifier, operator, key and taxonomy versions pinned. Any edit invalidates old approval. Risk thresholds cannot be lowered by operators without independent review. No raw secrets or sensitive values in stored rules.

## 7. FastAPI contracts

Base /api/v1/privacy-transform. Auth: existing verified OIDC/session identity through trusted gateway; tenant derived from principal, not request body. Use strict models (extra=forbid), constrained strings and lists, discriminated union per operator and explicit response DTOs. Default max 1000 rules, 100 preview records, 1 MiB metadata request, configurable limits. All IDs below are opaque; actual format aligned to repo.

| Method/path | Request | Success | Permission |
|---|---|---|---|
| GET /operators | optional classification/type | 200 registry and schema versions | policy:read |
| GET /datasets/{id}/fields | snapshot, cursor, limit | 200 field metadata | dataset:read |
| POST /recommendations | dataset/snapshot/field IDs, mode | 200 compatible options and reasons | policy:write |
| POST /policies | policy DSL | 201 draft revision | policy:write |
| GET /policies/{id}/revisions/{rev} | — | 200 revision | policy:read |
| PUT /policies/{id}/draft | DSL, If-Match | 200 new draft | policy:write |
| POST /policies/{id}/revisions/{rev}/validate | — | 200 violations and compiled hash | policy:write |
| POST /previews | revision, sample size | 202 preview ID | preview:run |
| GET /previews/{id} | — | 200 bounded sanitized result | preview:read |
| POST /policies/{id}/revisions/{rev}/submit | rationale | 202 review requested | policy:write |
| POST /policies/{id}/revisions/{rev}/decisions | approve/reject, hash, reason | 200 review state | policy:approve |
| POST /jobs | approved revision, snapshot, destination | 202 job ID | job:run |
| GET /jobs/{id} | — | 200 status, counts, progress | job:read |
| POST /jobs/{id}/cancel | reason | 202 cancel requested | job:cancel |
| POST /jobs/{id}/retry | reason | 202 retry / new attempt | job:run |
| GET /jobs/{id}/risk | — | 200 risk report | risk:read |
| POST /jobs/{id}/release-decisions | report hash, decision, reason | 200/202 | release:approve |
| GET /jobs/{id}/report | — | 200 sanitized evidence | audit:read |
| POST /vault/reveal-requests | token, namespace, purpose, ticket | 202 pending request | vault:request |
| POST /vault/reveal-requests/{id}/decisions | approve/reject | 200 | vault:approve |
| POST /vault/reveal-requests/{id}/consume | one-time grant | 200 minimal original value | vault:consume |

POST mutations require Idempotency-Key (tenant/principal/route scoped; request hash mismatch 409), audit event and authorization. Return 401 for unauthenticated, 403 for forbidden operations, indistinguishable 404 for inaccessible objects, 409 state/duplicate conflicts, 412 stale revision, 422 invalid policy, 429 quota, 503 unavailable KMS/vault. No raw values, stack traces or tokens in error detail.

```json
{"code":"POLICY_SCHEMA_DRIFT","message":"Dataset changed; refresh discovery.","correlation_id":"req_example","violations":[{"field_id":"f_age","code":"TYPE_CHANGED"}]}
```

```json
{"job_id":"job_example","status":"QUEUED","revision":3,"status_url":"/api/v1/privacy-transform/jobs/job_example"}
```

Example FastAPI integration skeleton:

```python
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, Header, status

class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    policy_id: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)
    snapshot_id: str = Field(min_length=1, max_length=128)
    destination_id: str = Field(min_length=1, max_length=128)

class JobAccepted(BaseModel):
    job_id: str
    status: str

router = APIRouter(prefix="/api/v1/privacy-transform")
# require_principal and job_service are existing-repo integration points.
# Service must enforce tenant, RBAC, approval binding and idempotency atomically.
@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED,
             response_model=JobAccepted)
async def create_job(body: JobCreate,
                     idem: Annotated[str, Header(alias="Idempotency-Key",
                         min_length=16, max_length=128)],
                     principal=Depends(require_principal)):
    return await job_service.enqueue(principal, body, idem)
```

## 8. Execution and reliability

Policy states: DRAFT → VALIDATED → PENDING_APPROVAL → APPROVED / REJECTED → RETIRED. Jobs: QUEUED → RUNNING → VALIDATING → QUARANTINED → RELEASE_PENDING → RELEASED. Alternatives: FAILED, CANCEL_REQUESTED → CANCELLED, BLOCKED_RISK, EXPIRED. Only service state transitions allowed; compare-and-swap state version in transactions. No release from FAILED or BLOCKED_RISK.

- Freeze snapshot/high-water mark or use a consistent read transaction; reject drift before processing. Source connector is read-only.
- Build projection and FK dependency graph; map identities consistently across tables; topologically process where possible, stage cycles then validate constraints.
- Partition by stable key range; bounded batch size, backpressure, retry with jitter, dead-letter queue. Store checkpoint and staging manifest atomically with completion marker.
- Randomized outputs must be staged once per batch; replay reads committed stage rather than drawing fresh noise. No raw source in queue. Workers reauthorize tenant, scope, revision, destination on claim.
- Stream output to private staging with checksum and schema manifest; atomic publish via transactional pointer/manifest, never serve partial output. On failure quarantine; cleanup by lifecycle. Cancel stops new batches, records existing partial output and prevents release.
- Connector credentials are fetched from secret manager by narrowly scoped service principal. Destination mappings allowlisted; no arbitrary URL or SQL.
- Costs/limits: per-tenant concurrent jobs, row/byte budgets, worker CPU/RAM and wall-clock limits. Proposed initial target: API metadata p95 <500 ms excluding external calls; preview p95 <5 s for 100 rows on benchmark environment; define throughput from representative 1M-row and 10M-row benchmark, not guessed guarantees.

## 9. Database schema (PostgreSQL logical DDL)

Use UUIDs generated by existing infrastructure. Every tenant-resource relationship must use composite tenant foreign keys. IDs and dates below are illustrative. Add tenant-aware indexing, migrations, rollback, encryption and least-privilege grants. Metadata DB and token vault DB are separate physical security domains.

```sql
CREATE TABLE transform_dataset (
 tenant_id uuid NOT NULL, id uuid NOT NULL,
 connector_ref uuid NOT NULL, name text NOT NULL,
 PRIMARY KEY(tenant_id,id)
);
CREATE TABLE transform_snapshot (
 tenant_id uuid NOT NULL, id uuid NOT NULL, dataset_id uuid NOT NULL,
 schema_hash text NOT NULL, classification_version text NOT NULL,
 source_watermark text NOT NULL, created_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,dataset_id) REFERENCES transform_dataset(tenant_id,id)
);
CREATE TABLE transform_policy (
 tenant_id uuid NOT NULL, id uuid NOT NULL, name text NOT NULL,
 created_by uuid NOT NULL, created_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,id)
);
CREATE TABLE transform_revision (
 tenant_id uuid NOT NULL, policy_id uuid NOT NULL, revision int NOT NULL,
 snapshot_id uuid NOT NULL, destination_id uuid NOT NULL,
 mode text NOT NULL, state text NOT NULL, state_version bigint NOT NULL DEFAULT 0,
 rules jsonb NOT NULL, compiled_hash text, created_by uuid NOT NULL,
 created_at timestamptz NOT NULL, PRIMARY KEY(tenant_id,policy_id,revision),
 FOREIGN KEY(tenant_id,policy_id) REFERENCES transform_policy(tenant_id,id),
 FOREIGN KEY(tenant_id,snapshot_id) REFERENCES transform_snapshot(tenant_id,id)
);
CREATE TABLE transform_job (
 tenant_id uuid NOT NULL, id uuid NOT NULL, policy_id uuid NOT NULL,
 revision int NOT NULL, state text NOT NULL, state_version bigint NOT NULL DEFAULT 0,
 requested_by uuid NOT NULL, input_manifest_hash text NOT NULL,
 output_manifest_ref text, processed_rows bigint NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL, finished_at timestamptz,
 PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,policy_id,revision)
 REFERENCES transform_revision(tenant_id,policy_id,revision)
);
CREATE TABLE transform_checkpoint (
 tenant_id uuid NOT NULL, job_id uuid NOT NULL, partition_id text NOT NULL,
 checkpoint_version bigint NOT NULL, staged_ref text NOT NULL,
 staged_hash text NOT NULL, committed_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,job_id,partition_id,checkpoint_version),
 FOREIGN KEY(tenant_id,job_id) REFERENCES transform_job(tenant_id,id)
);
CREATE TABLE transform_risk_report (
 tenant_id uuid NOT NULL, id uuid NOT NULL, job_id uuid NOT NULL,
 report_hash text NOT NULL, output_hash text NOT NULL,
 outcome text NOT NULL, metrics jsonb NOT NULL, limitations jsonb NOT NULL,
 created_at timestamptz NOT NULL, PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,job_id) REFERENCES transform_job(tenant_id,id)
);
CREATE TABLE transform_decision (
 tenant_id uuid NOT NULL, id uuid NOT NULL, policy_id uuid NOT NULL,
 revision int NOT NULL, job_id uuid, stage text NOT NULL,
 bound_hash text NOT NULL, actor_id uuid NOT NULL,
 decision text NOT NULL, reason_code text NOT NULL, created_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,policy_id,revision)
 REFERENCES transform_revision(tenant_id,policy_id,revision),
 FOREIGN KEY(tenant_id,job_id) REFERENCES transform_job(tenant_id,id)
);
CREATE TABLE transform_idempotency (
 tenant_id uuid NOT NULL, actor_id uuid NOT NULL, route text NOT NULL,
 key_hash text NOT NULL, request_hash text NOT NULL, result_ref text NOT NULL,
 expires_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,actor_id,route,key_hash)
);
CREATE TABLE transform_outbox (
 tenant_id uuid NOT NULL, event_id uuid NOT NULL, kind text NOT NULL,
 payload jsonb NOT NULL, created_at timestamptz NOT NULL, sent_at timestamptz,
 PRIMARY KEY(tenant_id,event_id)
);
```

Add enums/CHECK constraints for states and positive counts, destination and field catalogs, revision immutability triggers, decision-to-job/revision consistency constraints, unique risk report per manifest/version, TTL cleanup and indexes on (tenant_id,state,created_at). Outbox payload contains references, not personal data. Apply ENABLE/FORCE ROW LEVEL SECURITY on every tenant table, with USING and WITH CHECK policies based on transaction-local verified tenant context; runtime DB role must not own tables or BYPASSRLS. Set tenant context through trusted parameterized transaction setup; reset pooled connection context; service-level ownership checks remain mandatory.

## 10. Token vault and key management

Separate security account/service/DB. Tokenize using secrets.token_hex(16) or stronger; use a unique constraint and bounded collision retry. For stable tokens derive a blind lookup index using tenant/namespace/version-scoped HMAC on canonical input (distinct key from pseudonymization and encryption). Vault encrypts original canonical value using approved AEAD (e.g., AES-GCM via maintained library), fresh nonce per encryption key, authenticated associated data binding tenant, namespace, token, schema and version. Wrap DEK with KMS KEK; store ciphertext, nonce, wrapped key and versions, not plaintext.

```sql
-- Vault database only; operational metadata DB never sees these fields.
CREATE TABLE vault_mapping (
 tenant_id uuid NOT NULL, namespace text NOT NULL,
 token text NOT NULL, lookup_key_version text NOT NULL, lookup_mac bytea NOT NULL,
 ciphertext bytea NOT NULL, nonce bytea NOT NULL, wrapped_dek bytea NOT NULL,
 kek_version text NOT NULL, algorithm text NOT NULL, created_at timestamptz NOT NULL,
 expires_at timestamptz,
 PRIMARY KEY(tenant_id,namespace,token),
 UNIQUE(tenant_id,namespace,lookup_key_version,lookup_mac)
);
CREATE TABLE vault_reveal_request (
 tenant_id uuid NOT NULL, id uuid NOT NULL, namespace text NOT NULL,
 token_ref text NOT NULL, requester uuid NOT NULL, approver uuid,
 purpose_code text NOT NULL, ticket_ref text NOT NULL, state text NOT NULL,
 expires_at timestamptz NOT NULL, consumed_at timestamptz,
 PRIMARY KEY(tenant_id,id)
);
```

Stable token pseudocode: verify tenant and namespace permission → resolve pinned lookup key → compute MAC → lookup existing mapping → generate token/AEAD envelope → atomic insert ON CONFLICT on lookup identity, return existing mapping under race → retry only random-token collision. Never log plaintext, lookup hashes, tokens or ciphertext. Use namespace-level locking or migration fencing across lookup key versions; avoid duplicate mappings during rotation.

Key lifecycle: provision tenant-specific domain-separated keys, segregate KEK, lookup HMAC, pseudonym MAC and audit signing. Restrict runtime key usage, record key ID/version not actual key, rotate KEK by rewrap, migrate lookup index with dual reads and coordinated writes, migrate pseudonyms only with deliberate downstream rekey plan. Compromised key: freeze affected releases/reveals, revoke access, investigate and reprocess. KMS unavailable = fail closed; no ephemeral substitute. Backups encrypted, tested restore, key deletion under approved retention and recovery policy.

Reveal: disabled unless enabled per tenant; JIT purpose, ticket, MFA/step-up, separate approver, short expiry, single-use grant bound to actor/token/namespace, consume atomically, rate-limit, no bulk reveal, no caching or logs. Restrict response to authorized secure UI; audit both denied and allowed attempts. HMAC pseudonyms cannot be reversed by the reveal endpoint.

## 11. Privacy risk validation and utility

Risk assessment is mandatory before anonymous candidate release. Set threat model: intended audience, access duration, available auxiliary data, population coverage, previous datasets, frequency and likely adversaries. Review direct identifiers, quasi-identifiers (including combinations, timestamps, free text, rare categories and household/location), sensitive columns, missingness, duplicate people and external linkability.

- Re-scan transformed artifacts including metadata, headings, filenames, nested fields, document hidden layers; unresolved PII blocks anonymous release.
- k-anonymity: group by selected quasi-identifiers across entire output, count distinct subjects when subject-level risk applies, report minimum k, count and fraction below configured k, rare combinations. Null treated as a group, not dropped. A per-batch or sample result is not an exact whole-dataset pass.
- l-diversity: assess distinct sensitive values within each equivalence group, account for nulls explicitly; similarity and skew can defeat diversity.
- t-closeness: compare group and global sensitive distributions using approved distance (e.g. total variation for categorical attributes), report max and failures; define normalization for numeric distance.
- Linkage/singling-out/inference: test realistic auxiliary datasets where authorized, uniqueness and joinability, membership risk and repeated releases. Explicitly report untested attacks and limitations.
- Randomized records: evaluate outliers, repeated release and reconstruction risk; no epsilon claim. Differential privacy later requires bounded contributions, composition accountant and formal mechanism.
- Candidate release: direct IDs removed, no reversible tokens, no unauthorized stable identifiers, required dataset metrics pass, threat model sufficient, utility threshold met, independent approver and destination match. Unknown, unsupported or failed validation blocks release. A numerical risk score must not substitute for evidence.

Reference exact k check (illustrative row-level only):

```python
def k_report(df, qis, k):
    if not qis or k < 2 or df.empty:
        raise ValueError("Invalid assessment")
    counts = df.groupby(qis, dropna=False, observed=True).size()
    return {"min_k": int(counts.min()),
            "failed_rows": int(counts[counts < k].sum()),
            "total_rows": len(df),
            "passed": bool((counts >= k).all())}
```

Production must normalize nulls consistently and handle distributed exact counts; use subject-level group counts where applicable. Avoid leaking small group values in risk reports. If suppression reduces utility below approved threshold, quarantine rather than repeatedly dropping until a numerical pass. Proposed configurable starting thresholds: k≥5, l≥2, max suppression 5%; these are neither sufficient nor legally mandated. Data utility: row retention, null delta, schema/constraint integrity, aggregate error, distribution distance, join completeness, downstream task accuracy. Report per-metric baseline, transformed value, threshold, pass/fail and caveats.

## 12. Next.js configuration UI

Use existing Data Safeguard theme, component library, Next.js/TypeScript and accessible UI. Add navigation Data Discovery → Privacy Transformation. Avoid visually cloning third-party products.

| Screen | Required behavior |
|---|---|
| Dashboard | Job counts, status, release gates, filter by dataset/mode/time; no raw data |
| Dataset selection | Connector, classified snapshot, schema freshness, purpose, destination |
| Rule editor | Field classification/confidence, data type, operator recommendation, compatible dropdown, dynamic parameters, warnings, explicit passthrough |
| Preview | Side-by-side bounded synthetic/masked sample, changed cells highlighted, null indicator, risk warnings; raw preview separate permission |
| Risk policy | QI/sensitive field selection, k/l/t thresholds, utility limits, attacker/release assumptions |
| Review | Diff previous revision, compiled hash, destination, reviewer comments, approve/reject |
| Jobs | Progress, rows processed, partition status, failure codes, cancel/retry controls |
| Risk/release | Metrics, evidence, limitations, blockers, release authorization |
| Vault admin | Key alias metadata, mapping counts, reveal requests; no raw mappings list |
| Audit | Events, filters, sanitized export, correlation IDs |

Proposed routes: /privacy-transform, /privacy-transform/policies/new, /privacy-transform/policies/[id]/[revision], /privacy-transform/jobs/[id], /privacy-transform/vault, /privacy-transform/audit. Use schema versioned registry endpoint to render allowlisted controls; no executable schema scripts. Select masks/ranges/prefixes using typed inputs. Show operator effects: irreversible transformation vs potentially linkable vs reversible; always badge anonymous candidates as unapproved. Handle loading, empty, errors, stale revisions, disabled unauthorized actions (server still enforces), keyboard access, labels and screen reader updates.

```ts
type OperatorId = "suppression" | "generalization" | "masking"
  | "tokenization" | "redaction" | "randomization" | "pseudonymization";
type Rule = {
  field_id: string; operator: OperatorId; version: string;
  parameters: Record<string, unknown>;
};
type OperatorDescriptor = {
  id: OperatorId; version: string; input_types: string[];
  reversible: boolean; schema: Record<string, unknown>;
};
```

UI form uses discriminated types plus runtime schema validation; server independently validates all requests. Server-only API client, authenticated session, explicit DTOs, no shared caching (private/no-store), no sensitive data in URL, browser storage, analytics or error telemetry. Secure HttpOnly cookies, SameSite, CSRF token and origin validation; restrictive CSP and frame-ancestors. Render values as text, no dangerouslySetInnerHTML. Download through authorization-checked endpoint or short-lived scoped signed URL; prevent formula injection in spreadsheet-safe report exports, separate from preserving raw machine-readable data.

## 13. RBAC and segregation of duties

| Role | Permissions |
|---|---|
| Data viewer | dataset:read, policy:read, job:read for scoped resources |
| Policy engineer | policy:write, preview:run, preview:read (masked) |
| Data operator | job:run, job:cancel, job:read on approved revisions |
| Privacy reviewer | policy:approve, risk:read, release:approve; cannot approve own changes |
| Security/key administrator | key lifecycle only; no default data read or reveal |
| Vault requester | vault:request and consume own approved grant |
| Vault approver | vault:approve; cannot approve own request |
| Auditor | audit:read and sanitized reports, read-only |
| Platform service | narrow worker or component-specific scope; no interactive user grants |

Enforce tenant, resource, business unit, dataset and destination scope for every object. No global admin bypass of approval. Raw preview requires separate preview:raw and recorded purpose; disabled by default. Audit privileged access, role changes and denied actions. Recheck access before jobs, release and reveal; revoked access prevents future operations. Define emergency access with documented separately approved process, expiration and post-review.

## 14. Audit evidence and retention

Audit events: operator recommendation, draft/save, validation, preview access, submission/decision, policy version, execution/cancel/retry, checkpoint/failure, risk calculation, release/export, token create (aggregate count), reveal attempts, key rotation/revocation, RBAC changes and retention deletion. Event fields: event UUID, UTC time, tenant, actor/service, action, resource type/id, revision, job ID, result, reason code, correlation ID, policy/report/manifest hash, key version where applicable. Never include raw data, secrets, token values, sensitive payload or unrestricted free-text reasons. Append via transactional outbox; deduplicate by event UUID, immutable/WORM storage, tamper-evident hash chain with signed checkpoints and verification. Critical protected operations fail closed if durable audit intent cannot be recorded.

Evidence pack: policy revision, dataset snapshot fingerprint, operator versions, threat model, metrics, validation scope, limitations, reviewer identity/time, destination, manifest checksum, job totals, exceptions, approvals and release scope. Retention is organization-approved by data class and jurisdiction; proposed starting defaults for confirmation: previews 15 minutes, failed staging 7 days, metadata 1 year, audit per approved records schedule, vault mapping tied to purpose and required reversibility. Deletion includes replicas/backups under documented lifecycle, legal holds and recovery constraints; do not promise instantaneous backup erasure. No permanent retention without explicit policy.

## 15. Threat model and operational controls

| Threat | Required mitigation |
|---|---|
| Cross-tenant IDOR/BOLA | verified principal, scoped queries, composite FKs, RLS, negative tests |
| Injection / unsafe paths | strict schema, parameterized SQL, allowlisted identifiers, normalized paths |
| Malicious connector / SSRF | pre-approved endpoints, egress controls, DNS/redirect validation, no arbitrary URLs |
| Leaked source/preview | read-only source, encrypted staging, masked preview, no logging/caching |
| Vault compromise | separate DB, AEAD, least privilege, KMS, step-up, no bulk reveal |
| Dictionary/linkage attack | keyed MAC, separate namespaces, key isolation, threat model |
| Output reconstruction | contextual risk test, review repeated releases, utility gate |
| Replay / race / duplicate jobs | idempotency, version CAS, atomic checkpoints, unique constraints |
| Incomplete redaction | verify file/offset hash, rescan output and metadata; fail closed |
| Availability / resource exhaustion | limits, queue fairness, bounded workers, backpressure, cancellation |
| Dependency compromise | pinned locks, SBOM, SCA, image signing/scanning, patch process |

Secure transport TLS/mTLS where appropriate, network segmentation, no debug endpoints, allowlisted CORS, auth token issuer/audience/algorithm/expiry validation, safe upload size/type/signature checks, zip-bomb/path traversal protections and hardened XML parsing. Disable arbitrary pickle/YAML object serialization. No external AI API calls with customer data. Metrics only aggregate counts/latency; no field values or high-cardinality sensitive identifiers. Alerts for failed audit writes, KMS errors, vault anomalies, queue lag, risk blocks, tenant quota breaches. Recovery drills verify backups, manifest consistency, key restore and permissions; agree RPO/RTO with platform team.

## 16. Testing and acceptance criteria

| ID | Scenario | Pass criterion |
|---|---|---|
| AC-01 | Suppression cell/column/row | selected target removed, source untouched; constraints validated |
| AC-02 | Generalization boundary | 30→[30,40), 39→[30,40), 40→[40,50); negative numbers and null handled |
| AC-03 | Mask short/Unicode input | never expose entire short identifier; exact configured suffix otherwise |
| AC-04 | Tokenization concurrency | 100 parallel same-identity requests return same token; collision retry; different tenant/namespace unlinkable |
| AC-05 | Redaction | overlap and Unicode spans correct; stale offsets rejected; hidden PDF text and metadata independently checked |
| AC-06 | Randomization | outputs within configured bounds, null preserved; retry reuses committed batch; distribution tests not exact values |
| AC-07 | Pseudonymization | stable same tenant/namespace/key; distinct namespace/tenant; no raw key or original recoverable via endpoint |
| AC-08 | Key compromise/outage | revoked/unavailable key blocks affected operation; audit alert recorded |
| AC-09 | Referential integrity | PK/FK and joins match approved projection across tables; mismatches quarantine |
| AC-10 | Risk failures | small k, low diversity, unresolved identifiers or unknown risk block anonymous release |
| AC-11 | Authorization | unauthenticated, wrong tenant, wrong business unit, self-approval, raw preview or reveal without permission all denied |
| AC-12 | Replay/state | same idempotency key+payload returns same result; different payload 409; stale revision blocked |
| AC-13 | Failure/crash | no partial release; resume from committed manifest; source unchanged |
| AC-14 | Audit | all critical events durable, no raw PII/secrets, hash integrity verified |
| AC-15 | UI | keyboard accessible controls, dynamic schema validation, clear mode badges, no sensitive browser cache |
| AC-16 | Performance | benchmark at 1M/10M rows using representative schema, report rows/sec, peak RAM, disk, error/retry, p95; no OOM under quota |
| AC-17 | Export | only approved scoped target, correct checksum, protected download, no spreadsheet injection in report |
| AC-18 | Lifecycle | expiration, deletion, legal hold and recovery behavior verified |
| AC-19 | Denial and abuse | malformed JSON, extra fields, excessive counts, injection, XSS, CSRF, SSRF, invalid files rejected |
| AC-20 | Release approval | independent reviewer, correct manifest/policy/report hashes; edits invalidate approval |

Test ladder: pytest operator unit tests with boundary/property-based tests; integration PostgreSQL/RLS and KMS/vault test doubles plus staging real KMS integration; FastAPI contract and negative permission tests; queue replay chaos tests; Next.js component and Playwright E2E; accessibility; dependency/secret/SAST scans; penetration test and privacy reviewer sign-off. Use synthetic datasets only in CI. Do not declare tests run until implementation exists.

Example unit cases (adapt imports):
```python
def test_generalization(ctx):
    assert Generalization().apply(37, {"interval":10}, ctx) == {
        "lower":"30","upper_exclusive":"40"}
    assert Generalization().apply(-1, {"interval":10}, ctx)["lower"] == "-10"

def test_masking(ctx):
    assert Masking().apply("123456789", {"visible_suffix":4}, ctx) == "*****6789"
    assert Masking().apply("123", {"visible_suffix":4}, ctx) == "***"

def test_null(ctx):
    assert Pseudonymization().apply(None, {}, ctx) is None
```

## 17. Delivery plan and spec-driven development

| Milestone | Deliverables | Exit gate |
|---|---|---|
| M0 | Inventory repo, contracts, threat model, ADRs, sample synthetic fixtures | architecture/security/privacy approval |
| M1 | Registry, strict policy/compiler, structured suppression/generalization/masking/randomization; preview | AC-01/02/03/06/19 |
| M2 | Vault/KMS, tokenization/HMAC, cross-table mapping, reveal controls | AC-04/07/08/09/11 |
| M3 | Job orchestrator, staging, risk engine, approval and audit | AC-10/12/13/14/20 |
| M4 | Next.js full workflow, nested JSON and redaction adapters | AC-05/15/17 |
| M5 | Load/security tests, deployment/runbooks, pilot and rollback | all acceptance criteria and independent reviewer sign-off |

Proposed modules:
```text
data-classifier/
  backend/privacy_transform/
    domain/                 # policy models, state machines
    operators/              # seven strategies and registry
    compiler/               # schemas, rule checks, planning
    adapters/               # classifier, source and target interfaces
    jobs/                   # queue, checkpoints, manifests
    risk/                   # k/l/t, linkage, utility
    security/               # identity, vault client, KMS interface
    api/                    # contracts, authorization
    repositories/           # migrations and tenant queries
    tests/
  frontend/features/privacy-transform/
    components/             # policy/rule/preview/risk editors
    schemas/                # DTO validation
    server/                 # authenticated server-only API adapter
    tests/
  docs/privacy-transform/
    spec.md
    adr/
    runbooks/
```

Implement incrementally behind tenant feature flags; use additive DB migrations and compatible API versioning; rollback disables new executions/releases without dropping audit or vault state. Track linked requirements in Jira, each PR includes tests, migration impact, privacy threat review and acceptance IDs. CI runs lint/typecheck, pytest, frontend build/tests, SCA, SAST, SBOM and image scans; unresolved critical security findings block release.

## 18. Decisions required before production (not implementation blockers for synthetic POC)

1. Existing repo structure/framework versions, connector/classification DTO and job mechanism.
2. Identity provider, tenant/business-unit scopes, approval matrix and identity propagation.
3. Supported DBs/file types, snapshot guarantees, destination allowlists and data volume.
4. Approved KMS/HSM and deployment model; key rotation and vault retention.
5. Policy purpose, allowed linkage scopes, data classification taxonomy and risk thresholds approved by privacy/legal reviewers.
6. Release audience, external data threat model, legal holds, retention, RPO/RTO and performance SLAs.
7. Licensing and security review for any OCR/redaction, anonymization or DP libraries.

**Definition of done:** all in-scope operators and flows implemented, acceptance tests passing with evidence, no unresolved critical/high security issue without approved exception, source read-only, candidate release gated by independent risk/utility review, vault boundaries verified, documented deployment rollback, and production privacy/security approval. This specification is not evidence that anonymization has already succeeded or that the current product is compliant.
