---
name: new-connector
description: Scaffold a new source connector for privacy-classifier scheduled scanning (a SaaS API, database or file store) with its job schema, saved-source form, fake-server tests and runbook. Use when adding a source kind; not for changing an existing connector.
---

# New source connector

Category: Scaffolding & Templates. First add a gap-plan task
(`docs/plans/2026-11-11-requirements-gap-plan.md`) and ask the user what it cannot settle:
sign-in method, read scope, sampled or full, a new extra and its licence.

Match the shape of the source and read the linked file for its template:

| The source holds | Read |
|---|---|
| Files (drives, buckets, file servers) | [files.md](files.md) |
| Records read as tables over a REST API (CRMs, HR, ERP OData) | [rest-tables.md](rest-tables.md) |
| JSON documents (document stores, message archives, chat) | [json-documents.md](json-documents.md) |
| A SQL database reachable by a driver | [sql-databases.md](sql-databases.md) |

Then, for every shape:

| Step | Read |
|---|---|
| Rules every connector keeps (HTTP, secrets, codes, locators) | [connector-rules.md](connector-rules.md) |
| Every place a kind must be wired in | [wiring.md](wiring.md) |
| The fake server and the tests | [tests.md](tests.md) |
| Runbook and docs | [docs.md](docs.md) |

Other connectors, their forms and saved sources must not change: people rely on working ones.
