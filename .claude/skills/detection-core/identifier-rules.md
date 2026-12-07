# Identifier rules and country packs

- Rules are YAML packs in `src/pii_app/detectors/packs/`, one per country (gap T85): the
  format, the nearby label in English and the local language, and the check name. Labels also in
  Hindi (India), French (Canada), Malay and Thai.
- Checks (checksums, Luhn, mod-97, ...) live in `detectors/identifiers.py` `CHECKS`; a pack names
  one. The loader runs at import: a broken pack fails loudly, never skips.
- A match with a passing check counts as evidence (format_valid); a nearby label adds context.
  Without either, keep the tier the policy gives a bare pattern.
- Each identifier rule needs 20+ gold examples in `data/gold/rules/` and benign near-misses
  (gap T86); `data/benign/` measures false positives.
- Regulatory coverage: `data/regulatory/coverage.yaml` maps each regulation's categories to data
  types; `python -m pii_app.eval.regulatory` and `tests/unit/test_regulatory_coverage.py` must
  stay clean.
- Do not map an identifier to a finer subtype without evidence, and never label a generic
  identifier GDPR Article 9.

Then run the rules gates: [evaluation.md](evaluation.md).
