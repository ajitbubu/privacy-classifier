# The release gate (gap T66)

Before a change to detection ships, run the release gate with the model loaded. CI has no
model, so it runs on a machine that has one; what it records is checked everywhere else.

```bash
PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=$PWD/models/gliner2-pii scripts/release-gate
git add data/gold/model/results/release.json   # commit the record with the change
```

It measures the whole pipeline (rules and the model, as a scan runs; the verifier too when
`PII_VERIFIER_PATH` is set) on the model corpus (data/gold/model) and the benign corpus
(data/benign), as `evaluate --provider --gates` does. A run takes a few minutes on a laptop's CPU.

## What fails a release

1. **A regression** against the last recorded release (`data/gold/model/results/release.json`):
   - high-risk recall or precision lower by more than `release_regression_tolerance` (0.01);
   - the benign flag rate or the family F1 gap higher by more than that;
   - any more false positives on the benign corpus (a count: no tolerance).
2. **A fixed limit that has passed before** (config/eval_gates.yaml). Each limit becomes
   blocking once it has passed in a recorded release, and never stops being blocking. Set
   `release_limits_enforced_from: YYYY-MM-DD` to make every limit blocking from that date,
   passed before or not.

A limit that has never passed is printed as `fail, known gap` and does not block.

When the run passes, it writes the record: the model reference, each measure, the limits passed
so far and a fingerprint of what the measures depend on. Commit it with the change.

## The check (no model)

```bash
python -m pii_app.eval.release_gate --check
```

It fails when the detection code (`detectors/`, `resolution/`, `policy/policy.py`, `pipeline.py`,
`audit/normalize.py`), the scoring (`eval/evaluate.py`), `config/eval_gates.yaml` or either
corpus changed since the record. It runs in CI (merge) and at the start of `deploy/smoke.sh`
(image build): a detection change without a gate run does not ship. Extraction is not in the
fingerprint: the corpora are plain text.

## A trade-off you want

Some changes lower one measure on purpose (dropping a noisy label costs a little recall).
Record such a run with the reason:

```bash
scripts/release-gate --accept "why this trade-off is wanted"
```

To compare a candidate (an adapter) without making it the release: `scripts/release-gate --dry-run`.

The record keeps the reason, the regressions and any blocking limit, for review with the change.

## The first release (2026-11-28)

Stock GLiNER2 (`gliner2/2.2.0+labels@870c496fa77a@unpinned`): high-risk recall 0.99 and precision
0.97 pass, so both are blocking from now on. The benign flag rate (1.00: all 30 documents with
no personal data get a finding, 147 false positives) and the family gap (0.11) fail their limits
(0.10, 0.05): known gaps, not blocking, and they may not get worse. A fine-tuned model
(docs/plans: T28, PII_MODEL_ADAPTER_PATH) is the way to bring them under their limits.

## The second release (2026-11-29, gap T67)

The fine-tuned adapter `gliner2-lora-4` (trained on the generator with organisations' addresses,
invoice dates and places as negatives) with the US SSN rule needing a label: recall 1.00,
precision 0.97, benign flag rate 0.13 (4 of 30, 11 false positives: addresses, places and
postcodes), family gap 0.08. No regression against the first release; both benign limits still
fail, now close to them. The app runs it with
`PII_MODEL_ADAPTER_PATH=~/.privacy-scan-local/adapters/gliner2-lora-4`; a deployment needs the
same adapter (its hash is in the record's model reference: `adapter@b6c005647094`).

## The third release (2026-11-29, gap T68): every limit passes

Adapter `gliner2-lora-5` (the generator adds an organisation's premises and trading hours as
negatives), with the adapter `gliner2/2.3.0` dropping a criminal record's leading article: recall
1.00, precision 1.00, benign flag rate 0.00 (no false positive in 30 documents), family gap 0.00.
All four limits have now passed, so all four block from here on: any later release must keep
every one of them. The app runs it with
`PII_MODEL_ADAPTER_PATH=~/.privacy-scan-local/adapters/gliner2-lora-5` (`adapter@69e72b18bc3f`).
These corpora are small and written by the same hand as the training data: passing them is not
evidence of the same on real documents.

## The fourth release (2026-11-30, gap T77)

Adapter `gliner2-lora-6` (identifiers taught by their kind: Indian IDs, an SSN, an EIN or ITIN),
with the adapter `gliner2/2.5.0`: a special category the model reads from a name it is at least
as sure of is dropped (lora-6 also read the surname "Iyer" as an ethnicity, which cost precision
0.994 and a family gap 0.02), and a card's expiry and security code are not also a date and a
secret. Recall 1.00, precision 1.00, benign flag rate 0.00, family gap 0.00: no regression. The
calibration's share of the model's own findings that are right rose from 0.79 to 0.94; the model
alone misses three account numbers in chats that lora-5 found (the rules find them). The app runs
it with `PII_MODEL_ADAPTER_PATH=~/.privacy-scan-local/adapters/gliner2-lora-6`
(`adapter@6ad8aab0ae12`). A retrain without account-shaped references (lora-7) did worse on both
counts and was not adopted.

## The fourth release, re-measured (2026-11-30, gap T81)

The same adapter with `gliner2/2.6.0`: a date or date of birth whose span holds an "@" is
dropped (retrained runs read a whole email address as a date). Unchanged: recall 1.00,
precision 1.00, benign flag rate 0.00, family gap 0.00.

## The fifth release: lora-11 (2026-12-03, gap T109)

Adapter `gliner2-lora-11` (seed 1 of three: identity cards as OCR reads them added to lora-6's
data, with some bank letters, statements and card-and-password documents), `gliner2/2.7.0` (a
middle name repeating a first or last name is dropped), on the model corpus with five licence
documents added (60). Recall 1.00, precision 0.99, benign flag rate 0.00, family gap 0.04
(limit 0.05). The gap rose from 0.00 only with the new documents (lora-6 measures 0.62 on
them); recorded with `--accept`, the user's decision to adopt. Not the full three-seed rule:
seed 2 failed the gap on the licence documents. Load it with
`PII_MODEL_ADAPTER_PATH=~/.privacy-scan-local/adapters/gliner2-lora-11` (lora-6 kept beside it).

## Limits

- The record says which model was measured; `--check` cannot see which model a deployment
  loads. Deploying another model (or adapter, or verifier) needs its own gate run.
- `unpinned`: without `PII_MODEL_MANIFEST` the model's revision is not pinned; pin it
  (`privacy-scan model manifest --revision R`) so the record names exactly what was measured.
- The corpora are small (60 and 30 documents): one document moves a rate by 0.02 to 0.03.
