# Security and privacy threat model
Assets: raw inputs, findings, staged output, keys, mappings, metadata, assessments and released artifacts. Actors: named operators, reviewers, release officers, key/vault custodians, service workers, malicious insiders, compromised clients and source connectors. Boundaries: browser/proxy/API, API/store, worker/source, worker/quarantine, worker/vault/KMS, release/downloader. Default on-prem/private deployment; no external egress or model inference on personal data.

| Threat | Required control | Verification |
|---|---|---|
| IDOR / cross-scope joins | server-derived scope, scoped queries/FKs, source and target grants; deny shared/roleless identities for new operations | cross-scope matrix |
| CSRF / XSS | reuse session/CSRF and proxy guard; no HTML injection, no sensitive browser persistence; secure cookies/TLS | browser negative tests |
| SQL/selector injection, SSRF | allowlisted operators/schema identifiers; bind values, verified connector registry and network allowlist | malicious payload tests |
| File escape or hidden content | isolated writer, random staging names, typed size/signature checks; independent re-scan incl metadata, OCR and hidden layers | format corpus |
| Weak keys/tokens | approved cryptography, AES-GCM, unique nonce, full scoped HMAC, secure random token, KMS envelope | known vectors/tamper tests |
| Vault race / stale worker | unique constraints, leases, generation fences, durable intents, erase tombstones | crash and race tests |
| Approval bypass | independent named decision, plan/output/assessment digests, release gateway; fail closed | direct API and replay |
| Data inference | contextual QI/linkage/small-cell assessment incl release history | adversarial fixture |
| Log or backup disclosure | fixed codes, safe metadata, encryption, least privilege, retention, restore gating | log scans/DR |
| Resource exhaustion | bounded parser/stream, quotas, timeouts, queue isolation, offline dependency pins | load/fuzz |

## RBAC (new capabilities, proposed)
| Role bundle | Grants |
|---|---|
| Scoped viewer | transform_read |
| Policy author | transform_read, transform_policy_write |
| Reviewer | transform_validate, transform_preview, transform_review |
| Execution approver | transform_execute_approve |
| Operator | transform_execute |
| Release officer | transform_release |
| Consumer | transform_download |
| Vault custodian | vault_manage, explicitly granted detokenize |
| Key custodian | key_rotate, key management; decrypt only separately granted |
| Auditor | scoped sanitized event/receipt access |

These are not automatically inherited from legacy admin/reviewer. Enforce named actor, object scope, purpose and separation of duties in service; requester/author/executor cannot approve their own release, and execution approver independent as specified in M0. Check permission at submission and worker execution/publication; grant revocation fences unfinished job. New v2 detokenization policy requires explicit approval (including whether dual control is needed); legacy endpoint not silently altered. Distributed rate limit for new privileged calls; legacy process-local limit is not a distributed guarantee.

## Key lifecycle
Use provider interface with opaque key aliases, versioned handles, purpose/scope binding, envelope DEKs wrapped by approved KMS/HSM. AES-256-GCM authenticated data includes scope/dataset/field/revision/record identity with unambiguous encoding. Fresh nonce per encryption with enforced per-key uniqueness or one-time DEKs. Never reuse legacy truncated HMAC for join primary keys. Separate index/HMAC/encryption keys; full digest, explicit canonicalization and namespace; no raw hash oracle. No key bytes in env, policy, UI or logs. Legacy file-key migration needs separate approved threat review, key file permissions and tested dual-read strategy. Disable new encryption if provider missing. Rotate via versioned read-old/write-new, validate backups and join migration; revoke compromised key, stop affected runs, assess released copies and follow incident response.

## Risk gate
Define audience, auxiliary data, purpose, applicable rights and plausible adversary. Classify direct identifiers, QIs (combinations), sensitive attributes and unclassified fields. Independently scan output, including metadata and nested values. Compute min group size k, unique fraction, l-diversity and t-closeness where applicable, with documented missing-value treatment, sensitive distributions and distance metric; these are indicators, not anonymity proofs. Assess linkage, singling out, inference, longitudinal/repeated releases, small and complementary cells, exact/nearest synthetic matches and membership leakage. Compare utility via row counts, schema validity, distribution drift, aggregate error and joins. Missing criteria/data or inconclusive reviewer evidence blocks anonymous claim. Tokenized, encrypted and persistent pseudonym outputs stay protected/pseudonymized. Only reviewer-approved context-specific release may carry anonymous_for_approved_release; reassess if audience or auxiliary data changes. No differential privacy claim absent formal mechanism, adjacency and budget accounting.

## Audit/retention
Record actor, action, timestamp, scope, run/revision/plan digest, artifact/assessment digest, decision and reason code, outcome, correlation ID, operator versions. Log successful and denied privileged requests; no raw input, tokens, ciphertext, free text or secrets. Append-only restricted storage plus hash chain and signed external anchors; hash chain alone does not prevent truncation. Durable audit failure blocks privileged release/decrypt. Approved TTL and erasure for quarantine, vault, keys, models, backups and audit; legal hold exception documented, no reissue after erased mapping. Incident playbook: disable flags, revoke grants, fence leases, quarantine, reconcile intents, preserve minimal evidence, notify authorized owner.
