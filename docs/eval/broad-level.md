# The "Broad" confidence level: definition and measurement

Measured 2026-11-15 with `tests/eval/broad.py` (now `pii_app.eval.broad`), rules only (no model). Reproduce with
`.venv/bin/python -m pii_app.eval.broad`; the random sample is seeded.

## Result

Broad is defined and measured. Until 2026-11-29 it was **not offered**; since then (gap T73,
the user's choice in the Original Design handoff) Configure Detection offers it and the API
accepts it. The evidence below still stands: it adds review work and has no measured benefit,
and Configure says so ("More to review").

## What the levels do

| Level | A number that passes an identifier's checksum, with no label next to it |
|---|---|
| Strict | Not reported |
| Balanced (default) | Not reported |
| Broad | Reported for review, as `broad_unlabelled_number_review` |

Everything else is the same at Balanced and Broad. The identifiers concerned are the ones
with a checksum that are not distinctive on their own: Aadhaar, UK NHS number, German tax
ID, Canadian SIN, Australian Medicare number and TFN, Brazilian CPF (unpunctuated), IMEI and
Japanese My Number. Identifiers that already stand alone (IBAN, GSTIN, NRIC, punctuated CPF)
are reported at every level.

## 1. What an unlabelled number costs

20,000 random numbers of each length, each after a word that is not a label ("ref 123...").
The share Broad reports is a property of the checksums, not of any corpus.

| Digits | Reported by Broad | As |
|---|---|---|
| 8 | 9.4% | Tax ID |
| 9 | 18.1% | Canadian SIN, tax ID |
| 10 | 14.0% | UK NHS number, Australian Medicare number |
| 11 | 7.0% | Australian Medicare number, CPF, tax ID |
| 12 | 18.6% | Aadhaar, Japanese My Number |
| 13, 14, 16 | 0% | (no rule of that length) |
| 15 | 9.8% | IMEI |

So in a file of order numbers, row ids or phone numbers of 8 to 12 digits, Broad reports
roughly one in five to one in fourteen of them as an identifier candidate. Balanced reports
none.

## 2. The synthetic corpus

| | True positives | False positives | Missed |
|---|---|---|---|
| Balanced | 710 | 0 | 0 |
| Broad | 710 | 36 | 0 |

Broad found nothing that Balanced missed, and added 36 false positives: 11 as Japanese My
Number, 7 as Aadhaar, 7 as tax IDs, 5 as Canadian SIN, 5 as UK NHS number and 1 as Brazilian
CPF. (Re-measured 2026-11-30 after gaps T86, T87 and T89 added 340 identifier gold values to the
corpus; the first measurement, on 330 values, was 17: 3 Aadhaar, 9 My Number, 5 NHS. Re-measured
2026-12-17 after gap T148 added 20 UPI IDs and 20 MMIDs: the 36 are unchanged.)

This shows the cost only. The corpus was written for the rules, so every true identifier in
it has its label (or, gap T148, a known UPI handle) and Balanced already finds all of them. It
contains no true identifier that Balanced leaves out, which is the only thing Broad could find. The benefit of Broad is therefore
**not measured**: it depends on how often real documents carry identifiers with no label
near them, and synthetic data cannot say.

## What would change the answer

- A labelled sample of real-shaped documents in which identifiers appear without labels
  (for example a spreadsheet column headed "ID"), to measure what Broad finds.
- A model-backed measurement. With a model, "broader" could also mean a lower score
  threshold; model scores are uncalibrated, and no checkpoint was available for this run.

## Where it lives

- `RuleDetector(broad=True)` in `src/pii_app/detect.py`, and
  `Pipeline.with_broad_rules()`. Nothing else constructs them: the scan configuration's
  `mode` accepts only `strict` and `balanced`.
- `tests/unit/test_broad_level.py` pins the definition and that the API refuses `broad`.
