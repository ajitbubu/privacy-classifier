# The model (GLiNER2)

- One model: GLiNER2 PII, `fastino/gliner2-privacy-filter-PII-multi`, self-hosted. No other
  model (openai/privacy-filter was removed, gap T29) without a spec change.
- Selection only in `providers.py` / `settings.py` from env: `PII_NER_PROVIDER` (`gliner2` or
  `none`), `PII_MODEL_PATH`, `PII_DEVICE`. Nowhere else.
- Loading: `local_files_only=True`; scanning never downloads. Provisioning is a separate step.
  With `PII_MODEL_MANIFEST` set, a directory that differs from its SHA-256 manifest is refused
  (`privacy-scan model manifest|verify`); an adapter or verifier then needs its own manifest.
- The fine-tuned adapter: `PII_MODEL_ADAPTER_PATH` (LoRA, `privacy-scan train --config`); the
  detector's name carries the adapter's hash. The released adapter is recorded in
  `data/gold/model/results/release.json`.
- Adapter behavior (`detectors/detect.py`): a street joined with the city/region/postcode after
  it into one ADDRESS; a plain `date` label; one finding per span and entity.
- Labels and cut-offs per label: `detectors/model_labels.py` (`PII_GLINER2_LABELS_PATH`). A score
  in the review band is reported for review (resolution settles it), never dropped.
- Scores are uncalibrated unless measured (`python -m pii_app.eval.calibrate`,
  `docs/eval/calibration.json`); never present one as a probability.
- Never log model inputs. Tests without a model use `PII_NER_PROVIDER=none`; model tests are in
  `tests/integration/test_model_integration.py`.

Any change here needs the model gates and the release gate: [evaluation.md](evaluation.md).
