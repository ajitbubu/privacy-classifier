# Implementation backlog
All tasks open. IDs are proposed pt Txx; cite requirements and task in implementation and tests after prefix registration.
| Task | Phase | Work / target | Depends | Requirements | Done evidence |
|---|---|---|---|---|---|
| T01 | M0 | Inspect root instructions, source, auth and migration heads; run baseline | — | R01,R16 | Recorded commit, commands and results |
| T02 | M0 | Threat model and decision ledger; agree scope, retention, SLOs | T01 | R12,R15 | Signed decisions |
| T03 | M0 | Register pt in docs/specs/README.md and traceability test | T01 | R16 | Unknown ID test fails |
| T04 | M1 | operations/base.py registry and discriminated configs | T03 | R02,R18 | Invalid configs rejected |
| T05 | M1 | store/transformations.py and migrations | T02,T04 | R03,R13,R16 | SQLite/Postgres migration evidence |
| T06 | M1 | transformations API policy CRUD/validate/capabilities | T05 | R02,R12 | Scope and contract tests |
| T07 | M1 | suppress/generalize scalar and row strategies | T04 | R02,R05 | Boundary and property tests |
| T08 | M1 | React routes, typed forms, synthetic preview | T06,T07 | R14 | Browser tests |
| T09 | M2 | Scoped canonicalization/HMAC, key provider and rotation plan | T02,T04 | R06,R08 | Domain and rotation vectors |
| T10 | M2 | Versioned vault intents, idempotency, erase/rotation fences | T09,T05 | R07,R13 | Concurrent fault tests |
| T11 | M2 | AEAD/envelope adapter, decrypt policy | T09 | R08,R12 | Tamper and authorization tests |
| T12 | M3 | Planner + typed_copy streaming, schema and FK validation | T05,T07 | R04,R05 | Connector fixtures |
| T13 | M3 | Legacy mask/redact adapter and independent scan | T12 | R17 | Format regression |
| T14 | M3 | Worker ledger integration, quarantine, cancellation/recovery | T05,T12 | R04,R15 | Crash and lease tests |
| T15 | M4 | Aggregate suppression and release-history checks | T12,T14 | R09 | Differencing fixtures |
| T16 | M4 | Bounded randomization and utility measures | T12 | R18 | Distribution/bounds tests |
| T17 | M4 | Optional synthetic isolated worker | T14,T02 | R10 | Leakage and offline tests |
| T18 | M5 | Contextual risk engine, direct/QI checks and utility | T13,T14 | R11 | Risk fixture reports |
| T19 | M5 | Independent approvals, release gateway, audit and retention | T18,T05 | R03,R11,R12,R13 | Denial/crash/retention tests |
| T20 | M5 | Enable scoped token/encryption execution only after coordination verified | T10,T11,T19 | R07,R08 | No orphan release |
| T21 | M5 | UI risk, monitor, approvals, download receipt | T19,T08 | R14 | E2E |
| T22 | M5 | Full regression, load, DR, security review and rollout | T19,T21 | R01,R15,R16 | Signed release checklist |
| T23 | M5 | Certify advanced flags individually | T15,T16,T17,T22 | R09,R10,R18 | Per-operator approval |

Task definition of done: code reviewed, linked requirement and test citations, tests run and logged, no secrets or PII in fixtures, feature flags and backward compatibility proven, docs updated, no unresolved high severity vulnerability.
