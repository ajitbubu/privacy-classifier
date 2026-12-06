---
name: drive-local-app
description: Drive the running privacy-classifier web app to verify a change the way a user meets it (upload, scan, review, redact, Sources, Data Inventory). Use after a UI or API change, or when asked to show something working in the app, not just in tests.
---

# Drive the local app

Category: Product Verification. Rules for every walkthrough:

- Synthetic files only (`tests/fixtures/` or text you write); never real documents or the
  folders CLAUDE.md puts off limits.
- Never start a connector scan on a real source; saved sources and schedules stay as they are.
- Never print an API key, a key file or the environment. Screenshots go in the scratchpad.

Pick the app, then the flow your change touched, and read the linked file:

| Situation | Read |
|---|---|
| The user's Docker app at https://localhost:8443 | [docker-app.md](docker-app.md) |
| A dev stack from this checkout (`scripts/start-local`) | [dev-stack.md](dev-stack.md) |
| Upload, configure, scan, review, redact | [upload-and-redaction.md](upload-and-redaction.md) |
| Overview, Sources, Data Inventory, Findings, Reports | [sources-and-inventory.md](sources-and-inventory.md) |
| A page looks wrong or a change is missing | [page-problems.md](page-problems.md) |

Report what you clicked and saw, with screenshot paths, and what you could not check.
