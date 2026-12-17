# Delivery plan
All milestones are proposed, dependencies mandatory. No calendar estimates until baseline and staffing are known.
| Phase | Deliverables | Exit gate | Owners |
|---|---|---|---|
| M0 | Source inventory, current migrations, CI baseline, threat model, decision register, prefix registration | Engineering + privacy + security approval | Tech lead, security, DBA |
| M1 | Registry, versioned drafts, validate, synthetic preview, suppression/generalization, UI | Feature off by default; contract and regression tests | Python + React |
| M2 | Scoped HMAC, KMS and vault coordination, encryption | Key/rotation/erase/fault tests; no release yet | Security + backend |
| M3 | Typed SQL/CSV/JSON, streaming, file adapters, immutable quarantine | Source immutability, schema and FK proof | Data engineering |
| M4 | Aggregation, bounded randomization, optional synthetic | Small-cell and leakage tests | Privacy science |
| M5 | Risk, approvals, audit, release gateway, retention, ops | All applicable acceptance tests, independent signoff | QA + DPO + SRE |

M1–M4 may demonstrate only synthetic fixtures or quarantined outputs, not release personal data. M5 can be pulled forward for a minimal protected-copy vertical slice, but no governance control may be bypassed. Advanced operators separately flagged until their gates pass.

## PR sequence
1. Docs/prefix only; 2. registry and schemas; 3. scoped metadata and migrations; 4. policy/preview UI; 5. typed execution + quarantine; 6. risk + approval + release foundation; 7. scoped keyed operations and vault; 8. aggregation/randomization/synthetic; 9. hardening and operations.
Each PR has requirement IDs, tests, migrations, compatibility notes, failure handling and rollback notes. No new dependencies without review.

## Decision register (blocking)
| Decision | Default pending approval | Gate |
|---|---|---|
| D08 scope | Single private installation; do not market multi-tenancy | M0 |
| D09 release context | Internal protected copy; anonymous external exports disabled | M0/M5 |
| D10 linkage | Dataset-specific namespace; cross-source requires approval | M2 |
| D11 vault | Legacy unchanged; new scoped v2 only after recovery design | M2 |
| D12 KMS/HSM | New encryption disabled without approved provider; no silent fallback | M2 |
| D13 connectors | Select certified source/target combos; no arbitrary destination | M3 |
| D14 retention | No indefinite staging; owner approves TTL, legal hold and erasure workflow | M0/M5 |
| D15 privacy metrics | Reviewer sets contextual thresholds; no universal k | M5 |
| D16 SLOs | Benchmark current installation, set throughput/memory/queue limits | M0/M3 |
| D17 synthetic | Fixture-only initially; trained models explicitly approved | M4 |
Record decision owner, date, alternatives, rationale, effective revision and tests. Unresolved gates disable impacted capabilities.

## Rollout and rollback
Deploy metadata migration first with backup and restore rehearsal. Enable flags in isolated staging, then synthetic canary and approved protected-copy pilot. Monitor queue age, failure codes, memory, vault recovery backlog, audit delivery and release counts (no raw labels). Stop new runs on incident, revoke grants, fence workers, quarantine unfinished outputs and reconcile vault. Roll back application flag/version only when schema compatibility verified; forward fix migrations, never destructive downgrade. Independently review already downloaded artifacts; revocation cannot undo external copies.
