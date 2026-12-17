# How PII detection and redaction work

This page explains how the scanner finds personal data and how it classifies and redacts it:
- what the rules find and what the model finds;
- which model does which job;
- how their findings are combined;
- what decides the redaction.

It describes the code on `main` as of 2026-12-01. Each section names the module to read for the
exact behaviour. Specs: [docs/specs/pii-engine-spec.md](specs/pii-engine-spec.md) (the engine)
and [docs/specs/README.md](specs/README.md) (the PRD and citation rules).

## The short answer

| Job | What does it | Where |
|---|---|---|
| Structured identifiers: email, phone, cards, SSN, IBAN, national IDs, IPs, MACs, dates of birth, labelled account numbers | **Rules**: regex patterns plus checksums or a nearby label | `detectors/detect.py` (`RuleDetector`), `detectors/identifiers.py` and `detectors/packs/*.yaml` |
| Mentions of sensitive topics (health, religion, politics, sexuality, biometrics...) | **Keyword rules**, always review-only | `detectors/sensitive.py` |
| Your own data types (employee codes, customer numbers...) | **User dictionary** and the custom types added in the UI | `detectors/dictionary.py` |
| Names, addresses, places and free-text identifiers; special categories in context | **The model**: GLiNER2 PII with the released LoRA adapter (lora-11) | `detectors/detect.py` (`GLiNER2Detector`), `detectors/model_labels.py` |
| Borderline model findings | Context words, repetition, column prior, then the **verifier model** if configured, then the policy | `resolution/resolve.py`, `resolution/verifier.py` |
| Text in images and scanned PDFs | **OCR**: Tesseract by default, PaddleOCR optional | `extract/ocr.py` |
| Which regulation a finding may fall under | **Policy table**: entity, then traits, then candidate framework categories. No model is involved. | `policy/policy.py` |
| Redaction | **Writers per file type** and a chosen style, then re-scanned and verified. No model is involved, except the re-scan. | `transform/redact*.py`, `transform/redaction_service.py` |

Two things never happen:
- **Nothing leaves the machine.** No hosted model or external call is made. Models load from
  local files only (`local_files_only=True`), and scanning never downloads.
- **Nothing falls back silently.** A detector or model that fails stops the scan with an error.
  It never turns into "zero findings", and a configured model is never quietly dropped for
  rules only.

## The pipeline

Every upload and every scheduled source goes through the same loop,
`Pipeline.scan_document` (`pipeline.py`):

```
 file / table / message
        |
        v
 extract (extract/core.py, structured.py, ocr.py)
   -> segments of text with exact character offsets
      (PDF pages, DOCX paragraphs, "Header: value" rows, JSON paths, OCR text)
        |
        v
 detectors, in this order, over every segment
   1. RuleDetector           (rules/0.5.0)        always on
   2. SensitiveTermDetector                       always on, review-only
   3. dictionary detector    (PII_DICTIONARY_PATH, custom types)   when configured
   4. GLiNER2Detector        (gliner2/2.8.0+labels@...+adapter@...) when PII_NER_PROVIDER=gliner2
        |
        v
 merge (detectors/merge.py)        one finding where a model and a rule finding overlap
        |
        v
 resolve (resolution/resolve.py)   settle model findings in the review band
        |
        v
 classify (policy/policy.py)       entity -> RESTRICTED / CONFIDENTIAL + candidate frameworks
        |
        v
 fingerprint (audit/normalize.py + keyed HMAC)   the raw value is dropped here
        |
        v
 findings: entity, location, offsets, score, validation code, tier, mappings, fingerprint
```

Every span is checked to lie inside its segment, or the scan fails with
`invalid_detector_span`. A span inside a column header is reported once, from the header row,
not again on every data row.

A scheduled source's file past one read's 10 MiB, of a type read in pieces (TXT, MD, LOG, JSONL,
CSV, XLSX, PDF, a ZIP's members; up to 2 GiB), is extracted in documents of at most 300,000
characters and detected and committed about a million characters at a time; a remote file is
first spooled to disk sealed under a key held only in memory (gap T116). Detection on each
document is unchanged; other types past 10 MiB still fail with `file_size_limit`.

For database tables, `scan_document_split` adds a column step (gap T46). All rows are detected
first. Each column is then labelled from what was settled, and the review band is resolved with
that label as a prior (`resolution/columns.py`).

## The models, and what each one is for

| Model | Used for | Status | Loaded from |
|---|---|---|---|
| **GLiNER2 PII**: `fastino/gliner2-privacy-filter-PII-multi` (Apache 2.0) | Named-entity spans: names, addresses, places, identifiers without a fixed format, and special categories (zero-shot) | The only detection model (engine spec §1) | `PII_MODEL_PATH`, a local directory; optional SHA-256 manifest `PII_MODEL_MANIFEST` |
| **LoRA adapter lora-11**, fine-tuned here with `privacy-scan train` | Improves GLiNER2 on our data types: identifiers by kind, tax IDs, licences, identity cards as OCR reads them (gaps T67, T68, T77, T109) | Released; the Docker app loads `gliner2-lora-11` | `PII_MODEL_ADAPTER_PATH`; its weights' hash is part of the detector name |
| **Verifier**: `microsoft/deberta-v3-small`, fine-tuned with `privacy-scan train-verifier` | A second opinion on model findings in the review band only. It scores 0 to 1: 0.70 or more accepts, 0.30 or less drops. | Optional and **not configured** in the app now | `PII_VERIFIER_PATH` |
| **Tesseract** (default) or **PaddleOCR** (`PII_OCR_ENGINE=paddle`, local models) | Reading text from images and scanned pages; Tesseract also gives the word boxes that image redaction covers. An image under 1000 pixels on its longer side (an ID card) is read gray and twice as large, for the text and the boxes alike (gap T107) | Tesseract on | system binary / `PII_OCR_*` |
| External adjudicator | A slot after the verifier (gap T49) | **Off, none ships** | `PII_EXTERNAL_ADJUDICATOR` |

Only `providers.py` and `settings.py` choose models, both from environment variables.
`PII_NER_PROVIDER` is `gliner2` (the default) or `none`, which means rules only, on purpose.
Changing the model, the label file, the adapter or the device changes the detector's name.
That makes affected assets rescan, and each result records which checkpoint produced it.

How the model is called (`GLiNER2Detector.detect`):
- **Windows.** Text is read in windows of 280 words that start every 240 words, so a long
  document is never cut short.
- **One request per window.** The model is asked for every label at once, down to the lowest
  review cut-off. Each label's own cut-offs are applied afterwards.
- **Corrections after the model** (each listed with its gap number in the code):
  - an address's street, city, region and postcode are joined into one ADDRESS;
  - a criminal record's leading article and a tax ID's label are trimmed off;
  - a span typed as a number but holding no digit goes to review;
  - a name is never read as a special category;
  - a span holding "@" is never a date;
  - a middle name on exactly a first or last name's span is dropped (the same name twice);
  - on a licence (a licence number and a date of birth found), the capitals on the line above a
    given name, or in field 1 before field 2, are a last name for review (`LICENCE_LAYOUT`).

## What the rules find

The rules give **exact, explainable** findings. Each finding carries a validation code that
names its evidence: `luhn_pass_not_issuance_verified`, `label_and_token_only`,
`checksum_pass_...`, `format_candidate` and so on. A finding counts as having evidence when its
code shows a checksum, a nearby label or a column header (`merge.has_evidence`). A format-only
match has no evidence.

**RuleDetector** (`detect.py`, `rules/0.5.0`):

| Data | Entities | Evidence |
|---|---|---|
| Contact | EMAIL, PHONE | Format; phone numbers in North American, international and Indian forms, stronger with a label |
| Payment | PAYMENT_CARD, CARD_EXPIRY, CARD_SECURITY_CODE | Luhn (a failed Luhn is review, "possible OCR"); a Luhn pass that begins as no card network's numbers do, with no card word before it (an ID's document number), waits for a reviewer (gap T108); expiry and CVV need their label |
| US SSN | US_SSN | Structure plus label (`ssn`, `social security...`) |
| Network | IP_ADDRESS, SUBNET_MASK, ONLINE_IDENTIFIER (MAC addresses) | Format; netmask needs a label; some MAC forms need a "MAC" label |
| Location | PRECISE_GEOLOCATION, ADDRESS (US military address form) | Coordinates with four or more decimals plus a label |
| Dates and ages | DATE_OF_BIRTH, AGE, CHILD_AGE (under 18), DATE_OF_ADMISSION, DATE_OF_DISCHARGE | A label or column header (`DOB`, `DOA`, `DOD`); CHILD_AGE from a birth date or a stated age |
| Labelled identifiers with no fixed format | PASSPORT, DRIVERS_LICENSE (US state and Canadian province formats), TAX_ID, BANK_ACCOUNT, ACCOUNT_IDENTIFIER, MEDICAL_RECORD_NUMBER, INSURANCE_ID, EMPLOYEE_ID, PATIENT_ACCOUNT_NUMBER, BIRTH_CERTIFICATE_NUMBER, WORK_PERMIT_NUMBER, VEHICLE_ID, GOVERNMENT_ID, USERNAME, POSTAL_CODE | Only with the label in front of them (English, plus French, Malay, Thai and Hindi labels for some); "account" becomes BANK_ACCOUNT next to bank, IFSC, routing, sort code or SWIFT |
| Names in form fields | FIRST_NAME, MIDDLE_NAME, LAST_NAME, ALIAS | `First name: X`, `aka X`; the value must start with a capital |
| Other | MARITAL_STATUS, SECRET (credentials, answers to security questions), COMMUNICATION_CONTENT | Label and value list; credential context |

**Country ID rules** (`identifiers.py` and the YAML packs in `detectors/packs/`, 35 rules). Each
needs its label nearby, unless marked *standalone* because the format and checksum are
distinctive enough alone (or, gap T148, a UPI ID's handle is a known UPI app or bank handle: no
checksum, so reported as `standalone_structure_only`, which is not evidence at Strict):

| Pack | Entities (checksum) |
|---|---|
| us | ROUTING_NUMBER (ABA) |
| in | IN_AADHAAR (Verhoeff), IN_PAN, IN_VOTER_ID, DRIVERS_LICENSE, IN_GSTIN (checksum, standalone), ROUTING_NUMBER (IFSC), plus IN_ABHA, IN_CKYC, IN_UAN, IN_RATION_CARD, IN_UPI_ID (standalone with a known handle, gap T148), IN_MMID (7 digits, label required, gap T148) in `identifiers.py` |
| uk | UK_NHS_NUMBER (mod 11), UK_NATIONAL_INSURANCE_NUMBER |
| ca | CA_SIN (Luhn), CA_HEALTH_CARD (Ontario OHIP, Quebec RAMQ, BC PHN, Alberta) |
| au | AU_MEDICARE_NUMBER, TAX_ID (TFN) |
| br | BR_CPF (checksum; standalone in its dotted form) |
| de | TAX_ID (Steuer-IdNr) |
| jp | JP_MY_NUMBER |
| sg | SG_NRIC (checksum, standalone) |
| my | MY_NRIC (MyKad) |
| th | TH_NATIONAL_ID (mod 11; standalone in its dashed form) |
| intl | BANK_ACCOUNT (IBAN mod 97, standalone), DEVICE_IMEI (Luhn) |

A checksum pass means the value is well-formed, not that it was ever issued; the validation
code says so.

**Broad level** (off by default). A number that passes an ID's checksum with no label nearby is
reported for review. It is off because such numbers pass by chance often
(`docs/eval/broad-level.md`).

**SensitiveTermDetector** (`sensitive.py`) matches conservative keyword lists for HEALTH_DATA,
MEDICAL_CONDITION, MEDICATION, RACIAL_ETHNIC_ORIGIN, RELIGIOUS_BELIEF, POLITICAL_OPINION,
TRADE_UNION_MEMBERSHIP, SEX_LIFE_OR_ORIENTATION, BIOMETRIC_DATA, GENETIC_DATA, NEURAL_DATA,
CRIMINAL_RECORD, CITIZENSHIP_IMMIGRATION_STATUS, NATIONAL_ORIGIN, GENDER, GENDER_IDENTITY,
VETERAN_STATUS and FINANCIAL_DETAILS.
- **Always a review candidate** (`keyword_only_requires_linkage_review`): a word shows the
  topic is mentioned, not that a person's data is revealed.
- Words that are also common names or ordinary vocabulary ("Christian", "race", "aids") are
  left out or need a field label.

**Dictionary and custom types** (`dictionary.py`): your patterns, with an optional required
label and validator (Luhn, Verhoeff, mod 36). Each regex runs under a timeout. An entity named
`CUSTOM_*` is treated as personal data.

## What the model finds

The label set is configuration (`model_labels.py`; override it with `PII_GLINER2_LABELS_PATH`).
Each label maps to an entity and has two cut-offs:
- **at or above `threshold`**: reported;
- **from `review_threshold` up to `threshold`**: reported for review;
- **below**: dropped.

**Trained labels** (inside the model's training set):

| Model label(s) | Entity |
|---|---|
| person, full_name / first_name / middle_name / last_name | PERSON / FIRST_NAME / MIDDLE_NAME / LAST_NAME |
| date_of_birth | DATE_OF_BIRTH |
| email, phone_number | EMAIL, PHONE |
| address, street_address / city, state_or_region, country / postal_code | ADDRESS / LOCATION / POSTAL_CODE |
| government_id, national_id_number / passport_number / drivers_license_number / license_number / tax_id, tax_number | GOVERNMENT_ID / PASSPORT / DRIVERS_LICENSE / LICENSE_NUMBER / TAX_ID |
| bank_account, iban / account_number, account_id, sensitive_account_id / routing_number | BANK_ACCOUNT / ACCOUNT_IDENTIFIER / ROUTING_NUMBER |
| payment_card, card_number / card_expiry / card_cvv | PAYMENT_CARD / CARD_EXPIRY / CARD_SECURITY_CODE |
| username, ip_address | USERNAME, IP_ADDRESS |
| password, secret, api_key, access_token, recovery_code | SECRET |
| sensitive_date, document_date, expiration_date, transaction_date | PRIVATE_DATE |

**Zero-shot labels** (outside the training set; quality unmeasured, so their findings carry a
distinct validation code): medical_condition, medication, ethnicity, religion,
political_affiliation, trade_union_membership, sexual_orientation, biometric_data, genetic_data,
criminal_record, citizenship_or_immigration_status, nationality, gender, gender_identity, age,
veteran_status, alias. Also the plain `date` label, which is **always review-only** because it
also matches invoice dates and timestamps.

**Built-in cut-offs** (starting points, not calibrated; scores are not probabilities):

| Labels | threshold / review_threshold |
|---|---|
| Entities that are RESTRICTED in policy | 0.40 / 0.25 |
| Bank and account numbers | 0.50 / 0.50 (no review band: order and part numbers score 0.25 to 0.50) |
| Zero-shot labels | 0.50 / 0.50 |
| Everything else | 0.55 / 0.35 |

Context words near the span, within 10 words and 200 characters, can raise a review-band score
by 0.15 or lower it by 0.20. Examples: "passport" raises a PASSPORT score; "order", "invoice",
"tracking" or "sku" lowers an ID score.

## Who covers what

The two detection paths overlap on purpose:
- **The rules** give certainty where a format or checksum exists.
- **The model** covers what has no fixed format.

| Data | Rules | Model |
|---|---|---|
| Names in running text ("Dr. Priya Shah signed...") | Only in form fields (`First name:`) | **Yes** (PERSON and parts) |
| Addresses, cities, countries | US military form only | **Yes** (ADDRESS, LOCATION, POSTAL_CODE) |
| Email, phone | **Yes** | Yes |
| Cards, IBAN, SSN, national IDs with a checksum | **Yes** (checksum) | Partly (generic GOVERNMENT_ID, PAYMENT_CARD) |
| IDs with no format (passport, licence, account) | With a label | **Yes**, label or not |
| Secrets, tokens, passwords | With credential context | **Yes** |
| Dates of birth | With a label or header | **Yes** |
| Other private dates | No | **Yes**, review-only for the plain `date` label |
| Special categories (health, religion...) | Keywords, review-only | Zero-shot labels, in context |
| Your own codes | **Dictionary / custom types** | No |

With `PII_NER_PROVIDER=none`, only the rule rows remain. Names in prose and addresses are then
not found.

## How rule and model findings are combined (merge)

`detectors/merge.py` (MERGE_VERSION 2). When a model finding overlaps another finding of the
**same entity**, one is kept:

1. a rule or dictionary finding **with evidence** beats a model finding;
2. otherwise the longer span wins;
3. at equal length, the rule finding beats the model finding, and between two model findings
   the higher score wins.

Rule findings are never merged with each other. Across entities, there is one case only. A
model finding on exactly the span of a rule finding with evidence is dropped when it adds
nothing: it brings no new policy trait and no higher tier, and the scan keeps the rule
finding's type. Otherwise both findings stand.

## How borderline model findings are settled (resolution)

`resolution/resolve.py` (RESOLUTION_VERSION 2). It runs locally, and nothing leaves the
process. A model finding scored between its label's `review_threshold` and `threshold` is
settled in this order:

1. context words near the span (applied in the detector, above);
2. repetition: the same value of the same entity already accepted elsewhere in the document;
3. the column prior: in a table, a column the column classifier labelled with this entity (a
   table too large for one read is read in parts, and its labels come from a sample of it,
   the sampled mode's rows, applied to every part; gap T115);
4. the verifier model, when configured: 0.70 or more accepts, 0.30 or less drops;
5. the external adjudicator, when one is plugged in (none ships);
6. the policy: a **RESTRICTED** entity is accepted, anything else **stays for review**.

The validation code records what settled it, for example `model_candidate_accepted_by_context`
or `model_candidate_below_threshold_needs_review`. The stored score is always the model's own.
Findings left for review start as **Keep** in the redaction flow. They are never silently
redacted or silently dropped: a reviewer decides.

## Classification and regulations

`policy/policy.py` (`POLICY_VERSION starter-multi-jurisdiction/0.4.2`) keeps three things apart:
- **detection**: what the value is;
- **legal mapping**: which law might apply;
- **internal classification**: how carefully to handle it.

- **Traits.** Each of the 82 entities has traits, such as `personal`, `gov_id`,
  `special_health`, `pci_pan`, `hipaa_id` or `child`. Examples: EMAIL is personal and a HIPAA
  identifier; US_SSN is a government ID (also under CCPA and HIPAA); PAYMENT_CARD is a PCI card
  number and GLBA financial data.
- **Rules.** 107 rules map traits to categories in 18 frameworks: GDPR, UK GDPR, CCPA/CPRA,
  HIPAA, DPDP (India), LGPD, PIPEDA, Quebec Law 25, the Australian Privacy Act, PDPA
  (Singapore, Malaysia, Thailand), APPI, PCI DSS, GLBA, US state privacy laws, COPPA and BIPA.
  Each rule has a reason and a citation link.
- **Internal label.** **RESTRICTED** covers 47 entities: government IDs, financial codes,
  precise location, criminal records, special categories, children's data, SECRET and
  MEDICAL_RECORD_NUMBER. Everything else is **CONFIDENTIAL**.
- **Every mapping is a candidate.** Whether a law applies depends on who holds the data, where
  and why. Each policy version is locked to its content hash, and legal sign-offs are recorded
  per framework (`policy/reviews.py`). None is signed off yet.
- **Rules the policy keeps:**
  - Zero findings never mean public, compliant or safe to share.
  - Health-related text alone never claims HIPAA.
  - A generic identifier is never GDPR Article 9 data.
  - A broad model label is never mapped to a finer subtype without more evidence: a
    sensitive_date is not a date of birth.

## What is stored

- **Values are not stored.** A value is normalized per entity (`audit/normalize.py`), then
  fingerprinted with a keyed HMAC (`audit/keys.py`). The fingerprint and a value-free shape are
  kept, and the raw value is dropped inside `scan_document`.
- **Lookups work without values.** Data-subject lookup and "same value elsewhere" both work on
  fingerprints.
- **Logs and errors never carry values.** No document text, matched value, file name or token
  appears in a log or error.
- **Previews are not stored.** A masked preview is computed on request (`transform/preview.py`).
  A reviewer who opens the original in the detection viewer is recorded as `original_viewed`.

## Redaction

Redaction is a separate step from detection. A reviewer approves it, and every output is checked
before anyone can download it.

**Flow** (`transform/redaction_service.py`):

```
preview (masked, computed on request)
   -> approve: refused if anything changed since the preview; stores an immutable snapshot
   -> worker run, per file:
        not fully scanned / no writer for the type -> not_redacted (reason code)
        original changed since upload             -> failed (source_changed)
        merge the approved spans (Redact wins; the strictest style wins)
        -> writer -> positional check -> re-scan -> encrypted output -> verified
        any writer or verification error          -> not_redacted (its code), no output
```

**Which findings are redacted.** The reviewer decides per finding: **Redact** or **Keep**. A
saved policy can also set a decision and style per data type.
- **Start as Keep:** only model findings left in the review band, and number-type spans with no
  digit. Preview marks them and offers Redact.
- **Default to Redact:** everything else, including keyword-only sensitive findings.

**Styles** (`transform/redact.py`; set per scan, or per data type):

| Style | Output for `jane@example.com` (EMAIL) | Notes |
|---|---|---|
| blackout | `████████████████` | |
| asterisks | `****************` | |
| label | `[EMAIL ADDRESS]` | |
| partial | `****@******e.com` | how many characters to keep, and on which side, are options |
| hash | first 16 hex of HMAC-SHA256(key, normalized value) | needs `PII_PSEUDONYM_KEY_FILE`; same value gives the same output: pseudonymous, not anonymous |
| pseudonymize | `[EMAIL ADDRESS 7F3A9C21B04D]` | same key and property |
| tokenize | `[EMAIL ADDRESS tok_...]` | reversible only through the vault (`transform/vault.py`), one audited request at a time |
| generalize | a coarser value for AGE, DATE_OF_BIRTH, PRIVATE_DATE, POSTAL_CODE, IP_ADDRESS; the label otherwise | |

**Writers**, one per file type; `WRITERS` is the only list, and `/v1/limits` reads from it:
`.txt .md .log .csv .json .xml .eml .docx .xlsx .pdf .png .jpg .jpeg .tif .tiff`.
- **How spans are placed.** Each span comes from its stored position, mapped back to the source
  through the same parsing that extraction used. Spans are never placed by searching for the
  text.
- **PDF** (`redact_pdf.py`). Pages stay vector. The text objects that hold a redacted character
  are removed, and that line becomes an image patch with the box (gap T71). The kept words go
  back in as an invisible text layer, so the page stays searchable (gap T69). Rotated pages,
  Form XObjects and /ActualText fall back to whole-page images. The scan's text (pypdf) and the
  writer's (PDFium) must hold the same characters; a block PDFium orders elsewhere is placed only
  when it matches one block on the other side and occurs once in each reading (the copy's
  read-back is held to the same rule), and PDFium's
  line-end hyphen counts as "-" (gap T106). A box is the value's characters on one line, padded
  on every side; the padding no longer stops at kept text beside the value (gap T147 replaced
  gap T106's stop, which left a few pixels of an italic value's ink outside its box). Kept text
  under a box refuses the copy, with two exceptions on the box's own line (gap T147): a kept word
  made only of `_`, `.` and `-` (a form's fill-in line a name is printed on; the line is judged
  across the way the characters run, from their angle: on a page turned 90 or 270 degrees the
  fill-in line is the value's, and on a landscape page turned back by a transform the next line
  is not; on text slanted more than a degree off a quarter turn the picture judges, and from
  about 3 degrees a word of leaders on the next line can pass there, the value still covered), and
  a mark with no letter, digit or combining mark whose centre is past the value's characters (a
  comma right after a value, under the padding), only where the text reads upright in the
  rendered page (the characters' turn and the page's /Rotate cancel out) and judged there. On any
  other page (text running down the picture or upside down, slanted or mixed angles), or where
  PDFium cannot give the characters' angle, a mark under a box refuses the copy (the user's
  decision, 2026-12-08); one gap is recorded in gap T147: text sheared to run diagonally (a vertical
  shear, which PDFium's angle ignores) counts as upright, so a mark from the next line can pass there.
  Apart from such a mark beside the value, only `_` `.` `-` may sit under
  a box, and no part of a value's ink may show outside it: a letter or digit right beside a value
  (a raised footnote digit, a glued `s`,
  `'s` after a small italic name), which gap T106's stop kept out of the box and which was
  written then, is now under the box and refused (the user's decision, 2026-12-08). Some layouts are
  refused rather than half-redacted. A refused copy's result says which of the writer's checks
  refused it (gap T146): `pdf_kept_text_under_box`, `pdf_page_keys_left`,
  `pdf_page_count_changed`, `pdf_text_layer_mismatch`, `pdf_page_size_changed` or
  `pdf_box_not_black`, beside the reason `verification_failed`.
- **Images** (`redact_image.py`). Black boxes cover the OCR word boxes, whatever the style.
  This uses Tesseract only. The text read again from the saved pixels must match the scan's
  keyed hash, or the file is refused.
- **Large TXT, MD, LOG and CSV files** stream through, in pieces.

**Verification** (both checks must pass, or there is no output):
1. **Positional.** The output is parsed again, and every span's new position holds exactly its
   masked form.
2. **Re-scan.** Detection runs over the output with the same pipeline, and nothing may overlap a
   masked position. A label like `[EMAIL ADDRESS]` is recognised as the mask, not as a value
   (gap T38).

Outputs are encrypted at rest (AES-GCM). For sources scanned in place, folders and SQL tables,
`privacy-scan redact` and `privacy-scan transform` write **copies** with the same writers and
re-scan. They never change the source.

## How well it works (measured)

- **Gates** (`config/eval_gates.yaml`), measured on the whole pipeline (rules plus model):

  | Gate | Limit |
  |---|---|
  | Recall on RESTRICTED entities | at least 0.95 |
  | Precision on all entities | at least 0.85 |
  | Benign documents flagged | at most 0.10 |
  | Gap between best and worst document family | at most 0.05 |

- **Release gate** (`scripts/release-gate`). It fails a release that is worse than the last
  recorded one by more than 0.01, or that has more benign false positives.
- **Released model, recorded 2026-12-01** (`data/gold/model/results/release.json`):
  `gliner2/2.6.0+labels@870c496fa77a+adapter@6ad8aab0ae12`. Recall on RESTRICTED entities 1.00,
  precision 1.00, benign flag rate 0.00, family gap 0.00, on 55 model-corpus and 30 benign
  documents.
- **Limits of that evidence.** The corpora are small and synthetic, written by the same hand as
  the training data. Treat these numbers as regression checks, not field accuracy.
- **Calibration.** Score calibration per data type is measured, never applied
  (`python -m pii_app.eval.calibrate`).

## Where to change things

| To | Edit | Then |
|---|---|---|
| Add a country ID | a pack in `detectors/packs/`, a check in `identifiers.CHECKS`, a normalization rule, a catalog entry, gold in `build_corpus` | bump the rules detector name; run `scripts/release-gate` |
| Change a model label or cut-off | a labels file (`PII_GLINER2_LABELS_PATH`, example `config/labels.example.yaml`) | the detector name changes and assets rescan |
| Add an organisation-specific type | `PII_DICTIONARY_PATH`, or Custom types in the UI | nothing else |
| Map an entity to a new regulation | `policy/policy.py` traits and rules | the policy version and its hash in `policy/reviews.py` |
| Change merge or resolution rules | `merge.py` / `resolve.py` | bump MERGE_VERSION / RESOLUTION_VERSION |
| Retrain the adapter | `privacy-scan train --config config/train.example.yaml` | compare adapters and pass the release gate before adopting |

Related: [README](../README.md), runbooks in [docs/runbooks/](runbooks/README.md)
(release gate, vault, upload server), the engine spec [pii-engine-spec.md](specs/pii-engine-spec.md).
