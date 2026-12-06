---
name: ship-slice
description: Ship one bounded slice of privacy-classifier work end to end: spec entry, code citing it, regression tests, docs, full suite with ruff and mypy, a commit by explicit path, pushed to the open PR. Use for each planned slice (a gap-plan task, a scale-plan slice, a PRD row) once its design is settled.
---

# Ship one slice

Category: Business Automation. This is the change workflow from CLAUDE.md as one command.

## 1. Spec first

- Find the item behind the work (`docs/specs/README.md` lists the documents and citation
  prefixes: `PRD X3`, `gap T10`, `ui eng D15`, ...). A new feature starts as a spec item; a
  departure from one is written into that spec first.
- If the slice needs a product decision the spec does not settle, ask the user before coding.

## 2. Code

- One bounded change. Cite the item in code (`# gap T117 S9c`), matching the existing style.
- State the security impact to yourself: what new data is stored, logged or sent, and where.
  Values, filenames, tokens and model inputs are never logged.

## 3. Tests

- A regression test for every behavior change, citing the same item. Integration tests use
  local fakes, never real accounts or documents. Database tests use the disposable containers
  (see `test-containers`) with `PII_TEST_POSTGRES_URL` and friends.
- `tests/unit/test_spec_traceability.py` must pass: every citation resolves, and done gap tasks
  are cited by a test.

## 4. Docs

- `CLAUDE.md`: the module's line in "Current architecture" when what it does changed.
- The spec entry: what was built, how it was tested, what is left ("Not yet: ...").
- The runbook for an operator-visible change (`docs/runbooks/`), with new error codes.
- `docs/pii-detection.md` when detection changed (see `detection-core`).

## 5. Verify

```bash
ruff check .
mypy
pytest -q            # full suite; run it in the background, it takes about 10 minutes
```

Report the real counts. A failure that does not reproduce alone is still reported, with the
reruns you did.

## 6. Commit and push

- Stage by explicit path, never `git add -A` or `.` (a project hook refuses sweeping adds):
  another session may have edits in the same tree.
- Commit message: what changed for the user and why, the decisions it follows, the tests and
  counts, and the spec item in parentheses at the end.
- Push to the open PR's branch. Do not merge.
