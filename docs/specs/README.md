# Specs and how code cites them

Every behaviour in this repo comes from a written spec. Code and tests point back to the spec item
they implement with a prefixed citation, so a reader can go from a line of code to the requirement
or decision behind it, and a check can tell when the two drift apart.

## Spec documents

| Prefix | Document | What it holds | Example citations |
|---|---|---|---|
| `PRD` | [prd-upload-scan-redaction.md](prd-upload-scan-redaction.md) | Product requirements for upload, scan control, results and redaction styles: U1-U9, C1-C10, P1-P10, S1-S9, V1-V7, R1-R10, X1-X10, each with a build status | `PRD X3`, `PRD C1, C8` |
| `gap` | [../plans/2026-11-11-requirements-gap-plan.md](../plans/2026-11-11-requirements-gap-plan.md) | Scheduled source scanning: CEO decisions D1-D29, eng decisions `eng D1`-`eng D11`, tasks T1-T20, C1-C4, outside-voice O1-O10, amendments A1-A15, gate G0, RG1 | `gap T10`, `gap eng D7`, `gap O3` |
| `serve` | [../plans/2026-11-17-tls-ui-serving-plan.md](../plans/2026-11-17-tls-ui-serving-plan.md) | TLS and serving the UI in production: decisions D1-D4, tasks S1-S7 | `serve S1`, `serve D2` |
| `web` | [../plans/2026-11-21-web-design-completion-plan.md](../plans/2026-11-21-web-design-completion-plan.md) | The handed-over UI designs (Overview, Sources, Findings, Policies, Redaction, Reports and the redrawn flow screens) and the PRD's Partial and Not built rows: decisions K1-K18, tasks W1-W30 | `web K1`, `web W13` |
| `infra` | [recommendation-infra.md](recommendation-infra.md) | Distributed discovery from 500 TB to 2000 TB and beyond: requirements R1-R42, decisions D1-D18, implementation tasks T1-T20 and verification scenarios F1-F20; complete architecture refinement in section 14; Word companion in recommendation-infra.docx | `infra R4`, `infra T3`, `infra F1` |
| `sap` | [sap-connector-spec.md](sap-connector-spec.md) | SAP connector architecture and build specification: current S/4HANA OData, SuccessFactors OData, HANA SQL and ECC/S/4 RFC state; requirements R1-R20, prioritized build backlog and acceptance criteria | `sap R6`, `sap R12`, `sap R16` |
| `ui` | [../plans/2026-11-14-upload-ui-eng-review.md](../plans/2026-11-14-upload-ui-eng-review.md) | Upload scan, redaction and web UI: decisions D1-D27 (cited as `eng D<n>`), tasks T1-T13, ET1-ET6, DT1-DT10, outside-voice O1-O9, design decisions 1A-7C | `ui eng D15`, `ui design 3B`, `ui ET3` |

[pii-engine-spec.md](pii-engine-spec.md) is the v1 engine plan (GLiNER2-PII, merge, local resolution,
more redaction actions, training). It has no prefix of its own: it is adopted through gap tasks
T21-T28, so code cites the gap task (`gap T24`) and the gap task quotes the requirement there
(`plan R-DET-5`). The table at the top of that file shows what is built.

The Overview screen hand-off spec that commits 19ebb73 and f7d4232 follow is not in the repo yet.

## Rules

1. Cite with the prefix every time: `# gap T11`, `/* ui design 2B */`. One prefix covers a list:
   `ui eng D4, D13, D17` or `ui design 1A, 1C and eng D24-D26`. The two plans reuse the same IDs
   (both have a T5, a D6 and an O3), so an ID without a prefix is ambiguous and the check rejects it.
2. Put the citation where the behaviour lives (module docstring, function, component) and in the test
   that proves it (test docstring or `describe`/`it` name or a comment above it).
3. A PRD requirement marked **Built** or **Partial** must be cited by at least one code file and at
   least one test. One marked **Not built** must not be cited; build it, then change its status.
4. A change that departs from a spec item records why in that spec: a Notes cell in the PRD, or a
   decision in the plan's ledger. Then the code cites that decision.
5. A new feature starts as a spec item (a PRD row or a plan task) before code is written.

## The check

`tests/unit/test_spec_traceability.py` runs with `pytest`, so CI enforces it on every push. It reads
`src/`, `tests/`, `web/src/`, `web/e2e/` and `deploy/` and fails when:

- a citation names an ID its document does not contain;
- an unprefixed citation (`eng D7`, `design 3B`, `plan T10`, `(T11)`, `ET3`) is left in code;
- a Built or Partial PRD requirement has no citation in code or in a test, or a Not built one is cited;
- a task the gap plan marks done (`- [x]`) is cited by no test.



## Privacy Transformation Engine

- [Master Specification](privacy-transformation/spec.md)
- Status: Proposed
- Product: Data Safeguard
- Scope: Privacy-preserving data transformations
- Dependencies: Discovery, Classification, Redaction,
  Policy Engine, Token Vault and Connector Framework.