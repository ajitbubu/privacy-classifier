# Architecture — proposed integration

## Decisions
- D01: Extend pii_app and existing React/Vite UI, not Next.js or another discovery engine.
- D02: Keep legacy redaction, CLI, policies, vault and SQL copy behavior unchanged; ship separately gated v2 workflow.
- D03: Read-only sources and encrypted quarantine; no in-place production mutations.
- D04: Scope is server-derived. Default deployment is single isolated installation until tenant isolation is proven.
- D05: Reuse jobs ledger where supported; PostgreSQL required for distributed workers. SQLite for local supported store/testing only; no claim of distributed lease safety.
- D06: Publication is a logical commit behind an access gateway, not a direct write to consumer-visible SQL tables; separately review database cutover adapters.
- D07: No anonymity claim based only on an operation or a numerical threshold.

```mermaid
flowchart TD
  S[Existing source adapters] --> P[Immutable plan]
  P --> W[Leased worker]
  W --> Q[Encrypted quarantine]
  W --> V[Scoped vault and keys]
  Q --> C[Independent verification]
  C --> R[Risk and utility assessment]
  R --> A{Release authorized?}
  A -->|Yes| O[Immutable artifact and receipt]
  A -->|No| H[Quarantine or reject]
```

## Integration seams
| Existing path | Proposed extension |
|---|---|
| src/pii_app/transform/redact.py | Adapter for positional writers and verification; no dataset aggregation here |
| src/pii_app/transform/redaction_service.py | Reuse approval snapshots, child isolation, generation fencing |
| src/pii_app/transform/vault.py | Versioned scoped service, retain old mappings and endpoint |
| src/pii_app/transform/sql_copy.py | Separate typed_copy.py; retain tokenize_not_for_sql_copies guard |
| src/pii_app/policy/engine.py | Bridge old policy to new versioned registry only where exact semantics match |
| src/pii_app/api/routes.py | Include transformations router with existing auth/CSRF dependencies |
| src/pii_app/jobs/ledger.py and worker.py | Existing queue, leases, scoped job identities, bounded worker pools |
| src/pii_app/store/ | SQLAlchemy Core metadata and forward-only Alembic migrations |
| web/src/App.tsx and shell/sections.ts | Route and nav registration, feature gating |
| web/src/api/client.ts, types.ts, proxyGuard.ts | Same-origin client and proxy guard, no new auth scheme |
| web/src/pages/RedactionStyle.tsx, RedactionPreview.tsx | Preserve fast path; add entry to advanced policy builder |
| web/src/ds/ | Reuse accessible controls |

## Proposed Python strategy seam
Illustrative interface (not executable production implementation):
```python
from dataclasses import dataclass
from typing import Protocol, TypeVar

T = TypeVar("T", contravariant=True)
U = TypeVar("U", covariant=True)
@dataclass(frozen=True)
class Context:
    scope_id: str
    revision_digest: str
    field_id: str
    run_id: str

class Strategy(Protocol[T, U]):
    def apply(self, value: T, context: Context) -> U: ...
```
 separate row/drop sentinel from NULL; dataset operators implement a streaming dataset interface, not scalar apply. Pydantic discriminated union validates config before server-side registry resolution; inject service interfaces for keys/vault/RNG, never user-controlled imports or code. No raw values in exceptions. For numeric bins use Decimal and floor, explicit bounds and null behavior. Masking uses validated grapheme-safe spans, minimum retained length rules; redaction delegates existing coordinate-aware writers and verifies removal; tokenization calls reserve with scoped canonical bytes; HMAC uses domain-separated unambiguous length-prefixed canonical encoding, full digest; secure randomization uses approved bounded distribution and rejects nonfinite values. Encryption delegates authenticated cryptography, aggregation/synthesis are dataset-only. See spec section 5 for operation details. No arbitrary regex execution or SQL expressions.

## Plan and execution
Planner binds connector/source identity, immutable snapshot, schema fingerprint, policy/revision digest, operator implementation versions, destination, explicit classification coverage and relationship graph. Reject overlapping selectors unless an explicitly supported ordered chain; deny unclassified sensitive columns in anonymous candidates. Snapshot must not be a mutable pointer. Use source transaction/snapshot or encrypted immutable staging with digest. Limit scan-to-run drift. Stream typed batches using parameterized binds and connector schema metadata, preserve Decimal/date/timezone/NULL/binary unless explicitly transformed; check unique and FK constraints before publication. Unsupported connector semantics fail closed. Oracle/MSSQL/HANA remain source-only unless individually certified.

## State and recovery
Policy draft -> validated -> execution-approved -> retired; edits create new revision. Run queued -> running -> verifying -> assessed -> awaiting_release -> released. Terminal alternatives failed, cancelled, rejected, expired. Cancellation before publication only. Every transition compare-and-swap on state, generation and lease; approval binds output/assessment digest and expiry. Worker retries only transient failures with bounded backoff. No silent weaker transform. Stage storage and vault intents under run ID; transactionally register intents in metadata; commit vault changes after verified output; mark committed; only then publish via metadata access gate. In crash recovery reconcile durable states, check tombstones and generation, never issue replacement tokens for an expired/erased mapping automatically. Track newly created vs pre-existing mappings; orphan cleanup must not erase shared mappings. Direct SQL output must be staging-only until an approved adapter can guarantee cutover; otherwise export protected file only.

## UI
Routes proposed: /transformations, /transformations/policies/new, /transformations/policies/:id, /transformations/runs/:id. Screens: overview, source schema, rules, synthetic/masked preview, validation, execution approval, run/status, risk/utility, independent release, artifact receipt. Render capability/readiness from server; disable unsupported controls with reason. Operator forms map typed configs; show output type, schema changes, reversibility, scope, residual risk. No raw client persistence, telemetry or external model calls. Keyboard focus, labeled fields, error summaries and accessible status announcements. All actions server-authorized even if UI hidden.

## Alternatives rejected
New queue, new standalone app, direct source mutation, automatic anonymous label, ad hoc key storage, unrestricted SQL and premature vault replacement. M0 must verify interfaces and record ADR deviations.
