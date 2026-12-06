---
name: ship-slice
description: Ship one bounded slice of privacy-classifier work end to end: spec entry, code citing it, regression tests, docs, full suite with ruff and mypy, a commit by explicit path, pushed to the open PR. Use for each planned slice (a gap-plan task, a scale-plan slice, a PRD row) once its design is settled.
---

# Ship one slice

Category: Business Automation. The change workflow from CLAUDE.md as one command. Do the steps
in order; read each step's file when you reach it.

| Step | Read |
|---|---|
| 1. Find or write the spec item; ask the user what it cannot settle | [spec-entry.md](spec-entry.md) |
| 2. Code and regression tests, citing the item | [code-and-tests.md](code-and-tests.md) |
| 3. CLAUDE.md, the spec entry's notes, runbooks | [docs.md](docs.md) |
| 4. ruff, mypy, the full suite; a failure that does not reproduce | [verify.md](verify.md) |
| 5. Commit by explicit path and push | [commit.md](commit.md) |

Stop and ask when a step needs a product decision, real accounts, real data or real
infrastructure.
