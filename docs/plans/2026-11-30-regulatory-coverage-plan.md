# Regulatory coverage: what sensitive data we miss, and the plan to detect it

Date: 2026-11-30. Asked by the user: "do some discovery what even sensitive data as per regulation is
not detecting ... plan to detect it ... mostly US, Canada, EU-GDPR, DPDP, PDPA etc."

Status: slice 1 built 2026-11-30 (T85, T86, T87, T89, T95; docs/plans/2026-11-30-regulatory-coverage-implementation-plan.md). T88, T90-T94 and T96 are next, each in its own plan. Finding from A2: MyKad has no check digit, so a random value passes its date and place-of-birth check about 1 time in 40; it always needs its label, hyphenated or not.
Nothing here is legal advice. Every new mapping is a candidate until the legal review that T70
records (no sign-off exists yet).

## 1. Outcome

**Goal:** for the five priority regimes, every data category the law names is in one of two states:
- detected, with accuracy measured on a gold corpus; or
- written down as out of reach, with the reason (for example, it needs context the text does not give).

**Baseline (today, measured from the code):**
- **Defined:** the policy (`policy/policy.py`) defines 79 data types, and 78 of them have a detector.
  `PRIVATE_URL` is mapped to HIPAA, but nothing ever emits it.
- **Measured for rules:** 13 types have gold examples for the rules (`data/gold/rules`). All are
  India IDs, SSN, card, email, phone, IP or vehicle.
- **Measured for the model:** 36 types have model gold (`data/gold/model`). 28 of them have only
  5 examples each, which is not enough to state a precision.
- **Unmeasured identifier rules:** the rules for CA_SIN, UK NHS/NI, DE Steuer-ID, AU TFN/Medicare,
  BR CPF, SG NRIC, JP My Number, IMEI, IN voter ID and US/IN driving licences have unit tests but
  no gold.
- **English-only keywords:** every special-category keyword (`detectors/sensitive.py`) is English.
  Identifier labels are English, plus Hindi for India and German for the Steuer-ID.
- **Missing frameworks:** the policy has none for Malaysia, Thailand, Quebec, the US state laws other
  than California, COPPA, FERPA or BIPA. Those regimes get no pack and no mapping, even for data
  we already detect.

**Target:** close the P1 gaps below, and measure every priority-regime type on at least 20 gold
examples with hard negatives.

## 2. What the regulations name, against what we do

Key:
- **D+M**: detected and measured.
- **D**: detected, unmeasured or thin.
- **D-en**: detected in English only.
- **K**: keyword or zero-shot only (a topic mention, not linked to a person).
- **map**: detected, but the framework is missing from the policy.
- **NONE**: not detected.

### United States

| Law / category | Status | Gap |
|---|---|---|
| CCPA/CPRA SPI: SSN, DL, state ID, passport | D+M (SSN), D (DL, passport by label) | US passport only with a label |
| CCPA SPI: account log-in, card or account + credentials | D (document note) | - |
| CCPA SPI: precise geolocation | D (labelled coordinates only) | unlabelled lat/long pairs |
| CCPA SPI: racial/ethnic, religion, union, sex life, health, genetic, biometric, neural, citizenship/immigration | K | measurement; linkage |
| CCPA SPI: contents of mail, email or text | D (EML headers) | - |
| HIPAA 18 identifiers (45 CFR 164.514(b)(2)) | mostly D | **NONE:** date of death, ages over 89, URLs (`PRIVATE_URL` has no detector), full-face photographs, biometric identifier values (keyword only), health plan beneficiary formats (Medicare MBI) |
| HIPAA: provider identifiers in health records | NONE | NPI (Luhn, prefix 80840), DEA number (checksum) |
| GLBA NPI | D | income, credit score, loan numbers are keyword only |
| State comprehensive laws (about 20, CO, CT, VA, TX, OR, VT...) | map | no `US_STATE_PRIVACY` framework. New sensitive types: **transgender/nonbinary status** (CT, OR, VT; we have GENDER_IDENTITY), **crime victim status** (NONE; verify which states), **neural data** (CO, CT; we have it), minors (known child, under 13/16/18 by state) |
| Consumer health data (WA My Health My Data, NV, CT) | K | reproductive and sexual health, gender-affirming care: keywords missing |
| COPPA (under 13) | map | CHILD_AGE exists (under 18); no COPPA framework, no under-13 split |
| FERPA (education records) | NONE | student ID, transcript, GPA, disciplinary record |
| BIPA (IL) and TX/WA biometric laws | map | biometric keywords exist; no framework |
| State breach-notification definitions | partial (notes) | IRS Identity Protection PIN, ITIN format, health insurance information as a breach combination |
| Tax IDs: ITIN, EIN | D (label only) | ITIN format check (9XX-[5-9]X-XXXX) |
| VIN | D (label only) | ISO 3779 check digit allows standalone detection |

### Canada

| Law / category | Status | Gap |
|---|---|---|
| PIPEDA personal information; Sch. 1 4.3.4 medical and income records | D, map | - |
| SIN | D (unmeasured) | **French label missing: NAS, numéro d'assurance sociale** |
| Provincial health card numbers (PHIPA ON, HIA AB, QC, BC) | NONE | OHIP (10 digits + version code), RAMQ (4 letters + 8 digits), BC PHN (10 digits, mod 11), AB (9 digits) |
| Provincial driver's licences | D (generic label) | per-province formats (ON, QC, BC, AB), as US_DL_FORMATS does for states |
| Canadian passport | D (label) | format check (2 letters + 6 digits) |
| Quebec Law 25: sensitive by nature (medical, biometric, intimate) | K, en only | **no QUEBEC_LAW25 framework; no French keywords or labels** |
| Bill C-36 (introduced 2026-06-15, replaces C-27) | - | watch only; PIPEDA still applies |

### EU GDPR (and UK GDPR)

| Category | Status | Gap |
|---|---|---|
| Art. 4(1) identifiers: name, contact, online IDs, location | D+M (en) | - |
| Art. 9(1): racial/ethnic, political, religious/philosophical, union, genetic, biometric, health, sex life/orientation | K, en only | **no keywords or labels in FR, DE, ES, IT, NL, PT, PL**; model zero-shot unmeasured |
| Art. 10 criminal convictions | K, en only | as above |
| Art. 8 children | D (age/DOB under 18) | - |
| Art. 87 national identification numbers | **mostly NONE** | only DE Steuer-ID, IBAN and UK NI/NHS today. **Missing, all with checksums:** FR NIR (mod 97 key), ES DNI/NIE (mod 23 letter), IT codice fiscale (check char), NL BSN (11-proof), BE national register (mod 97), PL PESEL, SE personnummer (Luhn), FI HETU (mod 31), IE PPSN (mod 23), PT NIF, AT SV-Nummer, DE Personalausweis (ICAO check digits), DK CPR (label only) |
| Passports by country | D (label, en) | local-language labels |

### India (DPDP Act 2023, Rules 2025)

| Category | Status | Gap |
|---|---|---|
| The Act has no sensitive category; all digital personal data | D | - |
| Children under 18 (s. 9; the Rule 10 consent duty applies from May 2027) | D | reason text should name the Rules' date |
| Persons with disability under a lawful guardian (s. 9, Rule 11) | K ("disability") | - |
| Aadhaar, PAN, voter ID, DL, ration card, UAN, ABHA, CKYC, GSTIN, UPI, IFSC, vehicle | D+M (en + Hindi) | - |
| **Aadhaar Virtual ID (VID)** | NONE | 16 digits with a Verhoeff checksum, label "VID / virtual ID" |
| Masked Aadhaar (XXXX XXXX 1234) | NONE | its own validation code, so scans count masked copies separately |
| Indian passport | D (label) | format (1 letter + 7 digits) |
| TAN, ESIC IP number, EPF member ID | NONE | formats plus labels |
| Labels in other Indian languages | NONE | Bengali, Tamil, Telugu, Marathi, Gujarati, Kannada, Malayalam for the top IDs |
| Caste | NONE | **decision needed**, not in DPDP; see section 6 |

### Singapore, Malaysia, Thailand (the three PDPAs)

| Law / category | Status | Gap |
|---|---|---|
| SG: NRIC/FIN, birth certificate, work permit (PDPC NRIC guidelines) | D | - |
| SG: breach regulations' prescribed data (2021 Schedule) | D (document note) | Schedule not checked against the official text (already noted) |
| **MY: MyKad / NRIC number** | NONE | YYMMDD-PB-###G: date check plus a place-of-birth code table; standalone when hyphenated |
| MY s. 4 sensitive: health, political, religious, offences, **biometric (2024 amendment)** | K, en only | **no PDPA_MALAYSIA framework; no Malay keywords** |
| **TH: national ID (13 digits)** | NONE | mod 11 check digit; standalone in the dashed 1-2345-67890-12-3 form |
| TH s. 26 sensitive: race, ethnicity, political, religious/philosophical, sexual behaviour, criminal, health, **disability**, union, genetic, biometric | K, en only | **no PDPA_THAILAND framework; no Thai keywords** |
| Neighbours (PH Data Privacy Act, ID PDP Law, VN PDPL 2026) | NONE | PhilSys PSN, SSS, TIN; NIK (16 digits, encodes the date of birth); CCCD (12 digits); P3 |

### Categories no regime-specific entity covers yet

These are new entities, each with policy traits:
- `DATE_OF_DEATH` (HIPAA)
- `STUDENT_ID` and education records (FERPA)
- `CRIME_VICTIM_STATUS` (US states; verify the list)
- `FACE_IMAGE` and `SIGNATURE_IMAGE` (HIPAA identifier 17; BIPA face geometry only when it is processed)
- `CRYPTO_WALLET` (financial account identifier; optional)
- `PRIVATE_URL` (exists in the policy, no detector)

## 3. Discovery: assumptions to test before building

The `product-discovery` method: score each assumption by risk and certainty, and test the
riskiest first.

| # | Assumption | Risk if wrong | Certainty | Cheapest test |
|---|---|---|---|---|
| A1 | Customers' data holds non-English text (FR for Quebec and EU, Malay, Thai, Indian languages) | high: language work wasted | low | count scripts per segment (Unicode blocks: Thai, Devanagari, Tamil...) and stop-word hits for FR/DE/ES on the scans we have. Counts only, no text. Ask the DPO demo contact (2026-12-13) which countries they hold data on |
| A2 | Checksummed national IDs can run standalone without flooding false positives | high: benign noise | medium | run each new rule over data/benign and 100k random digit strings. Mod 11 or mod 97 checks pass about 1 in 11 or 97 at random, Luhn about 1 in 10. A rule whose random pass rate is over 1 in 1,000 needs its label |
| A3 | Keyword special-category findings help a reviewer more than they cost | medium | low | T86 gold with linked ("Priya's diagnosis: diabetes") and unlinked ("a diabetes awareness week") examples; measure precision per category |
| A4 | The legal mappings proposed (MY, TH, QC, US states, COPPA, FERPA, BIPA) are right | high: wrong claims | medium | T70 legal sign-off per framework before release |
| A5 | Structured sources (SQL, CSV, XLSX) carry most national IDs, with telling column names | medium | medium | inventory of column names across the saved sources (names only); the column prior (`resolution/columns.py`) can then carry country IDs cheaply |
| A6 | A face or signature detector is acceptable under the model policy (one model: GLiNER2) | high: blocked | low | spec decision (CLAUDE.md "Model policy"); see section 6 |

## 4. Ideas (brainstorm), and the recommendation

Seven ways to close the gaps, not exclusive:
- **A. One rule per ID** (format, checksum and nearby label). This is how `identifiers.py` works
  today. Precise and cheap per ID, but every country adds code.
- **B. Locale packs as data.** Move `ID_RULES`, `LABELED_IDS` and the sensitive keywords into one
  YAML pack per country or language: labels in the local language, formats, and the name of a
  checksum function from a fixed registry. Adding a country becomes data plus tests, not code.
  This is the "remove something" option: it removes per-country code.
- **C. Column-name priors.** A column called `nir`, `codice_fiscale`, `mykad`, `nas` or `bsn` is
  strong evidence. Extend the column dictionary in several languages; this is the cheapest win
  for databases.
- **D. Model labels.** Add `national_id_number` variants and the missing sensitive labels to
  fine-tuning (training plan T82e/T84). It generalizes, but its precision is lower than checksums.
- **E. Custom data types,** which exist in the UI today, as a documented stopgap for a customer's
  one-off ID until a pack ships.
- **F. A document-type classifier** (medical record, payslip, school transcript) to infer
  categories from unstructured text. A bigger bet that needs a model decision.
- **G. Inversion: flag unknown IDs by their label.** Catch identifier-shaped values after
  ID-number words in many languages ("numéro", "Nummer", "nomor", "เลข"). The Broad level already
  has `broad_unlabelled_number_review`; this extends the labels it knows.

**Recommendation: B first, with C, then A for each country inside the packs.**
- B makes the per-country work cheap and reviewable.
- C covers structured sources, where most national IDs live, with almost no false-positive risk.
- G is a cheap safety net for countries we have not packed yet.
- D and F come after the gold corpus exists to measure them.

## 5. Plan

Ranked by regime priority, how often the data appears, and cost. P1 is the next work.

### Phase 0: measure what we claim (P1, before any new detection)

- **T85 Coverage matrix as a test.** Add `data/regulatory/coverage.yaml`, mapping each
  (framework, category) to entities and a status. A unit test fails when:
  - a policy entity has no detector (today: PRIVATE_URL);
  - a framework category has no entity; or
  - a status claims "measured" without gold.
  This turns this discovery into a guard against regressions. PRIVATE_URL gets a detector (a URL
  carrying a person-specific path or query, for review) or leaves the policy.
- **T86 Gold for what is unmeasured.**
  - Rules gold: 10 or more per identifier rule that has none (CA_SIN, UK NHS and NI, DE Steuer-ID,
    AU, BR, SG, JP, IMEI, voter ID, DL).
  - Special-category gold: at least 20 per category, half of them unlinked hard negatives.
  - The gold stays synthetic and is never generated from training pools, as in the training plan.

### Phase 1: identifiers in the five regimes (P1, rules, high precision)

Each task adds format plus checksum plus labels (English and the local language), and gold.
A standalone rule is allowed only where A2's random pass rate allows it.

- **T87 Canada.**
  - SIN French labels (NAS, numéro d'assurance sociale).
  - OHIP, RAMQ, BC PHN and AB health card numbers.
  - Provincial driver's licence formats.
  - Passport format.
  - French labels for the generic `LABELED_IDS` (passeport, permis de conduire, date de naissance,
    numéro de compte).
- **T88 EU national IDs.**
  - First wave: FR NIR, ES DNI/NIE, IT codice fiscale, NL BSN, BE RRN, PL PESEL.
  - Second wave: SE, FI, IE, PT, AT, DE Personalausweis, DK.
  - Labels in each language.
- **T89 Malaysia and Thailand.**
  - MyKad (date plus place-of-birth code; standalone when hyphenated).
  - Thai national ID (mod 11; standalone in the dashed form).
  - Malay and Thai labels.
  - Passport formats.
- **T90 India.**
  - Aadhaar VID (Verhoeff).
  - Masked Aadhaar with its own validation code.
  - Passport format, TAN, ESIC and EPF member IDs.
  - Labels for the top IDs in seven more Indian languages.
- **T91 United States.**
  - Medicare MBI (fixed character classes; label-assisted).
  - ITIN format, VIN check digit, IRS IP PIN (label).
  - NPI and DEA numbers (label), marked as provider identifiers.
  - DATE_OF_DEATH (label), ages over 89 (from AGE and DOB).
- **T92 Column priors in many languages** (idea C). Column names for every T87-T91 identifier,
  and the special categories, in EN, FR, DE, ES, IT, NL, PT, MS, TH and HI.

### Phase 2: categories and languages (P2)

- **T93 New entities with traits:**
  - STUDENT_ID and education record (FERPA);
  - CRIME_VICTIM_STATUS;
  - reproductive and consumer-health keywords in HEALTH_DATA;
  - CRYPTO_WALLET (optional).
  Each is review-only (K) until gold exists.
- **T94 Special-category keywords in more languages:** FR, DE, ES, IT, NL, PT (EU and Quebec),
  Malay, Thai, Hindi. The current guard rules still apply (no ambiguous everyday words, no names).
  Measure the model's multilingual zero-shot labels on the same gold and keep whichever is more
  precise.

### Phase 3: policy, packs and notes (P1 for frameworks, after T85)

- **T95 Frameworks:**
  - PDPA_MALAYSIA: s. 4 sensitive, biometric from the 2024 amendment.
  - PDPA_THAILAND: s. 26, including disability.
  - QUEBEC_LAW25: sensitive by nature.
  - US_STATE_PRIVACY: the union of the state sensitive-data lists, each category citing its states.
  - COPPA: mapped from CHILD_AGE as a review category ("verify the age is under 13"), with no
    detection change.
  - BIPA. FERPA comes with STUDENT_ID in T93, because a framework with no data types would be an
    empty pack.
  - DPDP: name the Rules 2025 dates in the child reason text.
  Each gets citations (verified flag) and a pack. All are candidates until T70 sign-off.
- **T96 Breach-notification combination notes:** US state definitions (name plus SSN, DL, account
  and code, medical, health insurance, biometric, credentials), PIPEDA's real risk of significant
  harm, and GDPR Art. 33. These go in `policy.document_notes`, and the note never says that a law
  applies.

### Phase 4: tie into the model work (P2, after the training plan)

- The training plan's T82e/T84 should add the special-category labels and `national_id_number`
  variants with linked and unlinked examples. That lifts them from "zero-shot, unmeasured" to
  measured.

### Order and size

| Order | Tasks | Why first | Size (CC) |
|---|---|---|---|
| 1 | T85, T86 | no claim without measurement; the guard stops new silent gaps | ~1 day |
| 2 | T95 | detected data gets the right regimes at once, without new detection | ~0.5 day |
| 3 | B refactor + T87, T89 | packs make each country cheap; Canada, MY and TH are named priorities with none today | ~2 days |
| 4 | T88, T90, T91, T92 | EU, India and US identifiers; column priors | ~3 days |
| 5 | T93, T94, T96 | new categories, languages, notes | ~2 days |

## 6. Decisions for the user (before the build)

1. **Faces and signatures in images** (HIPAA identifier 17, BIPA). Detecting them needs an image
   model, and the model policy allows one model (GLiNER2). The options:
   - a small local face detector, with a spec change;
   - leave it out and say so in the coverage matrix.
2. **Caste (India).** Caste is not a DPDP category. It is protected elsewhere in Indian law, and
   reads as close to "racial or ethnic origin" under GDPR. The options:
   - its own review-only entity, with no Art. 9 claim;
   - leave it out.
3. **Which EU countries first.** The proposal is FR, ES, IT, NL, BE, PL, based on population and
   how common they are in customer data. A1's evidence may change it.
4. **Standalone or label-only for weak checksums.** Decide per rule from A2's numbers; the
   proposal is to require the label when the random pass rate is over 1 in 1,000.

## 7. Guardrails (CLAUDE.md, unchanged)

- A keyword or model match never establishes that a person's special-category data is revealed;
  every such finding stays a review candidate.
- No finer subtype without evidence: a health card number is not health data, and an NPI is a
  provider's ID, not a patient's.
- Generic identifiers never map to Art. 9.
- HIPAA applicability is never claimed from health text alone.
- Zero findings never imply compliant or safe.

## Sources (regulatory facts used above; verify against official text in T95)

- GDPR Arts. 4, 8, 9, 10, 87: https://eur-lex.europa.eu/eli/reg/2016/679/oj
- CCPA/CPRA SPI, Civ. Code 1798.140(ae): https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?sectionNum=1798.140.&lawCode=CIV
- HIPAA de-identification identifiers, 45 CFR 164.514(b)(2): https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-C/part-164/subpart-E/section-164.514
- US state sensitive-data changes 2026 (neural data, transgender status, geolocation sale bans):
  https://www.multistate.us/insider/2026/10/28/twenty-four-states-now-have-comprehensive-consumer-privacy-laws,
  https://compliancehub.wiki/state-privacy-law-sensitive-data-categories-2026-cross-state-comparison/,
  https://www.venable.com/insights/publications/2026/07/2026-mid-year-state-privacy-law-update
- DPDP Rules 2025 (notified November 2025; children's consent rule from May 2027):
  https://www.amsshardul.com/insight/enforcement-of-the-dpdp-act-and-notification-of-the-dpdp-rules/,
  https://en.wikipedia.org/wiki/Digital_Personal_Data_Protection_Rules,_2025
- Malaysia PDPA (Amendment) Act 2024 (biometric data as sensitive):
  https://mylaw.my/legislation/akta-perlindungan-data-peribadi-pindaan-2024,
  https://www.cheangariff.com/knowledge/2025/04/a-brief-overview-of-the-personal-data-protection-amendment-act-2024-and-its-implications-on-malaysias-data-protection-landscape/
- Thailand PDPA s. 26: https://www.pimlegal.com/2026/05/18/what-counts-as-sensitive-data-under-thai-law/
- Quebec Law 25 sensitive information; Canada Bill C-36 (after C-27):
  https://www.legal500.com/intelligence/canada/privacy/quebec's-privacy-law-25-what-you-need-to-know,
  https://www.blakes.com/insights/third-time-s-the-charm-canada-s-latest-approach-to-reform-the-federal-private-sector-privacy-framew/
