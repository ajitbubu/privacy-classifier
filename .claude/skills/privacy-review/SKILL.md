---
name: privacy-review
description: Review a privacy-classifier diff against the project's non-negotiable rules (no values or filenames logged, explicit failures, no silent truncation, local-only models, spec citations, connector safety). Use before committing or opening a PR, or when asked to review a change in this repo.
---

# Privacy review of a diff

Category: Code Quality & Review. Read the whole diff (`git diff`, or `git diff main...HEAD`),
every hunk. For each area the diff touches, read the linked checklist and apply it. Report
findings as `file:line`, most severe first, with the rule broken and a fix; say "none" for an
area that passed.

| The diff touches | Read |
|---|---|
| Logs, errors, API responses, stored columns, alerts, exports | [data-handling.md](data-handling.md) |
| Error handling, fallbacks, limits, partial reads, coverage | [failures.md](failures.md) |
| Detectors, model, merge, resolution, normalization, policy | [detection.md](detection.md) |
| HTTP clients, connectors, model loading, sign-in | [network-and-models.md](network-and-models.md) |
| The web UI or API routes | [ui-and-api.md](ui-and-api.md) |
| Any change: tests, citations, staging | [process.md](process.md) |
