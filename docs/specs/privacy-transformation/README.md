# Data Safeguard — Privacy Transformation SDD
Repository: ajitbubu/privacy-classifier | Status: proposed, 2026-12-09

## Import without changing application behavior
Extract this archive **at the root of your local checkout**, not within docs/specs. It contains only docs/specs/privacy-transformation/. Review existing files first; do not overwrite an existing spec without comparing versions.

```bash
cd /path/to/privacy-classifier
git status --short
unzip -l /path/to/privacy-transformation-sdd.zip
# Extract only after confirming no existing file will be overwritten.
unzip -n /path/to/privacy-transformation-sdd.zip -d .
git status --short
git diff -- docs/specs
```

Review spec.md, then architecture.md, security.md and data-model.md, then api-contract.md, plan.md, tasks.md, test-plan.md and acceptance-criteria.md. Merge the instruction snippets into existing root AGENTS.md and CLAUDE.md manually; do not replace them. Register prefix pt in docs/specs/README.md and extend tests/unit/test_spec_traceability.py before adding citations. Follow existing branch/PR policy; no GitHub action was taken by this package.

Start a coding session: "Read root AGENTS.md, docs/specs/README.md and all documents under docs/specs/privacy-transformation. Execute M0 only. Inspect current source and report baseline, migration heads, auth scope, threat model and decisions. Do not change legacy behavior or enable a release path. Produce evidence for each task."

After M0 approval: "Implement the next unblocked task in tasks.md with pt requirement citations, negative tests and a minimal PR. Run relevant checks; do not mark tasks done without evidence."

Do not automatically implement all phases in one PR. Keep feature disabled until the release checklist is signed. Existing source evidence is from main reviewed 2026-12-09; re-check current checkout. This package is a specification, not implementation or proof of compliance.
