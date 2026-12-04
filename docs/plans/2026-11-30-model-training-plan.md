# Why retrained adapters come out worse, and the plan to stop it (2026-11-30)

Asked 2026-11-30: "check why this model performance is decreasing after trained, can you plan it
properly" (lora-8: model alone 325/14/5, calibration 0.90, the family-gap gate failed at 0.07).
Spec items: gap T77 (lora-6, adopted), T78 (scan_labels, not adopted); this plan proposes T80-T84.

## Short answer

Retraining does not make the model worse on average; it makes it **different every time**, and
our process cannot tell a real gain from noise or stop a bad run from being picked:

1. **One run, no held-out check.** Each adapter is one training run with a fixed step count, no
   evaluation during training and no best-checkpoint pick (`eval_strategy: "no"`). The same
   recipe with three seeds gave 327/0/3, 329/1/1 and 329/12/1 on the model alone; one seed in
   three fails the release gate.
2. **Gaps in the training data the model fills by guessing.** No training document names a bank
   or other institution beside an account, contrasts an email holding digits with a date, or
   puts a password beside a card's security code. Each run guesses differently at these.
3. **A templated yardstick.** The 10 letter documents of the gold corpus all name the same bank,
   so one confusion ("Northwind Savings" read as a bank account) is 10 false positives and fails
   the family-gap gate on its own.
4. **lora-8's own change hurt.** Training every scan-time label on its siblings' values (T78)
   taught `secret`, `access_token` and `recovery_code` from passwords and API keys; the model
   then read every card security code as a secret (5 misses, 5 false positives).

## Evidence

Reproduced by `scripts/compare-adapters` (T80c). Same scoring for all (model alone on the 55-document model corpus; calibration on span gold +
benign; the whole pipeline's gates; adapter gliner2/2.5.0):

| Adapter | Model alone tp/fp/fn | Calibration right | Gates |
|---|---|---|---|
| lora-5 (previous release) | 330 / 0 / 0 | 435/552 (0.79) | pass, perfect |
| lora-6 seed 1 (released) | 327 / 0 / 3 | 511/543 (0.94) | pass, perfect |
| lora-6 seed 2 | 329 / 1 / 1 | 503/550 (0.91) | pass, perfect |
| lora-6 seed 3 | 329 / 12 / 1 | 514/565 (0.91) | fail: family gap 0.077; regressed: precision 1.00 -> 0.965 |
| lora-7 (T77 data fix) | 326 / 0 / 4 | 501/553 (0.91) | pass |
| lora-8 (T78 scan_labels) | 325 / 14 / 5 | 500/553 (0.90) | fail: family gap 0.07; regressed: precision 1.00 -> 0.974 |

What the failing runs got wrong (per document, synthetic corpus):

| Error | lora-6 seed 3 | lora-8 | Cause |
|---|---|---|---|
| "Northwind Savings" as BANK_ACCOUNT (review: no digits) | 10 letters, score 1.0 | 7 letters, 0.56-0.97 | no bank or institution names in training (cause 2), one template (cause 3) |
| an email with digits as PRIVATE_DATE (review band) | 2 intake forms | 2 letters | no email/date contrast (cause 2) |
| card security code as SECRET, the code missed | 1 missed | 5 of 5, score 1.0 | sibling copying (cause 4) |
| chat account numbers missed | (seed 1: 3) | | label-set sensitivity (T78 finding) |

## Plan

Ordered so each step is measurable before the next costs training time. Effort is this
machine's (one training run is about 13 minutes, a full comparison about 5 minutes per adapter).

### Phase 1: measure properly (no training)

- **T80a. An error report tool.** `python -m pii_app.eval.errors [--provider] [--pipeline]`:
  per document, each false positive and miss with its entity, score and validation, values as
  shapes (audit/shape.py); the scratchpad diagnosis scripts made permanent. Verify: unit tests
  on a fake detector; the report for lora-6 seed 3 lists the 10 letters.
- **T80b. A held-out dev set from the generator.** `privacy-scan datagen --dev` writes documents
  from value pools the training split never uses (other names, banks, streets), never under
  data/gold or data/benign. Verify: a test that no dev value occurs in train data or gold.
- **T80c. Three seeds per recipe.** `scripts/compare-adapters` trains nothing; it scores a list of
  adapters the same way (model alone, calibration, gates) and prints min/median per recipe.
  Adoption rule (below) uses it. Verify: rerun on lora-6 seeds 1-3 reproduces the table above.

### Phase 2: cheap fixes outside the model

- **T81. A date is never an email.** In the GLiNER2 adapter, a date finding whose span holds an
  "@" or equals an email the rules found is dropped (the email stays). Bump the adapter version;
  release gate re-run. Verify: shaping tests; the 2+2 date false positives above go away on
  seed 3 and lora-8 without touching lora-6 seed 1's results.
  (Not proposed: dropping "no digits" bank-account findings. web W35 keeps them for review on
  purpose; the data fix below removes the cause.)

### Phase 3: fix the training data

- **T82a. Institutions are not accounts.** A generator family of bank letters and statements
  naming a bank or building society (names from a new pool, none from the gold corpus) beside
  a labelled account number and a labelled person; plus hard negatives naming only the bank.
- **T82b. Emails are not dates.** Emails with digits (`name.surname42@…`) placed beside labelled
  dates in intake forms and letters.
- **T82c. A security code is not a secret.** Documents holding both a password and a card's
  security code, with the code's other names (CVV, CVC, CSC, security code).
- **T82d. Family weights.** `datagen --weights` (or the config) gives each family an explicit
  share instead of a uniform pick, so a new family adds examples without displacing the old
  ones; the manifest records label counts per file. Verify: tests on shares and counts.
- **T82e. T78 variant B, as one arm only.** Train with the scan's label list and order, the
  labels the data never uses present as negatives (empty), never copied from siblings. Kept
  only if it beats the arm without it under the adoption rule.

### Phase 4: train with a check

- **T83a. Evaluation during training.** finetune.py passes the dev set (T80b) to the trainer
  with `eval_strategy: steps`, `save_best: true` on `eval_loss`, early stopping; the artifact
  records the chosen step. Gold and benign data stay refused. Verify: tests with the fake
  trainer; a real run writes the best checkpoint.
- **T83b. A small sweep.** Learning rate {5e-4, 2e-4} x steps {1,500, 3,000} on the T82 data,
  3 seeds each (12 runs, about 3 hours unattended); pick the recipe by dev-set score, then
  confirm on gold under the adoption rule. Gold is never used to choose between runs.

### Phase 5: a fairer yardstick (needs your decision)

- **T84. Vary the gold corpus.** Add documents to the templated families (different banks,
  layouts and phrasing), written apart from the generator, so one confusion cannot fail a
  family by itself. This changes what the release gate measures: release.json is recorded
  again against lora-6 on the new corpus before any candidate is compared.

## Adoption rule (from now on)

A candidate recipe replaces the release only if:
1. all three seeds pass every gate limit, and
2. its median seed shows no regression against the release on the gates, and is at least as
   good on the model alone (tp - fp - fn) and on calibration, and
3. the seed adopted is the median one, not the best (the best of three is partly luck).

## Order and effort

| Step | Needs training | Effort |
|---|---|---|
| T80a-c measure | no | half a day |
| T81 date/email rule | no | 1 hour, plus a release gate run |
| T82a-e data | no (generation only) | half a day |
| T83a training with a dev check | 1 short run to verify | half a day |
| T83b sweep | 12 runs | about 3 hours unattended, plus comparison |
| T84 corpus | no | needs your go-ahead first |

## Decisions (the user, 2026-11-30)

1. The three-seed adoption rule above is adopted: every training change runs three seeds.
2. Phase 5 (vary the gold corpus) comes later, after Phases 2-4, so the yardstick stays fixed
   while the known errors are fixed.
3. Option A: the model's tax ID on an SSN counts as right (in the US an SSN is also the
   taxpayer's number). One way only, in calibration (eval/calibrate.py ALSO_RIGHT): a tax ID on
   another national ID, or a national ID on a tax ID, stays wrong. Nothing is retrained for it.

## First result: lora-9 (2026-11-30)

lora-6's recipe (3,000 documents, 30% without personal data, one epoch, learning rate 5e-4) on the
T82 data, three seeds, the dev split checked every 250 steps (T83a; best step 1500, 1250, 1500).
Scored by `scripts/compare-adapters` against lora-6 (adapter 2.6.0; calibration with decision 3):

| Adapter | Model alone tp/fp/fn | Calibration right | Gates |
|---|---|---|---|
| lora-6 seed 1 (released) | 327 / 0 / 3 | 531/543 (0.98) | pass |
| lora-9 seed 1 | 330 / 0 / 0 | 526/563 (0.93) | pass, no regression |
| lora-9 seed 2 | 330 / 0 / 0 | 528/556 (0.95) | pass, no regression |
| lora-9 seed 3 | 330 / 0 / 0 | 535/577 (0.93) | pass, no regression |

Every seed finds everything on the model corpus with no false positive (the bank name, the
email read as a date and the chat accounts are all gone) and passes every gate. It does not meet
the adoption rule on one count: the median seed's calibration (0.93) is below lora-6's (0.98).
What is wrong (seed 1, span gold): 17 invoice numbers grouped in fours and 10 fourteen-digit
references read as accounts at score 1.0 (lora-6: 8), and 10 GSTINs read as national IDs. The
new bank letters and statements taught many more labelled accounts; nothing in the data shows a
number of the same shape labelled as an invoice or a reference. Not adopted.


## Identity cards: lora-10 and lora-11 (2026-12-03, gap T109)

lora-6's recipe with identity cards as OCR reads them (requirements-gap plan T109). Scored by
`scripts/compare-adapters` against lora-6 on the model corpus with five licence documents added
(60), calibration with the broad national ID counted right on country national IDs (the user):

| Adapter | Model alone tp/fp/fn | Calibration | Gates | Specimens |
|---|---|---|---|---|
| lora-6 (released before) | 340 / 16 / 30 | 719/743 (0.97) | fail (licence documents) | 10 / 18 |
| lora-10 seeds 1-3 | 362-364 / 7-17 / 6-8 | 0.88-0.94 | seed 2 passes | 16 / 18 |
| lora-11 seed 1 | 366 / 3 / 4 | 697/702 (0.99) | pass | 16 / 18 |
| lora-11 seed 2 | 363 / 9 / 7 | 741/776 (0.95) | fail: family gap 0.16 | 15 / 18 |
| lora-11 seed 3 | 369 / 2 / 1 | 641/681 (0.94) | pass | 15 / 18 |

lora-11 seed 1 adopted by the user's decision although seed 2 fails a gate: the seeds still
vary on licence numbers (seed 2 reads them as national IDs).
