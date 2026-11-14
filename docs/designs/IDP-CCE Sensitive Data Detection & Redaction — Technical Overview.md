# IDP-CCE: Sensitive Data Detection & Redaction — Technical Overview

Nov 13, 2026 · @Ajit Sahu

## Purpose and scope

IDP-CCE (the CDD/CDR engine) finds personal and health data in files, cloud storage and databases, checks each finding, applies the customer's redaction policy, and writes back a masked copy with a count report. It covers 28 data types for two regions, US and India.

The engine runs five stages, and their initials name the API modes:

| Stage | Code | What it decides |
| --- | --- | --- |
| Detect (D) | `DETECT/detect.py`, `CCE/` | Which tokens look like sensitive data |
| Identify (I) | `IDENTIFY/identify.py` | Which of those types apply to the region, one type per token |
| Confirm (C) | `CONFIRM/confirm.py` | Which candidates pass a validator (checksum, format, lookup list) |
| Tag (T) | `TAG/tag.py` | Which confirmed types the policy says to redact today |
| Redact (R) | `REDACT/redact.py` | Where each tagged value sits in the output, and how to mask it |

Production runs all five stages (DICTR) through the FastAPI app `idredact:DICTR_IDR_ENT` on port 6688. The older single-mode apps (D, DI, DIC, DTR, DITR) are still in the code but not shipped.

The engine has no built-in notion of a named regulation. Compliance with a law such as GDPR, DPDP or HIPAA is expressed as two inputs: the **region** (which types to look for) and the **redaction policy** (which types to mask, and in which date window). The section on regulation coverage maps the 28 types to the regulations they serve.

## Supported data sources

The engine handles all three data shapes, but it only has two code paths. A flag, `STRUCTURED_DATATYPE_FLAG`, is set to true for tables (CSV, XLSX, XLS, database rows) and false for everything else. Semi-structured data goes down the unstructured path: it is flattened to text before detection.

| Shape | Sources | How the engine reads it | Path |
| --- | --- | --- | --- |
| Structured | MySQL, MariaDB, PostgreSQL, YugabyteDB, Oracle, MS SQL Server | Table read in chunks; each row keyed by a unique-ID column | Structured: column names act as hints |
| Structured | Cassandra | Table read in chunks, keyed by a unique-ID column | Structured |
| Structured | CSV, XLSX, XLS, Parquet | Read into a table, sheet by sheet for Excel | Structured |
| Semi-structured | MongoDB collections | Each document serialised to JSON text; values masked by walking the document | Unstructured |
| Semi-structured | JSON, LOG files | Read as raw text; JSON is not parsed | Unstructured |
| Semi-structured | Email (EML, MSG) | Subject and body parts extracted; headers are copied, not scanned | Unstructured |
| Semi-structured | DICOM medical images (`.dcm`) | Header tags as text, plus OCR on text burned into the pixels | Unstructured |
| Unstructured | PDF (text and scanned), DOCX, DOC, PPTX, PPT, TXT | Text extracted per page, paragraph or slide; scanned pages go through OCR | Unstructured |
| Unstructured | JPG, JPEG, PNG images | OCR text regions | Unstructured |
| Unstructured | Free text in an API call (`/dictr_idr_ent_text/`) | Text taken as is, processed inline | Unstructured |

Files can come from four places besides a direct upload: AWS S3, Azure Data Lake Gen2, Google Drive and SharePoint. The engine reads from and writes back to the same location through `utils/connector.py`.

What the structured path adds: some types are gated by context. Health insurance number, medical record number, patient account number, date of birth, admission date and discharge date are only matched when a keyword is present (for example "insurance … number", "MRN", "date of birth", "discharge"). In a table the keyword must be in the column name. In unstructured text the engine checks the same sentence instead, so a bare 10-digit number with no keyword nearby is not tagged as a medical record number.

## Detection

Detection is a funnel: a wide net of rules and models proposes candidates, and three later stages narrow them down. Only values that survive every stage reach redaction.

**1. Text extraction.** Each source is turned into text units first: table cells (with their column name), document sentences, slide text, email body, DICOM tag values, or OCR words from images and scanned pages (EasyOCR for images, Tesseract for scanned PDFs and DICOM pixels).

**2. Candidate finders.** Every text unit goes through two families of finders at once:

| Finder | Finds | Code |
| --- | --- | --- |
| Pattern rules | Account and card numbers, SSN, Aadhaar, PAN, voter ID, driving licence (India and all US states), phone, email, IP, MAC, subnet mask, IMEI, device ID, geolocation, marital status, sexual orientation | `CCE/pattern_matcher.py` |
| Date rules | Date of birth, admission and discharge dates, normalising two-digit years and US vs EU day order | `CCE/DOB_matcher.py` |
| Address parsing | US addresses, Indian addresses with PIN code, US military addresses, plus neighbouring-token expansion | `pattern_matcher.py`, `utils/unstructured_address_mapping.py` |
| Language models (names) | First and last names: a name counts if any of three spaCy English models tags it as a person | `CCE/entity_recognizer.py` |
| Language model (health) | Diseases and medications (scispaCy biomedical model) | `CCE/entity_recognizer.py` |

A fine-tuned DistilBERT model for account, card, licence and SSN numbers is still loaded at start-up, but its output is hard-coded empty in every active path, so it plays no part in today's results.

**3. Post-processing** (`utils/post_processor.py`). The finders' results are merged into one table: one row per token, type and finder. Conflicts are settled by column hints for tables and by summed scores for text; a phone/account tie goes to phone. Names scoring under 0.8 are dropped, card numbers that fail the Luhn check are dropped, and any value that never actually occurs in the source is removed. Each surviving value gets a count and a location (cell, or position in the document).

**4. Identify.** Keeps only the types valid for the region and gives each token a single type.

**5. Confirm.** Runs one validator per type. A value is confirmed only if it passes:

| Check | Types |
| --- | --- |
| Checksum | Card number (Luhn + card-network prefix), Aadhaar (Verhoeff) |
| Issuing rules | SSN area, group and serial ranges |
| Format | PAN, voter ID, account number, email |
| Lookup list | India driving licence against the RTO code list; US licences against state formats |
| Parser | Phone (`phonenumbers` library), IP, MAC, subnet mask, dates |
| Model confidence | First and last names (score of at least 0.8) |
| Clean-up rules | Disease and medication: minimum length, no HTML fragments, common lab analytes excluded |
| Passes through | Address, marital status, orientation, IMEI, device ID, geolocation, insurance, record and patient account numbers |

The output of Confirm is the set of **confirmed** values, which is what the policy acts on next.

## Regulation coverage

A regulation is applied as a policy, not as code. For each job the middleware sends a rule configuration, one entry per data type: `"TYPE": "True|False,start_date,end_date"`. `get_entities_to_redact()` turns it into a redaction flag plus a date window, and Tag marks a confirmed value for redaction only if its type is switched on and today falls inside the window. The region (`IN` or anything else, treated as US) decides which types are looked for at all.

So "redact per GDPR" means: pick the region, then switch on the types that regulation treats as personal or sensitive. The table below is that mapping for the six regulations most relevant to US and Indian customers.

| Regulation | What it protects | Engine types to switch on | Not covered by the engine |
| --- | --- | --- | --- |
| DPDP Act 2023 (India) | Any digital personal data of a person in India | FNAME, LNAME, DOB, EML, PHN, ADDR, ADHR, PAN, VTR, DL, ACC, CRE, IP, MAC, IMEI, DEVICE\_ID, GEOLOCATION (region `IN`) | Passport number, UPI ID, ration card, IFSC-linked account context |
| GDPR (EU) | Personal data; extra care for special categories (health, sex life and orientation, race, religion, politics, biometrics) | Identity, contact, online identifiers (IP, MAC, device ID, geolocation), ORIENTATION, DISEASE, MEDICATION | EU national IDs and IBAN (no EU region), race, religion, political views, biometric data |
| HIPAA (US health) | The 18 Safe Harbor identifiers in health records | Names, ADDR, DOB, DOA, DOD, PHN, EML, SSN, MRN, HIN, PAC, ACC, DL, IP, DEVICE\_ID, plus DISEASE and MEDICATION for clinical content; DICOM images | Fax numbers (only if they match phone patterns), URLs, vehicle IDs, certificate numbers, biometrics, full-face photos |
| PCI DSS (payment cards) | Primary account number (card number) and cardholder name | CRE (Luhn-checked), FNAME, LNAME | Card expiry date and CVV are not separate types |
| CCPA / CPRA (California) | Personal information; sensitive PI includes SSN, licence, account and card numbers, precise geolocation, health, sexual orientation | SSN, DL, ACC, CRE, GEOLOCATION, ORIENTATION, DISEASE, MEDICATION, plus identity and contact types | Passport, login credentials, race, religion, union membership |
| GLBA (US financial) | Non-public personal information held by financial institutions | FNAME, LNAME, ADDR, PHN, EML, SSN, ACC, CRE, DOB | Account balances and transaction details |

This mapping is a general reading of each regulation, not legal advice; confirm it with the compliance team before using it as a customer policy. It was written from memory, without looking the texts up.

Two engine behaviours matter for compliance. A type whose date window cannot be parsed is redacted anyway (fail-open toward privacy). MongoDB and Cassandra jobs ignore the date window and use the flag alone.

## Redaction

Redaction makes no decisions of its own: it masks the exact values that Confirm and Tag passed, wherever they appear in the source. It never finds new sensitive data, so a value missed earlier stays visible.

For every value it builds a mask of `*` the same length, sorts values longest first (so a phone number inside an account number is not half-masked), then finds and replaces each occurrence. The output is saved as `<name>_[REDACTED].<ext>` in the same location the source came from, or sent back as rows for databases.

| Shape | Source | How values are found | How they are masked |
| --- | --- | --- | --- |
| Structured | SQL and Cassandra rows | Per row, only that row's own values, in every cell except the unique-ID column | `*`; rows sent to the middleware, which creates `<table>_redacted` |
| Structured | CSV, XLSX, XLS | Whole-word match in each cell | `*`; Excel formatting and formulas are lost |
| Structured | Parquet | Substring match in each cell | `*` |
| Semi-structured | MongoDB documents | Walks every key, list and string | `*`; the redacted document is returned |
| Semi-structured | JSON, LOG | Substring replace on the raw text | `*`; matching keys are masked too |
| Semi-structured | Email (EML, MSG) | Subject and body | `*`; a new EML is built; headers and attachments are not carried over masked |
| Semi-structured | DICOM | Every text tag, plus OCR words in the pixels | Tags `*`, private tags removed, pixel text boxed black |
| Unstructured | PDF with text | PDF text search | True redaction: the text is removed from the file, then `*` drawn over it |
| Unstructured | Scanned PDF | OCR words at 250 dpi, single-word match | Black box; multi-word values such as a full name are missed |
| Unstructured | DOCX, DOC | Whole-word match in paragraphs, headers, footers | `*`; tables and text boxes are not redacted |
| Unstructured | PPTX, PPT | Text in each shape | `*`; tables, notes and grouped shapes are skipped |
| Unstructured | TXT | Substring replace | `*` |
| Unstructured | JPG, PNG | OCR text regions containing the value | The whole region is boxed black |
| Unstructured | Free text API | Replace on the confirmed values | `*`; Tag is skipped on this path |

Three masking styles result: same-length `*` (the value is gone but its length shows), true PDF redaction (gone, no trace), and black boxes on images (gone, but anything OCR missed stays visible). Matching is exact and case-sensitive, so `JOHN` is not masked when `John` was found.

## Results and reporting

Every job reports, per data type, how many values each stage kept, so a reviewer can see where findings dropped out. Counts are built by `file_pii_breakdown_CONFIRM`, `_TAG` and `_REDACT` in `utils/auxiliary_functions.py`.

| Output | What it holds | Built in |
| --- | --- | --- |
| Detect report | File metadata, count per type, count per value, total unique and total findings, tokens judged not sensitive | `PostProcessor.process_output_DETECT` |
| Stage breakdowns | Per type: identified, confirmed, tagged and redacted counts | `utils/auxiliary_functions.py` |
| Locations | Cell (structured) or position (documents) of each value | `get_tokenIC_locations` |
| Per-record metadata (databases) | `{row_id: {type: [values]}}` for confirmed values, sent as a JWT | `utils/RecordwiseMetadataGenerator.py` |
| Batch results (SQL, Cassandra) | `results.cde = {type: {detected, identified, confirmed, tagged, redacted}}`, read by the middleware promotion worker | `worker_task_definition.py`, `worker_tasks_cassandradb.py` |
| Quality metrics | Accuracy, precision, recall, F1, words processed | `utils/model_metrics.py` |

The batch `cde` block was added on this branch (commit `506476e`). Today only `confirmed` is filled; `detected`, `identified`, `tagged` and `redacted` are written as 0. A database batch moves from `in_progress` to `discovered` after Confirm and to `redacted` after Redact.

The quality metrics compare each stage with the next (for example, how many detected values were confirmed). They are not measured against labelled ground truth, so they show filtering rates, not accuracy.

## End-to-end processing flow

All three source shapes meet in one pipeline after text extraction; the region and the redaction policy are the only regulation-specific inputs.

&#91;embedded content: end-to-end flow · 3 source shapes, 5 stages, 2 job inputs\]

Databases and large sources are split into batches by a parent task; each child batch runs all five stages and reports progress after each one. A free-text API call runs Detect, Identify and Confirm inline and skips Tag.

## Known limitations and open items

The gaps below can leave sensitive data visible in output that a customer believes is compliant. They are ordered by that risk.

| Area | Gap | Effect |
| --- | --- | --- |
| Redaction | DOCX tables and text boxes, PPT tables and notes, email headers (To, From, Cc, Date) and attachments are not masked | Names and emails in these parts stay readable |
| Redaction | Scanned PDFs match single OCR words only | Full names and addresses on scanned pages are missed |
| Redaction | Matching is exact and case-sensitive | `JOHN SMITH` stays when `John Smith` was found |
| Redaction | Substring matching in TXT, LOG, JSON, Parquet, MongoDB and database cells | A short value can mask part of an unrelated word or number |
| Detection | Only two regions, US and India | No EU national IDs, IBAN, UK NINO, passport numbers or UPI IDs |
| Detection | Address, IMEI, device ID, geolocation, insurance and record numbers are not validated in Confirm | Higher false positives for these types |
| Detection | The DistilBERT model is loaded but unused | Number types rely on pattern rules alone |
| Policy | Name-inside-address rules R1 and R2 exist but are off (`REDACTION_RULES = []`) | Street names that look like person names are masked as names |
| Policy | No named regulation profiles | Each customer policy is built by hand per type |
| Formats | File extension checks are case-sensitive | `FILE.PDF` or `IMG.JPG` fails |
| Formats | Images inside DOCX and PPTX are not OCR'd; BMP, GIF, TIFF and WEBP are unsupported | Text in embedded images stays visible |
| Reporting | Batch `cde` results fill only the confirmed count | The stage funnel cannot be shown per batch yet |
| Logs | `redact_dataframe` prints original rows to stdout | Raw personal data ends up in container logs |

Open question: should the engine ship named regulation profiles (DPDP, GDPR, HIPAA, PCI DSS) that pre-fill the per-type policy, instead of relying on the middleware rule configuration?
