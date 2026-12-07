# Policy and legal mapping

Detection, legal mapping and internal classification stay separate.

- `policy/policy.py`: entity -> traits -> candidate regulatory mappings and internal labels.
  Every mapping is a candidate: no legal sign-off exists yet (`policy/reviews.py`, gap T70;
  `privacy-scan policy status`). Never present one as a compliance finding.
- A policy content change changes its version (locked to the content's SHA-256); sign-offs are
  per version and framework.
- `policy/catalog.py` derives the UI's data-type catalog and regulation packs from policy.
- `policy/engine.py` is the action policy file (first-match rules -> action) for SQL copies and
  folder redaction; `privacy-scan policy check`.
- Do not label generic identifiers as GDPR Article 9 data; do not claim HIPAA from health words
  alone; a sensitive-category keyword hit (`detectors/sensitive.py`) is review-only.
- Coverage per regulation: `data/regulatory/coverage.yaml`, `python -m pii_app.eval.regulatory`.
