# Acceptance and release signoff
All criteria pending. AC IDs align with spec section 11; F IDs refer to test-plan.md.
| ID | Pass condition | Evidence |
|---|---|---|
| AC-01 | Feature disabled, legacy scan/redaction/CLI/policy/vault behavior unchanged | F01 |
| AC-02 | Suppress affects output only, null/drop semantics correct, reviewer finding suppression untouched | F01,F02 |
| AC-03 | Source unchanged; only approved isolated staging and publication; failure quarantined | F03,F15 |
| AC-04 | Typed copies retain required scalar types, constraints and joins or explicitly refuse | F02,F03 |
| AC-05 | HMAC join scope and version explicit; no leaks/collision in supported test scale | F04 |
| AC-06 | Secure random namespace token, committed valid mapping before release | F05,F15 |
| AC-07 | Vault outage/key mismatch/expiry/erase/conflict fail closed | F05 |
| AC-08 | AEAD with scoped AAD, nonce uniqueness, managed keys and authorized decrypt | F06 |
| AC-09 | Small cells, complementary suppression and repeated-query disclosure reviewed | F07 |
| AC-10 | Synthetic constraints and leakage tests; never automatically anonymous | F08,F16 |
| AC-11 | Independent format validation, re-scan and contextual risk; failed gate blocks download | F07,F09 |
| AC-12 | Named separate approval and execution; no self-release or stale authorization | F10 |
| AC-13 | Durable minimal audit of success/failure, no PII or keys | F11 |
| AC-14 | Cross-scope reads/writes/preview/download denied | F10 |
| AC-15 | Capability-driven UI and independent server validation | F10,F12 |
| AC-16 | Offline deployment, no default external egress, resource budgets verified | F08,F13 |
| AC-17 | Existing CI/lint/type/coverage/build/E2E pass | F01,F13 |
| AC-18 | Current migration heads upgrade both stores; backup/restore demonstrated | F14 |
| AC-19 | Cancellation/retry/crash no partial publication or orphan mappings | F05,F15 |
| AC-20 | No automatic anonymity claim from operations or numerical thresholds | F07,F16 |

## Release checklist
- [ ] M0 scope, release context, retention, key provider and SLO decisions signed.
- [ ] All applicable AC evidence links verified against exact release commit.
- [ ] Security threat model, penetration test and privacy residual-risk review signed.
- [ ] Migrations, backup/restore, rollback, monitoring and incident runbook rehearsed.
- [ ] Feature flags default off; approved pilot only; inaccessible unsupported operations.
- [ ] No raw PII in sample fixtures, logs or receipts.
- [ ] Independent release officer approves artifact-specific release.
- [ ] Optional advanced flags certified separately; unimplemented items clearly disabled.

Signoff fields: release commit, environment, enabled operators, evidence report IDs, unresolved risks, decision owner, QA, engineering, security, privacy officer, operations, dates. Any not-applicable criterion requires documented rationale and disabled related capability; core auth/risk/audit gates cannot be waived.
