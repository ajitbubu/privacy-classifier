# Handover to Claude Code

> **Status (2026-11-21):** this is the original handover of the starter package, kept as
> a record. Most of the section 5 backlog has since been built; what is still missing
> (policy versioning with legal review among it) is under "Production gaps" in CLAUDE.md. For the project as it
> is now, read CLAUDE.md (architecture, commands, rules), README.md (install and run) and
> docs/plans/2026-11-11-requirements-gap-plan.md (what was built, and what is not).

This package is ready for Claude Code to pick up. Follow these steps in order.

## 1. Set up the project

```bash
unzip privacy-classifier.zip
cd privacy-classifier
git init && git add -A && git commit -m "Initial privacy-classifier starter"
```

Why the git commit first: every subsequent Claude change becomes a reviewable
diff, and you can roll back a bad change with one command.

## 2. Open the folder in Claude Code

```bash
claude
```

from inside `privacy-classifier/`. Claude Code reads `CLAUDE.md` automatically —
it contains the architecture map, commands, and the non-negotiable safety rules.

## 3. First prompt (validation, no new features)

Paste this as your first message:

```
Read CLAUDE.md and inspect this repository.

First validate the existing starter without adding features:
1. Install the development dependencies in an isolated environment (Python 3.11-3.12).
2. Run pytest and ruff check .
3. Fix any failures without weakening tests or removing coverage warnings.
4. Generate and commit a reproducible dependency lockfile.
5. List security gaps, distinguishing development limitations from bugs.

Do not access customer files, model caches, secrets, or scan outputs.
Do not add hosted AI APIs.

Report the exact commands run, changed files, actual test results,
and remaining limitations. Propose the next small implementation task.
```

## 4. Enable the model backend

Download the checkpoint (one-time provisioning, separate from scanning):

```bash
python -m pip install -e ".[gliner2]"
huggingface-cli download fastino/gliner2-privacy-filter-PII-multi \
  --local-dir models/gliner2-pii
```

Then run the real-checkpoint integration tests:

```
PII_NER_PROVIDER=gliner2 \
PII_MODEL_PATH=/absolute/path/to/privacy-classifier/models/gliner2-pii \
pytest tests/integration/test_model_integration.py
```

If the adapter's assumptions about the checkpoint's output format do not hold,
the tests will fail loudly. Ask Claude to fix the adapter against the actual
checkpoint — never to guess or reconstruct spans.

## 5. Backlog (give Claude one task at a time)

| Order | Task | Required output |
|---|---|---|
| 1 | Validate starter | install + tests + lint + lockfile pass |
| 2 | Verify the GLiNER2 PII integration | real-checkpoint span contract test, pinned revision recorded |
| 3 | Isolate parsing | separate worker process/container, CPU/memory limits, timeout, no network |
| 4 | Improve extraction | OCR coordinates, embedded-image handling, Docling/PaddleOCR comparison |
| 5 | Add evaluation corpus | gold annotations, entity/format/language metrics, regression gates |
| 6 | Add review storage | PostgreSQL schema, migrations, reviewer decisions, retention/deletion |
| 7 | Add reviewer UI | document locations, filtered findings, accept/reject/correct actions |
| 8 | Expand policy packs | versioned jurisdiction rules with citations and tests |

## 6. Rules for working with Claude

- One bounded task per prompt; require tests to be actually run.
- Keep real documents OUT of this repository (also blocked by .gitignore).
- Review every diff before merging; CLAUDE.md is guidance, not an access
  control — configure filesystem permissions for anything genuinely sensitive.
- Never paste secrets, API keys, or customer data into prompts.

## 7. The model

GLiNER2 PII is the only model (docs/specs/pii-engine-spec.md §1); section 4 sets it up.

