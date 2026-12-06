# Evaluation results

Not in the store: recorded files in the repo.

| File | What |
|---|---|
| `data/gold/model/results/<provider>.json` | a model run (`python -m pii_app.eval.evaluate --provider --write`) |
| `data/gold/model/results/release.json` | the release gate's record (`scripts/release-gate`) |
| `config/eval_gates.yaml` | the gates and their limits |
| `docs/eval/calibration.json` | measured score calibration per data type (never applied) |
| `docs/eval/` | other recorded measurements |

- Compare by gate and by data type; say which corpus (gold, benign) and which adapter.
- Recorded numbers only. To measure again you need the model locally; say so instead of guessing.
- Per-document errors: `python -m pii_app.eval.errors [--model-only]`.
