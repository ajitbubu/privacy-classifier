# Detection integrity

- [ ] Offsets are segment-relative Python character offsets; no `text.find()` to place a model
      entity.
- [ ] `MERGE_VERSION`, `RESOLUTION_VERSION` or `NORMALIZATION_VERSION` bumped with a rule change
      in that module.
- [ ] Release gate rerun and `data/gold/model/results/release.json` committed when detection,
      scoring, gates or corpora changed (`python -m pii_app.eval.release_gate --check`).
- [ ] No broad model label mapped to a finer subtype without added evidence.
- [ ] No generic identifier labelled GDPR Article 9; no HIPAA claim from health words alone.
- [ ] Detection, legal mapping and internal classification stay in their own modules.
- [ ] Model scores not presented as calibrated unless `docs/eval/calibration.json` measures them.
- [ ] `docs/pii-detection.md` updated when detectors, labels, merge, resolution or writers
      changed.

For background on each rule, see the `detection-core` skill.
