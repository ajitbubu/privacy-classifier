# Proposed FastAPI contract
Mount under /v1/transformations in existing routes.py; browser uses existing same-origin /api proxy, CSRF guards and session gate. All IDs opaque UUID, all times UTC ms, unknown fields forbidden. No new public endpoint or auth stack. Scope derived from authenticated named principal and verified source grants. Legacy /v1/detokenize unchanged. Expose readiness in /v1/limits and operators.

| Method/path (relative) | Permission | Request / response |
|---|---|---|
| GET /operators | transform_read | 200 list operator id, schema, input/output kinds, readiness and reason |
| GET /policies | transform_read | 200 scoped cursor page |
| POST /policies | transform_policy_write | 201 policy + revision draft |
| POST /policies/{id}/revisions | transform_policy_write | 201 new immutable draft; base revision required |
| POST /policies/{id}/validate | transform_validate | 200 validation result bound to revision/source snapshot |
| POST /policies/{id}/execution-approval | transform_execute_approve | 201 decision bound to plan digest |
| POST /preview | transform_preview | 200 bounded synthetic or authorized masked sample; no vault writes |
| POST /runs | transform_execute | 202 queued run; Idempotency-Key required |
| GET /runs | transform_read | 200 scoped paginated list |
| GET /runs/{id} | transform_read | 200 state/progress/reason |
| POST /runs/{id}/cancel | transform_execute | 202 cancellation requested, 409 if already released |
| GET /runs/{id}/assessment | transform_review | 200 sanitized metrics or 409 not ready |
| POST /runs/{id}/approve | transform_release | 200 released or rejected; independent reviewer |
| GET /artifacts/{id} | transform_download | 200 released metadata only |
| GET /artifacts/{id}/content | transform_download | 200 streamed released output; authorization rechecked |
| POST /decrypt | decrypt | 200 authorized single value; no-store; disabled if provider absent |

## Example create policy
```json
{
  "name": "analytics-copy",
  "input_kind": "table",
  "release_intent": "internal_protected",
  "rules": [
    {"selector": {"column": "name"}, "operator": "suppress", "config": {"mode": "null_cell"}},
    {"selector": {"column": "age"}, "operator": "generalize", "config": {"mode": "numeric_bin", "width": 10}},
    {"selector": {"column": "customer_id"}, "operator": "pseudonymize", "config": {"namespace": "customer-local", "key_ref": "approved-key-alias"}}
  ],
  "criteria_profile_id": "approved-internal-profile"
}
```
Response 201: {policy_id, revision_id, version, digest, status:"draft"}. Source and destination bound at validation, not arbitrary connection strings.

## Discriminated operator union
| operator | config required/allowed |
|---|---|
| suppress | mode null_cell/drop_column/drop_row/replace_literal; literal only for replace; approved predicate DSL only for row |
| generalize | mode numeric_bin/date_granularity/geography; positive Decimal width or granularity or versioned taxonomy |
| mask | mode full/partial; bounded prefix/suffix; allowlisted mask glyph |
| redact | style blackout/asterisks/label; verified span IDs for files |
| tokenize | namespace, vault_ref, canonicalization_version |
| pseudonymize | namespace, key_ref, canonicalization_version; full HMAC |
| randomize | distribution from registry, finite bounds, approved magnitude; no user seed for security |
| encrypt | key_ref, envelope_version |
| aggregate | approved group fields, measure enum, minimum group size; dataset only |
| synthesize | approved model profile, row limit, constraints; dataset only |

Rules use exactly one selector type (column, bounded JSON pointer, span_ref, dataset); no arbitrary JSONPath evaluation, SQL or regex execution. Validate type compatibility, duplicates, null behavior, output schema, relationships, known entity classification and size limits. Preview synthetic by default; real samples separately granted and audited, never raw by default, no persistent browser storage. No token/key side effects.

## Execution and release
Validate request: revision_id, source_ref, destination_ref, snapshot_ref. Response: valid, plan_digest, source_digest, schema_digest, output_schema, warnings, errors; no row data. Execution approval: revision_id, plan_digest, decision, reason_code; separate named approver. Run create: revision_id, plan_digest, execution_approval_id; headers Idempotency-Key and existing CSRF where applicable. Response: run_id, state:"queued", created_ms. Same key/digest returns original run; changed payload 409. Run response: state, processed_rows, total_rows nullable, failure_code nullable, assessment_ready, timestamps. Release approval: decision, artifact_digest, assessment_digest, reason_code; server verifies freshness, matching actor separation and vault commit, atomically transitions state or rejects. No endpoint can set anonymous outcome directly. Download uses authenticated streaming with no-store; no raw storage path or long-lived URL. Decrypt request uses artifact_ref, opaque authorized value reference and controlled reason; no bulk or arbitrary ciphertext oracle.

## Errors and operational constraints
400 malformed, 401 unauthenticated, 403 missing capability/CSRF, 404 invisible or cross-scope object, 409 stale plan/state/idempotency conflict, 413 size limit, 422 invalid config, 429 quota, 503 dependency unavailable. Use existing error envelope conventions, fixed reason codes (STALE_PLAN, UNSUPPORTED_OPERATOR, RISK_GATE_FAILED, VAULT_UNAVAILABLE, SCOPE_DENIED), correlation ID; do not echo inputs or exception details. Cursor pagination scoped and bounded; filter/sort allowlisted; rate-limit previews and privileged actions centrally. M0 sets explicit request/row/byte/time/queue limits. Contract tests cover every route including cross-scope ID, CSRF, stale state, malformed union, and disabled feature. Proposed names may be adjusted to current repo conventions through recorded decision.
