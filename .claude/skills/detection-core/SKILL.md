---
name: detection-core
description: Reference for changing the detection core of privacy-classifier (extract/, detectors/, resolution/, audit/normalize.py, pipeline.py, transform writers). Use before editing detectors, labels, merge, resolution, normalization or a redaction writer, or when a span, offset or score looks wrong.
---

# Detection core: rules and gotchas

Category: Library & API Reference. Read `docs/pii-detection.md` first: it is the end-to-end
description and must stay current when detectors, labels, merge, resolution or writers change.

## Contracts that must hold

- Offsets are exact Python character offsets relative to the segment. Never rebuild a model
  entity's location with `text.find()`; take the offsets the model returns.
- One detection loop: `Pipeline.scan_document()` serves uploads and scheduled runs alike. Do not
  add a second path.
- A detector or model failure raises; it never becomes zero findings. A configured model never
  falls back silently to rules only.
- Nothing is truncated silently: files, extracted text and model inputs are split or refused
  with a code (`file_size_limit`, ...).
- Zero findings never means PUBLIC, compliant, anonymous or safe to share.
- Detection, legal mapping (policy/policy.py) and internal classification stay separate. Never
  map a broad model label to a finer subtype without added evidence (a sensitive_date is not a
  date of birth; an account_number is not an SSN).

## Version bumps (each has a test that notices)

| You changed | Bump |
|---|---|
| detectors/merge.py rules | `MERGE_VERSION` |
| resolution/resolve.py rules | `RESOLUTION_VERSION` |
| audit/normalize.py rules | `NORMALIZATION_VERSION` |
| detection, scoring, gates or corpora | rerun `scripts/release-gate` (needs the model) and commit `data/gold/model/results/release.json`; `python -m pii_app.eval.release_gate --check` fails until you do |

## The model

- One model: GLiNER2 PII (`PII_NER_PROVIDER=gliner2` or `none`), selected only in
  `providers.py` / `settings.py`. No other model without a spec change.
- Assets load with `local_files_only=True`; scanning never downloads. Provisioning is separate.
- Scores are uncalibrated unless `docs/eval/calibration.json` measures them.
- Labels and per-label cut-offs: `detectors/model_labels.py` (PII_GLINER2_LABELS_PATH). A score
  in the review band is reported for review, not dropped.

## Identifier rules

Country IDs are YAML packs in `detectors/packs/` (format, nearby label in English and the local
language, check name from `detectors/identifiers.py` CHECKS). A broken pack fails at import.
Each identifier rule needs 20+ gold examples in `data/gold/rules/` (gap T86).

## Checks before you finish

```bash
pytest tests/unit -q
python -m pii_app.eval.evaluate --gates          # rules gates, no model
python -m pii_app.eval.release_gate --check      # fails if detection changed since release.json
ruff check . && mypy
```

With the model: `PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... python -m pii_app.eval.evaluate --provider --gates`.
