# Checks and the release gate

Without the model (always):

```bash
pytest tests/unit -q
python -m pii_app.eval.evaluate --gates          # rules gates (config/eval_gates.yaml)
python -m pii_app.eval.release_gate --check      # fails when detection, scoring, gates or corpora changed since release.json
python -m pii_app.eval.regulatory                # coverage stays clean
ruff check . && mypy
```

With the model (same env as scanning: `PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=...`, plus the
released `PII_MODEL_ADAPTER_PATH`):

```bash
python -m pii_app.eval.evaluate --provider --gates     # rules + model gates
python -m pii_app.eval.errors [--model-only]           # every false positive and miss
scripts/release-gate                                   # records data/gold/model/results/release.json
```

- A detection change is not done until `scripts/release-gate` passes and `release.json` is
  committed; it fails on a regression or on a limit passed before.
- CI has no model: say in the report which gates ran with the model and which did not.
- Never claim a gate passed unless it ran. Record measured numbers, not expectations.
- Corpora: `data/gold/` (gold), `data/benign/` (no personal data). Training data
  (`privacy-scan datagen`) never writes there and shares nothing with them.
