# Proposed persistence contract
Use SQLAlchemy Core, String(36) UUID identifiers, UTC integer milliseconds, portable JSON serialization with canonical hashing; verify current conventions/head in M0. All tables scoped; composite unique (scope_id,id) plus composite foreign keys prevent accidental cross-scope references. Scope server-derived, not supplied by client. Do not assume existing tenant support. No PII, token values, raw samples, credentials, key bytes or SQL text in metadata.

| Table | Columns (besides scope_id, id) | Constraints/indexes |
|---|---|---|
| transformation_policies | name, created_by, created_ms, retired_ms | unique scope/name |
| transformation_revisions | policy_id, version, status, input_kind, rules_json, criteria_json, digest, created_by, created_ms | unique scope/policy/version; immutable content; index status |
| transformation_runs | revision_id, source_ref, snapshot_digest, schema_digest, plan_digest, destination_ref, requested_by, idempotency_key, request_digest, state, generation, lease_until_ms, created_ms, started_ms, finished_ms, failure_code, stats_json | unique scope/actor/idempotency_key; state index; scoped FK to revision |
| transformation_artifacts | run_id, storage_ref, content_digest, key_ref, media_type, bytes, rows, status, released_ms, expires_ms | unique opaque storage_ref; index expiry/status |
| transformation_assessments | run_id, artifact_id, artifact_digest, criteria_digest, evaluator_version, context_json, metrics_json, outcome, created_ms | immutable; FK run/artifact; index run |
| transformation_approvals | revision_id, run_id nullable, intent, binding_digest, actor, decision, reason_code, created_ms, expires_ms | intent execution/release; release requires run; unique actor/intent/binding |
| transformation_events | run_id nullable, sequence, actor_ref, event_type, reason_code, safe_details_json, prev_hash, entry_hash, created_ms | unique scope/sequence; append-only |
| transformation_outbox | run_id, kind, payload_ref, generation, state, retry_count, next_attempt_ms | index state/next_attempt; unique run/kind/generation |
| transformation_vault_intents | run_id, batch_ref, version, state, generation, created_ms | unique scope/batch_ref; no token values |

Use CHECK constraints for enums and nonnegative counters, nonnullable digests and timestamps where required; service additionally verifies matching run/artifact/revision. Policy updates create new revisions and invalidate pending approvals. Audit events for failed or denied operations may lack run_id. Idempotency keys bounded and nonsecret; different request digest yields conflict. Transactions commit state changes, events and outbox together. Audit chain sequence locking per scope; periodically anchor signed digest outside mutable DB. No cascading delete of evidence; retention-aware tombstones and authorized purge.

## Separate vault database (v2, proposed)
Preserve legacy vault schema/keys. New namespace schema:
- vault_domains: scope, namespace_id, entity_kind, canonicalization_version, key_version, status; unique scope/namespace/entity.
- vault_mappings: domain_id, token (secure random >=128 bits), lookup_hmac (full SHA256), ciphertext, nonce, wrapped_key_ref, aad_version, key_version, state, expires_ms; unique token and domain/key_version/lookup_hmac; nonce uniqueness enforced per DEK or use one-time DEK.
- vault_batches: batch_ref, run_ref, generation, state, expires_ms; unique batch_ref.
- vault_batch_members: batch_ref, mapping_id, created_for_batch; unique pair.
- vault_tombstones: domain_id, keyed erasure marker, generation, expiry policy; prevent in-flight reissue.
- vault_access_events: actor_ref, purpose_code, outcome, opaque correlation ID, created_ms; no plaintext/token in new events.

Scope and domain bound into HMAC and AEAD AAD; distinguish lookup, encryption and pseudonym keys. Separate DB credentials and service permissions; no metadata-store direct lookup. For rotation, retain old key IDs for decrypt, dual-read lookup index and migrate under lock; preserve token identity and verify old/new key collision handling. HMAC pseudonym rotation needs approved rekey/mapping plan for joins, never silently change join keys.

## Migration and recovery
Inspect alembic heads (metadata and vault) before naming migrations; use forward-only additive migrations with constraints and indexes, no destructive legacy changes. Run upgrade from current schema with representative existing data on SQLite and PostgreSQL; verify backup/restore/replay and deployment compatibility. Use unique constraints for concurrent claims, compare-and-swap generations for retries, and restricted DB roles. SQLite test mode does not certify distributed concurrency. Retention schedules approved per data class; quarantine, models and keys included. Hold handling must not permit normal release. Restore reconciles vault intent journal and erasure tombstones before serving requests.
