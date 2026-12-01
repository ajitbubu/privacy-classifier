# Regulatory Coverage, Slice 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure what the classifier claims per regulation and guard it with a test. Add Malaysia,
Thailand, Quebec, the US state laws, COPPA and BIPA to the policy. Move country ID rules into data
packs. Detect Canada's, Malaysia's and Thailand's identifiers. These are steps 1-3 of the spec's
order: T85, T86, T95, the pack move, T87 and T89.

**Architecture:**
- A coverage matrix (`data/regulatory/coverage.yaml`) and a checker (`eval/regulatory.py`) tie each
  (framework, category) to entities and a status. A unit test fails on drift.
- The country ID rules leave the Python literal `ID_RULES` for YAML packs
  (`detectors/packs/*.yaml`). The packs name their checks from a fixed registry in
  `identifiers.py`, so a country is data plus tests.
- The new frameworks are rows in `policy.py`, under a new locked policy version.

**Tech Stack:** Python 3.12, PyYAML (already a core dependency), pytest, the existing evaluation
tools (`pii_app.eval.*`), `scripts/release-gate`.

**Spec:** `docs/plans/2026-11-30-regulatory-coverage-plan.md` (sections 1-7). Read sections 2, 5
and 7 before any task.

**Later plans (not here):** T88 (EU IDs), T90 (India), T91 (US), T92 (column names), T93
(new categories, including FERPA), T94 (keywords in more languages), T96 (breach notes), and the
model tie-in. Each gets its own plan once this slice ships.

## Global Constraints

- Run everything with `PYTHONPATH=$PWD/src` and `.venv/bin/python`. Lint with `ruff check .`. Type
  check with `mypy` (`--strict` over `src/`). Coverage must stay at 85% or more.
- Every behaviour change cites its spec item in code (`# gap T85` ... `# gap T95`). The IDs must
  exist in `docs/plans/2026-11-11-requirements-gap-plan.md` first, or
  `tests/unit/test_spec_traceability.py` fails.
- All gold is synthetic and generated (`eval/build_corpus.py`), never copied from real records. Never
  read real customer documents. Never log document text, matched values or filenames.
- `data/gold/model/**` and `data/benign/**` must stay byte-identical. They are fingerprinted by
  the release gate and measured by the training plan, and T84 is deferred by the user's decision.
  New gold goes only in the rules corpus or the new `data/gold/sensitive/`.
- Any change to the rule detector's output bumps `RuleDetector.name` ("a new name rescans assets").
  `rules/0.4.0` becomes `rules/0.5.0` once, in Task 5. Task 6 ships under the same unreleased name.
- Any change to policy content needs a new `POLICY_VERSION` and its `reviews.VERSIONS` SHA-256
  entry. The version-lock test enforces this.
- Changes to detectors, policy, packs or evaluate need `scripts/release-gate` run with the model,
  and `data/gold/model/results/release.json` committed. `python -m pii_app.eval.release_gate
  --check` must pass at the end.
- Guardrails (CLAUDE.md, spec section 7):
  - Every new mapping is a candidate.
  - A health card number is a government identifier, never health data.
  - No generic identifier maps to GDPR Art. 9.
  - No finer subtype without evidence.
- Do not touch `connectors/` or the web UI. Packs reach the UI through `/v1/catalog`
  automatically.
- Commit by explicit paths. Never `git add -A`, because a second session may have edits in the tree.

- Detector tests build a segment as `tests/unit/test_coverage.py` does:
  `Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))`, in a helper `seg(text)`
  in each new test file.

## Review Focus

The five failure modes the spec implies that no task's main tests exercise, most likely first.
Each one's test sits in the task that owns the code.

1. **Thai text has no spaces.** A Thai label directly touching the number
   (`เลขประจำตัวประชาชน1234567890121`) is still detected, and a Thai label is never cut by a word
   boundary. Test in Task 6.
2. **The same digits are valid IDs in several countries.** A 12-digit value can pass the
   Aadhaar, MyKad and My Number checks, and a 9-digit value the SIN, TFN and ABA routing checks.
   Only the entity whose label is next to the value is reported. Tests in Tasks 5 and 6.
3. **French labels are written many ways.** `numéro`, `numero` and `N°`, straight or curly
   apostrophe (`d'assurance`, `d’assurance`), any letter case: all are detected. Test in Task 5.
4. **A broken pack must fail loudly.** A pack naming an unknown check, or holding a regex that
   does not compile, fails at import with the pack's file name. It never loads as zero rules.
   Test in Task 4.
5. **Placeholders are never valid.** All-same digits (`000000-00-0000`, `1-1111-11111-11-1`, OHIP
   `0000000000`) are never reported as valid IDs: they go to review if labelled, and are dropped
   otherwise. Tests in Tasks 5 and 6.

---

### Task 1: Coverage matrix and guard (T85), and the gap-plan entries

**Files:**
- Modify: `docs/plans/2026-11-11-requirements-gap-plan.md`. After the T83a entry, add one `- [ ]`
  entry per T85-T96, each a one-line summary from spec section 5 citing the spec file.
- Create: `data/regulatory/coverage.yaml`
- Create: `src/pii_app/eval/regulatory.py`
- Test: `tests/unit/test_regulatory_coverage.py`

**Interfaces:**
- Produces:
  - `STATUSES = ("measured", "detected", "keyword", "planned", "out_of_reach")`
  - `MEASURED_MIN = 20`
  - `COVERAGE = ROOT / "data" / "regulatory" / "coverage.yaml"`
  - `@dataclass(frozen=True) class Category: framework: str; category: str;
    entities: tuple[str, ...]; status: str; task: str | None; note: str`
  - `load_matrix(path: Path = COVERAGE) -> list[Category]`
  - `emitted_entities() -> set[str]`: quoted upper-case entity names found in
    `src/pii_app/detectors/*.py`, plus the `entity:` values in `src/pii_app/detectors/packs/*.yaml`.
    The pack glob may match nothing until Task 4.
  - `gold_counts() -> Counter[str]`: entity counts across `data/gold/rules/gold.json`,
    `data/gold/model/gold.json` and `data/gold/sensitive/gold.json` (a missing file counts zero).
  - `problems(matrix: list[Category], emitted: set[str], counts: Counter[str]) -> list[str]`
  - `main(argv: list[str] | None = None) -> int`: prints one line per category, with framework,
    category, status and entities, then a status count per framework. Returns 0.
  - CLI: `python -m pii_app.eval.regulatory`

YAML shape (one list under `categories:`):

```yaml
categories:
  - framework: GDPR
    category: "Art. 9(1) health"
    entities: [HEALTH_DATA, MEDICAL_CONDITION, MEDICATION]
    status: keyword
    task: T94
    note: "English keywords and zero-shot model labels; unmeasured with linkage"
```

Content: one row per table row in spec section 2, statuses from its key:
- D+M becomes `measured` only if every entity has at least `MEASURED_MIN` gold; otherwise
  `detected`.
- D and D-en become `detected`.
- K becomes `keyword`.
- map and NONE become `planned`, with the spec's task ID.
- Rows whose framework is not yet in `policy.FRAMEWORKS` (Malaysia, Thailand, Quebec, US states,
  COPPA, FERPA, BIPA) use the framework IDs Task 3 adds (`PDPA_MALAYSIA`, `PDPA_THAILAND`,
  `QUEBEC_LAW25`, `US_STATE_PRIVACY`, `COPPA`, `BIPA_ILLINOIS`, `FERPA`), all `planned`.

- [ ] **Step 1: Add the T85-T96 entries to the gap plan.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_spec_traceability.py`
  Expected: PASS.

- [ ] **Step 2: Write the failing tests**

```python
# gap T85
def test_the_matrix_has_no_problems():
    assert regulatory.problems(regulatory.load_matrix(), regulatory.emitted_entities(),
                             regulatory.gold_counts()) == []

def test_each_problem_kind_is_reported():
    gdpr = regulatory.Category("GDPR", "x", ("NOPE",), "detected", None, "")
    assert "GDPR x: NOPE is not a policy entity" in regulatory.problems([gdpr], set(), Counter())
    url = regulatory.Category("HIPAA", "URLs", ("PRIVATE_URL",), "detected", None, "")
    assert "HIPAA URLs: PRIVATE_URL has no detector" in regulatory.problems([url], set(), Counter())
    thin = regulatory.Category("GDPR", "y", ("EMAIL",), "measured", None, "")
    assert "GDPR y: EMAIL has 3 gold, measured needs 20" in regulatory.problems(
        [thin], {"EMAIL"}, Counter({"EMAIL": 3}))
    planned = regulatory.Category("GDPR", "z", ("FR_NIR",), "planned", None, "")
    assert "GDPR z: planned needs a task" in regulatory.problems([planned], set(), Counter())

def test_every_policy_framework_and_entity_is_in_the_matrix():
    matrix = regulatory.load_matrix()
    assert set(policy.FRAMEWORKS) <= {c.framework for c in matrix}
    listed = {e for c in matrix for e in c.entities}
    assert set(policy.ENTITY_TRAITS) <= listed
```

- [ ] **Step 3: Run the tests to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_regulatory_coverage.py`
  Expected: FAIL (`No module named 'pii_app.eval.regulatory'`).

- [ ] **Step 4: Implement `regulatory.py` and write `coverage.yaml`.**
  `problems()` returns these exact messages:
  - `"{fw} {category}: {E} is not a policy entity"`: only when the status is not `planned` or
    `out_of_reach`.
  - `"{fw} {category}: {E} has no detector"`: when the status is `detected`, `measured` or
    `keyword`, and E is not in `emitted`.
  - `"{fw} {category}: {E} has {n} gold, measured needs 20"`
  - `"{fw} {category}: {status} needs a task"`: for `planned` and `out_of_reach`.
  - `"{fw} {category}: unknown status {s}"`
  `PRIVATE_URL` is listed under HIPAA URLs as `planned`, task T91. Every entity in
  `policy.ENTITY_TRAITS` appears in at least one row.

- [ ] **Step 5: Run the tests to verify they pass.**
  Run: the Step 3 command. Expected: 3 passed.
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.regulatory | tail -15`
  Expected: a status count line for each framework.

- [ ] **Step 6: Commit**

```bash
git add docs/plans/2026-11-11-requirements-gap-plan.md data/regulatory/coverage.yaml \
  src/pii_app/eval/regulatory.py tests/unit/test_regulatory_coverage.py
git commit -m "Regulatory coverage matrix and its guard: every regulated category has entities and a status, every detected entity a detector, measured means 20 gold (gap T85)"
```

---

### Task 2: Gold for what is unmeasured (T86)

**Files:**
- Modify: `src/pii_app/eval/build_corpus.py`:
  - add `ID_SEED = 20261130`, `id_docs()` and `sensitive_docs()`;
  - call them from `main()` after the existing rules documents and before the model corpus.
- Create: `src/pii_app/eval/sensitive_eval.py`
- Regenerate: `data/gold/rules/corpus/*`, `data/gold/rules/gold.json`, `data/gold/rules/baseline.json`
- Create (generated): `data/gold/sensitive/corpus/*.txt`, `data/gold/sensitive/gold.json`
- Modify: `data/regulatory/coverage.yaml` (statuses that become `measured`)
- Test: `tests/unit/test_build_corpus_ids.py`

**Interfaces:**
- Consumes: the validators in `detectors/identifiers.py` (`ca_sin_valid`, `nhs_valid`,
  `uk_ni_valid`, `de_tax_id_valid`, `au_tfn_valid`, `au_medicare_valid`, `cpf_valid`,
  `nric_valid`, `my_number_valid`, `imei_valid`, `voter_id_valid`, `iban_valid`, `aba_valid`,
  `in_driving_licence_valid`); `evaluate.evaluate(corpus=..., gold_file=...)`;
  `regulatory.gold_counts()`.
- Produces:
  - `id_docs(rng: random.Random) -> list[tuple[str, str, list[tuple[str, str]]]]`: names `id40.txt`
    onward.
  - `sample_valid(rng: random.Random, make: Callable[[random.Random], str],
    check: Callable[[str], bool]) -> str`: draws until `check` passes and the value is not a
    placeholder.
  - `sensitive_docs(seed: int = 20261201) -> list[tuple[str, str, list[tuple[str, str]]]]`
  - `sensitive_eval.main(argv: list[str] | None = None) -> int`: scores the rules on
    `gold/sensitive/corpus`, plus the configured model with `--provider`. It prints precision and
    recall per entity, report only. No gate, nothing written.

Content decisions:
- **Identifier gold:** 20 labelled valid values per entity for CA_SIN, UK_NHS_NUMBER,
  UK_NATIONAL_INSURANCE_NUMBER, TAX_ID (10 DE Steuer-ID, 10 AU TFN), AU_MEDICARE_NUMBER, BR_CPF,
  SG_NRIC, JP_MY_NUMBER, DEVICE_IMEI, IN_VOTER_ID, BANK_ACCOUNT (IBAN), ROUTING_NUMBER (ABA), and
  DRIVERS_LICENSE (10 US with a state format, 10 India).
  - Each document also holds unlabelled look-alikes and labelled bad-checksum values. Neither is
    in gold.
  - Labels use the exact label words each rule accepts (for example "SIN", "NHS number",
    "Steuer-ID", "TFN", "Medicare", "CPF", "NRIC", "My Number", "IMEI", "EPIC", "IBAN",
    "routing number", "driving licence").
- **Sensitive gold:** for each of the 16 `SENSITIVE_TERMS` categories, 20 linked sentences and 20
  unlinked ones, 10 sentences per document.
  - Linked: a person is named with the value, for example "Ravi Shah's diagnosis: asthma.". The
    value goes in gold.
  - Unlinked: the topic is mentioned with no person, for example "The clinic runs an asthma
    awareness week.". It stays out of gold.
  - Values come from new word lists that share nothing with `EVAL_*` or the training pools.

- [ ] **Step 1: Write the failing tests**

```python
# gap T86
def test_new_documents_do_not_shift_the_existing_ones():
    state = build_corpus.rng.getstate()
    build_corpus.id_docs(random.Random(build_corpus.ID_SEED))
    build_corpus.sensitive_docs()
    assert build_corpus.rng.getstate() == state  # docs 00-39 keep their bytes
    model_gold = json.loads((ROOT / "data/gold/model/gold.json").read_text())
    assert {name: sorted(items) for name, _, items in build_corpus.model_docs()} == \
        {name: [list(i) for i in items] for name, items in model_gold.items()}

def test_every_identifier_rule_has_20_gold():
    counts = regulatory.gold_counts()
    for entity in ("CA_SIN", "UK_NHS_NUMBER", "UK_NATIONAL_INSURANCE_NUMBER", "AU_MEDICARE_NUMBER",
                   "BR_CPF", "SG_NRIC", "JP_MY_NUMBER", "DEVICE_IMEI", "IN_VOTER_ID",
                   "ROUTING_NUMBER", "DRIVERS_LICENSE", "TAX_ID"):
        assert counts[entity] >= 20, entity

def test_sensitive_gold_is_linked_only():
    gold = json.loads((ROOT / "data/gold/sensitive/gold.json").read_text())
    assert sum(len(v) for v in gold.values()) == 16 * 20
    bodies = "".join(p.read_text() for p in (ROOT / "data/gold/sensitive/corpus").iterdir())
    for word in EVAL_CONDITIONS + EVAL_MEDICATIONS + EVAL_RELIGIONS:  # own word lists
        assert word not in bodies, word
```

- [ ] **Step 2: Run them to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_build_corpus_ids.py`
  Expected: FAIL. `gold_counts` is short, and `data/gold/sensitive` is missing.

- [ ] **Step 3: Implement the generators and `sensitive_eval.py`.**
  `id_docs` uses its own `random.Random(ID_SEED)`, never the module-level `rng`, so docs 00-39
  keep their bytes.

- [ ] **Step 4: Regenerate the corpora and record the rules baseline.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.build_corpus && git status --short data/`
  Expected: only `data/gold/rules/*` and `data/gold/sensitive/*` changed.
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.evaluate --gates`
  Expected: exit 0. If a new entity's precision or recall is below 1.00, a rule is wrong: stop and
  report. Do not edit the gold to match.
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.evaluate --write`
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.release_gate --check`
  Expected: OK, because nothing fingerprinted changed.

- [ ] **Step 5: Record the sensitive baseline in the coverage notes.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.sensitive_eval`
  Copy each category's precision and recall into its `coverage.yaml` note
  ("rules: P 0.50 R 1.00 on data/gold/sensitive").
  Statuses stay `keyword`. The identifier entities above move to `measured` where all of a row's
  entities have 20 gold.
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_build_corpus_ids.py tests/unit/test_regulatory_coverage.py`
  Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/pii_app/eval/build_corpus.py src/pii_app/eval/sensitive_eval.py data/gold/rules \
  data/gold/sensitive data/regulatory/coverage.yaml tests/unit/test_build_corpus_ids.py
git commit -m "Gold for every identifier rule (20 each) and a linked/unlinked special-category corpus, measured report-only; model and benign corpora unchanged (gap T86)"
```

---

### Task 3: New frameworks in the policy (T95)

**Files:**
- Modify: `src/pii_app/policy/policy.py`:
  - `POLICY_VERSION`, `FRAMEWORKS` and `RULES`;
  - a trait `gender_identity` on `GENDER_IDENTITY`;
  - the DPDP `child` reason text.
- Modify: `src/pii_app/policy/reviews.py`: a `VERSIONS` entry.
- Modify: `src/pii_app/policy/catalog.py`: `PACK_LABELS` and `PACK_REGIONS`.
- Modify: `data/regulatory/coverage.yaml`: rows for these frameworks, from `planned` to their
  entities' real status.
- Test: `tests/unit/test_policy_frameworks_t95.py`

**Interfaces:**
- Produces these framework IDs in `policy.FRAMEWORKS`. Each URL is recorded with `False` (not
  verified):

| ID | Citation URL | Pack label | Region |
|---|---|---|---|
| `PDPA_MALAYSIA` | `https://mylaw.my/legislation/akta-perlindungan-data-peribadi-pindaan-2024` | `PDPA (Malaysia)` | `Malaysia` |
| `PDPA_THAILAND` | `https://www.pimlegal.com/2026/05/18/what-counts-as-sensitive-data-under-thai-law/` | `PDPA (Thailand)` | `Thailand` |
| `QUEBEC_LAW25` | `https://www.legisquebec.gouv.qc.ca/en/document/cs/P-39.1` | `Law 25 (Quebec)` | `Quebec` |
| `US_STATE_PRIVACY` | `https://law.lis.virginia.gov/vacode/title59.1/chapter53/section59.1-575/` | `US state privacy laws` | `US states with comprehensive privacy laws` |
| `COPPA` | `https://www.ecfr.gov/current/title-16/chapter-I/subchapter-C/part-312` | `COPPA` | `United States, children under 13` |
| `BIPA_ILLINOIS` | `https://www.ilga.gov/legislation/ilcs/ilcs3.asp?ActID=3004` | `BIPA (Illinois)` | `Illinois` |

- FERPA is not added here. No entity maps to it until STUDENT_ID (T93), and a framework with no
  data types would show as an empty pack. Its coverage row stays `planned`, task T93.
- `POLICY_VERSION = "starter-multi-jurisdiction/0.4.0"`, with the comment
  `# gap T95: Malaysia, Thailand, Quebec, US states, COPPA, BIPA`.

Rules to add as `(trait, framework, category, reason)`. Every reason ends with `_LINKAGE` unless
noted.

| Trait(s) | Framework | Category | Reason |
|---|---|---|---|
| personal | PDPA_MALAYSIA | personal_data_candidate | s. 4 personal data |
| special_health, special_religion, special_political, criminal, special_biometric | PDPA_MALAYSIA | sensitive_personal_data_candidate | s. 4 sensitive personal data; biometric data was added by the 2024 amendment |
| personal | PDPA_THAILAND | personal_data_candidate | s. 6 |
| special_ethnic, special_political, special_religion, special_sex, criminal, special_health, special_union, special_genetic, special_biometric | PDPA_THAILAND | sensitive_data_candidate | s. 26, which also lists disability, read here as health |
| personal | QUEBEC_LAW25 | personal_information_candidate | s. 2 |
| special_health, special_biometric, special_genetic, special_sex | QUEBEC_LAW25 | sensitive_information_candidate | s. 12: medical, biometric or otherwise intimate by nature; context can make other data sensitive |
| special_ethnic, special_religion, special_health, special_sex, special_genetic, special_biometric, precise_geo, ccpa_spi, child, gender_identity | US_STATE_PRIVACY | sensitive_data_candidate | names Va. Code 59.1-575 as one example and says the lists differ by state (neural data, transgender or nonbinary status in some) |
| child | COPPA | child_under_13_review | the finding shows a minor (under 18); COPPA covers children under 13, so the age needs checking |
| special_biometric | BIPA_ILLINOIS | biometric_identifier_candidate | 740 ILCS 14/10; keyword findings do not show that a biometric identifier was captured |

- DPDP `child` reason: append "The DPDP Rules, 2025 (notified November 2025) bring the
  verifiable-consent duty (Rule 10) into force from May 2027; verify the date."

- [ ] **Step 1: Write the failing tests**

```python
# gap T95
@pytest.mark.parametrize("entity,framework,category", [
    ("HEALTH_DATA", "PDPA_MALAYSIA", "sensitive_personal_data_candidate"),
    ("BIOMETRIC_DATA", "PDPA_MALAYSIA", "sensitive_personal_data_candidate"),
    ("TRADE_UNION_MEMBERSHIP", "PDPA_THAILAND", "sensitive_data_candidate"),
    ("MEDICAL_CONDITION", "QUEBEC_LAW25", "sensitive_information_candidate"),
    ("GENDER_IDENTITY", "US_STATE_PRIVACY", "sensitive_data_candidate"),
    ("PRECISE_GEOLOCATION", "US_STATE_PRIVACY", "sensitive_data_candidate"),
    ("CHILD_AGE", "COPPA", "child_under_13_review"),
    ("BIOMETRIC_DATA", "BIPA_ILLINOIS", "biometric_identifier_candidate"),
])
def test_new_framework_mappings(entity, framework, category):
    assert (framework, category) in {(m.framework, m.category) for m in policy.classify(entity)[1]}

def test_no_claim_beyond_the_lists():
    def categories(entity, framework):
        return {m.category for m in policy.classify(entity)[1] if m.framework == framework}
    # trade union membership is not in Malaysia's s. 4 list: personal data only
    assert categories("TRADE_UNION_MEMBERSHIP", "PDPA_MALAYSIA") == {"personal_data_candidate"}
    # an identifier is never sensitive under the new frameworks
    for framework in ("PDPA_MALAYSIA", "PDPA_THAILAND", "QUEBEC_LAW25", "US_STATE_PRIVACY"):
        assert categories("UK_NHS_NUMBER", framework) <= {"personal_data_candidate",
                                                         "personal_information_candidate"}

def test_packs_exist_for_the_new_frameworks():
    ids = {p["id"] for p in catalog.build_catalog()["packs"]}
    assert {"PDPA_MALAYSIA", "PDPA_THAILAND", "QUEBEC_LAW25", "US_STATE_PRIVACY", "COPPA",
            "BIPA_ILLINOIS"} <= ids
```

- [ ] **Step 2: Run them to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_policy_frameworks_t95.py`
  Expected: FAIL (unknown frameworks).

- [ ] **Step 3: Add the frameworks, rules, trait, reason text, catalog labels and regions.**

- [ ] **Step 4: Lock the version.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_policy_reviews.py`
  Expected: FAIL, naming the content SHA-256. Add `"starter-multi-jurisdiction/0.4.0": "<that
  sha>"` to `reviews.VERSIONS`, with the comment `# gap T95`. Re-run: PASS.

- [ ] **Step 5: Update the coverage rows and run the policy and catalog tests.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_policy_frameworks_t95.py tests/unit/test_catalog.py tests/unit/test_policy_reviews.py tests/unit/test_regulatory_coverage.py && (cd web && npm test -- --run)`
  Expected: PASS. If a web test pins the pack count, update its number only.

- [ ] **Step 6: Commit**

```bash
git add src/pii_app/policy/policy.py src/pii_app/policy/reviews.py src/pii_app/policy/catalog.py \
  data/regulatory/coverage.yaml tests/unit/test_policy_frameworks_t95.py
git commit -m "Policy 0.4.0: Malaysia and Thailand PDPA, Quebec Law 25, US state laws, COPPA and BIPA as candidate mappings with packs; DPDP child note names the Rules 2025 (gap T95)"
```

---

### Task 4: Country ID rules as data packs (the spec's idea B, with no behaviour change)

**Files:**
- Create: `src/pii_app/detectors/packs/in.yaml`, `uk.yaml`, `de.yaml`, `ca.yaml`, `au.yaml`,
  `br.yaml`, `sg.yaml`, `jp.yaml`, `us.yaml`, `intl.yaml` (IBAN, IMEI)
- Create: `src/pii_app/detectors/packs/README.md`: the YAML fields, and how to add a country.
- Modify: `src/pii_app/detectors/identifiers.py`:
  - replace the `ID_RULES` literal with `ID_RULES = load_packs()`;
  - add `CHECKS`, `SCRIPT_EDGES`, `PACK_ORDER`, `PackError` and `load_packs`.
- Modify: `pyproject.toml`: add `[tool.setuptools.package-data] "pii_app.detectors" = ["packs/*.yaml"]`.
- Modify: `src/pii_app/eval/release_gate.py`: add `"src/pii_app/detectors/packs/*.yaml"` to
  `FINGERPRINTED`.
- Create (fixture, before the refactor): `tests/unit/fixtures/id_rules_t85.json`
- Test: `tests/unit/test_id_packs.py`

**Interfaces:**
- Produces:
  - `CHECKS: dict[str, Callable[[str], bool]]`: every existing validator by short name
    (`"aadhaar"`, `"pan"`, `"nhs"`, `"uk_ni"`, `"iban"`, `"aba"`, `"de_tax_id"`, `"ca_sin"`,
    `"au_medicare"`, `"au_tfn"`, `"cpf"`, `"nric"`, `"my_number"`, `"imei"`, `"voter_id"`,
    `"in_driving_licence"`, `"gstin"`, `"in_vehicle_registration"`, `"not_placeholder"`,
    `"any"`). Tasks 5 and 6 add theirs here.
  - `SCRIPT_EDGES: dict[str, str | None] = {"devanagari": "ऀ-ॿ", "thai": None}`. None
    means no edge check, because Thai writes words without spaces.
  - `PACK_ORDER: tuple[str, ...]`: the order the packs load in. Within a pack, rules keep file
    order.
  - `class PackError(ValueError)`
  - `load_packs(directory: Path = PACKS_DIR) -> list[IdRule]`: raises `PackError("<file>: <what>")`
    on an unknown key, an unknown check, a regex that does not compile, a missing field, or a pack
    file absent from `PACK_ORDER`.
  - The pack rule fields are: `entity`, `pattern`, `labels` (a list of regexes joined with `|`),
    `script_labels` (a mapping from script name to phrases, built as `_hi` builds them today, with
    that script's edges), `check`, `has_checksum` (default true) and `standalone` (default false).
    `_hi` becomes `script_label(script: str, *phrases: str) -> str`.

- [ ] **Step 1: Freeze today's rules as a fixture.**
  Write a one-off script in the scratchpad. It dumps `[{entity, pattern, label,
  validate.__name__, has_checksum, standalone}]` from the current `ID_RULES`, in order, to
  `tests/unit/fixtures/id_rules_t85.json`. The UPI rule's `lambda value: True` is recorded as
  `"_any_value"`, the name the `"any"` check takes in `CHECKS`. Every other validator keeps its
  own name.

- [ ] **Step 2: Write the failing tests**

```python
# spec idea B (gap T85 slice): packs reproduce the rules exactly
def test_packs_reproduce_the_frozen_rules():
    frozen = json.loads((FIXTURES / "id_rules_t85.json").read_text())
    loaded = [{"entity": r.entity, "pattern": r.pattern, "label": r.label,
               "validate": r.validate.__name__, "has_checksum": r.has_checksum,
               "standalone": r.standalone} for r in identifiers.load_packs()]
    key = lambda r: (r["entity"], r["pattern"])
    assert sorted(loaded, key=key) == sorted(frozen, key=key)
    for entity in {r["entity"] for r in frozen}:  # same order within an entity
        assert [r for r in loaded if r["entity"] == entity] == \
               [r for r in frozen if r["entity"] == entity]

@pytest.mark.parametrize("body,message", [
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: nope}]", "unknown check nope"),
    ("rules: [{entity: X, pattern: '(', labels: [b], check: any}]", "pattern does not compile"),
    ("rules: [{entity: X, labels: [b], check: any}]", "missing pattern"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, colour: red}]", "unknown key colour"),
])
def test_a_broken_pack_fails_loudly(tmp_path, monkeypatch, body, message):
    (tmp_path / "zz.yaml").write_text(body)
    monkeypatch.setattr(identifiers, "PACK_ORDER", ("zz",))
    with pytest.raises(identifiers.PackError, match=f"zz.yaml: .*{message}"):
        identifiers.load_packs(tmp_path)

def test_packs_ship_in_the_wheel(tmp_path):
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(tmp_path), "."],
                   check=True, capture_output=True)
    names = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist()
    assert "pii_app/detectors/packs/in.yaml" in names
```

  Mark the wheel test `@pytest.mark.slow` if the suite has that marker. Otherwise keep it, since it
  runs in a few seconds.

- [ ] **Step 3: Run them to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_id_packs.py`
  Expected: FAIL (`load_packs` is not defined).

- [ ] **Step 4: Write the packs, `CHECKS`, `script_label`, `load_packs` and the package data.**
  Copy each rule's pattern and label into its pack unchanged. Hindi phrases go under
  `script_labels: {devanagari: [...]}`.

- [ ] **Step 5: Prove nothing changed.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_id_packs.py tests/unit && PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.evaluate --gates`
  Expected: all pass. Rules metrics are identical to `data/gold/rules/baseline.json`
  (`git diff --stat` shows no change after `evaluate --write`).

- [ ] **Step 6: Commit** (`FINGERPRINTED` changed, so `--check` fails until Task 7 re-records)

```bash
git add src/pii_app/detectors/packs src/pii_app/detectors/identifiers.py pyproject.toml \
  src/pii_app/eval/release_gate.py tests/unit/fixtures/id_rules_t85.json tests/unit/test_id_packs.py
git commit -m "Country ID rules move to YAML packs with a fixed check registry; output unchanged, packs fingerprinted and shipped in the wheel (gap T85 slice, spec idea B)"
```

---

### Task 5: Canada (T87)

**Files:**
- Modify: `src/pii_app/detectors/packs/ca.yaml`: SIN French labels, and the health card rules.
- Modify: `src/pii_app/detectors/identifiers.py`:
  - `ohip_valid`, `ramq_valid`, `bc_phn_valid`, `CA_DL_FORMATS` and `ca_dl_provinces`;
  - `CHECKS` entries `"ohip"`, `"ramq"`, `"bc_phn"`.
- Modify: `src/pii_app/detectors/detect.py`:
  - `RuleDetector.name = "rules/0.5.0"`, with the comment `# gap T87: Canada; gap T89`;
  - French alternatives in `LABELED_IDS` for passport, driving licence, bank account and account;
  - `_DL_LABEL` adds `permis\s+de\s+conduire`;
  - the licence loop also accepts `ca_dl_provinces(...)`, with validation
    `"label_and_ca_province_format"` when only a province matches.
- Modify: `src/pii_app/policy/policy.py`: `"CA_HEALTH_CARD": {"personal", "gov_id"}`, bumping the
  policy to `0.4.1` with a new `VERSIONS` entry (as in Task 3, Step 4).
- Modify: `src/pii_app/policy/catalog.py`. `DATA_TYPES` must equal `ENTITY_TRAITS` (a test), so
  add `"CA_HEALTH_CARD": ("pi", "Canadian health card number", "A provincial health card number
  (Ontario, Quebec, British Columbia or Alberta).", "XXXX XXX XXX")`.
- Modify: `src/pii_app/eval/build_corpus.py` `id_docs`: 20 gold each for CA_HEALTH_CARD (5 per
  province) and for French-labelled CA_SIN. Then regenerate the corpus and the rules baseline as in
  Task 2, Step 4.
- Modify: `data/regulatory/coverage.yaml`: the Canada rows.
- Test: `tests/unit/test_canada_ids.py`

**Interfaces:**
- Consumes: `CHECKS`, the pack schema and `load_packs` (Task 4).
- Produces:
  - `ohip_valid(value: str) -> bool`: 10 digits, Luhn over all 10, not a placeholder. An optional
    trailing 2-letter version code is matched by the pattern and ignored by the check.
  - `ramq_valid(value: str) -> bool`: `[A-Z]{4}\d{8}` after removing spaces. Digits 3-4 are a month
    in 01-12 or 51-62, and digits 5-6 a day in 01-31.
  - `bc_phn_valid(value: str) -> bool`: 10 digits, first digit 9. The weights `[2,4,8,5,10,9,7,3]`
    apply to digits 2-9; the check is `11 - (sum % 11)`, which must equal digit 10, and a check of
    10 or 11 is invalid.
  - `CA_DL_FORMATS = {"ON": r"[A-Z]\d{4}-?\d{5}-?\d{5}", "QC": r"[A-Z]\d{12}", "BC": r"\d{7}",
    "AB": r"\d{6}-?\d{3}|\d{5,9}"}`
  - `ca_dl_provinces(value: str) -> list[str]`

Pack rules (`ca.yaml`):

| entity | pattern | labels | check | has_checksum | standalone |
|---|---|---|---|---|---|
| CA_SIN | (unchanged) | existing + `\bNAS\b`, `num[ée]ro\s+d['’]assurance\s+sociale`, `assurance\s+sociale` | ca_sin | yes | no |
| CA_HEALTH_CARD | `_NUM` of `\d{4}[ -]?\d{3}[ -]?\d{3}(?:[ -]?[A-Z]{2})?` | `\bOHIP\b`, `health\s+(?:card|number)`, `carte\s+sant[ée]` | ohip | yes | no |
| CA_HEALTH_CARD | `(?<![A-Za-z0-9])[A-Z]{4} ?\d{4} ?\d{4}(?![A-Za-z0-9])` | `\bRAMQ\b`, `assurance[\s-]maladie`, `health\s+card` | ramq | no | no |
| CA_HEALTH_CARD | `_NUM` of `9\d{3} ?\d{3} ?\d{3}` | `\bPHN\b`, `personal\s+health\s+number`, `care\s?card`, `BC\s+Services\s+Card` | bc_phn | yes | no |
| CA_HEALTH_CARD | `_NUM` of `\d{5}-?\d{4}` | `\bAHCIP\b`, `Alberta\s+health`, `health\s+care\s+number` | not_placeholder | no | no |

- [ ] **Step 1: Write the failing tests** (values made valid by construction, inside the test)

```python
# gap T87
@pytest.mark.parametrize("text,entity", [
    ("NAS : 046 454 286", "CA_SIN"),
    ("Numéro d’assurance sociale 046-454-286", "CA_SIN"),
    ("numero d'assurance sociale: 046454286", "CA_SIN"),
    ("OHIP 1286 544 361 AB", "CA_HEALTH_CARD"),
    ("Carte santé : 1286544361", "CA_HEALTH_CARD"),
    ("RAMQ TREM 8503 1512", "CA_HEALTH_CARD"),
    ("PHN 9123 456 789", "CA_HEALTH_CARD"),  # build a bc_phn-valid value in the test
    ("Permis de conduire : A1234-56789-01234", "DRIVERS_LICENSE"),
    ("Passeport : AB123456", "PASSPORT"),
])
def test_canadian_identifiers(text, entity):
    assert entity in {d.entity for d in RuleDetector().detect(seg(text))}

def test_a_health_card_number_is_not_health_data():
    traits = policy.ENTITY_TRAITS["CA_HEALTH_CARD"]
    assert "gov_id" in traits and not any(t.startswith("special_") for t in traits)

def test_the_label_decides_between_countries():  # Review Focus 2
    found = {d.entity for d in RuleDetector().detect(seg("SIN 046 454 286"))}
    assert found == {"CA_SIN"}  # not ROUTING_NUMBER, not TAX_ID (TFN)

def test_placeholders_go_to_review_or_nowhere():  # Review Focus 5
    labelled = RuleDetector().detect(seg("OHIP 0000 000 000"))
    assert {d.validation for d in labelled if d.entity == "CA_HEALTH_CARD"} <= {
        "validation_failed_review_possible_placeholder_or_ocr"}
    assert not [d for d in RuleDetector().detect(seg("ref 1286544361")) if d.entity == "CA_HEALTH_CARD"]
```

  Replace each sample value with one the test computes to pass its check, using a helper in the
  test file. The values above show the shapes only.

- [ ] **Step 2: Run them to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_canada_ids.py`
  Expected: FAIL.

- [ ] **Step 3: Implement the checks, pack rules, labels, licence formats, policy entity and
  catalog name.**

- [ ] **Step 4: Run the tests, the unit suite and the rules gates.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit && PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.evaluate --gates`
  Expected: PASS. CA_HEALTH_CARD and CA_SIN have 20 gold each, and their coverage rows read
  `measured`.

- [ ] **Step 5: Commit**

```bash
git add src/pii_app/detectors src/pii_app/policy src/pii_app/eval/build_corpus.py data/gold/rules \
  data/regulatory/coverage.yaml tests/unit/test_canada_ids.py
git commit -m "Canada: SIN in French, Ontario, Quebec, BC and Alberta health card numbers, provincial licence formats, French labels; health card is an identifier, not health data (gap T87)"
```

---

### Task 6: Malaysia and Thailand (T89)

**Files:**
- Create: `src/pii_app/detectors/packs/my.yaml` and `th.yaml`. Add both to `PACK_ORDER`.
- Modify: `src/pii_app/detectors/identifiers.py`:
  - `mykad_valid`, `MY_PLACE_OF_BIRTH` and `th_id_valid`;
  - `CHECKS` entries `"mykad"` and `"th_id"`.
- Modify: `src/pii_app/detectors/detect.py`: `LABELED_IDS` passport label adds `pasport` and
  `หนังสือเดินทาง`. The detector name stays `rules/0.5.0` (unreleased, same as Task 5).
- Modify: `src/pii_app/policy/policy.py`: `"MY_NRIC": {"personal", "gov_id"}` and
  `"TH_NATIONAL_ID": {"personal", "gov_id"}`. Policy `0.4.2`, with its `VERSIONS` entry.
- Modify: `src/pii_app/policy/catalog.py` `DATA_TYPES`:
  - `"MY_NRIC": ("pi", "MyKad number", "Malaysian identity card (MyKad) number.", "XXXXXX-XX-XXXX")`
  - `"TH_NATIONAL_ID": ("pi", "Thai national ID", "Thai national identification number.",
    "X-XXXX-XXXXX-XX-X")`
- Modify: `src/pii_app/eval/build_corpus.py` `id_docs`: 20 gold each, half with English labels
  and half with Malay or Thai. Then regenerate.
- Modify: `data/regulatory/coverage.yaml`: the Malaysia and Thailand ID rows.
- Test: `tests/unit/test_my_th_ids.py`

**Interfaces:**
- Consumes: Task 4's pack schema, with `script_labels: {thai: [...]}` (no edges).
- Produces:
  - `MY_PLACE_OF_BIRTH: frozenset[int]`: `1-16`, `21-59`, `60-68`, `71`, `72`, `74-79`, `82-93`,
    `98`, `99`.
  - `mykad_valid(value: str) -> bool`: 12 digits after removing hyphens; YYMMDD is a real calendar
    date in some century; digits 7-8 are in `MY_PLACE_OF_BIRTH`; not a placeholder.
  - `th_id_valid(value: str) -> bool`: 13 digits, first digit 1-8;
    `check = (11 - sum(d[i] * (13 - i) for i in range(12)) % 11) % 10`, which must equal `d[12]`;
    not a placeholder.

Pack rules:
- **MY_NRIC:**
  - pattern: `_NUM` of `\d{6}-?\d{2}-?\d{4}`
  - labels: `\bMyKad\b`, `\bNRIC\b`, `\bI/?C\s*(?:No|Number)?\b`, `No\.?\s*K/?P`,
    `kad\s+pengenalan`, `nombor\s+kad\s+pengenalan`
  - check: mykad; `has_checksum: false`; `standalone: false`. A date plus place code passes about 1
    time in 40 by chance, which is over the spec's 1-in-1,000 limit, so the label is required,
    hyphens or not.
- **TH_NATIONAL_ID, rule 1 (dashed, standalone):**
  - pattern: `(?<![\d-])\d-\d{4}-\d{5}-\d{2}-\d(?![\d-])`
  - labels: as rule 2; check: th_id; `standalone: true`
- **TH_NATIONAL_ID, rule 2 (plain 13 digits, label required):**
  - pattern: `_NUM` of `\d{13}`
  - labels: `Thai\s+(?:national\s+)?ID`, `citizen\s+ID`, `national\s+ID`
  - `script_labels.thai`: `เลขประจำตัวประชาชน`, `บัตรประจำตัวประชาชน`, `เลขบัตรประชาชน`
  - check: th_id; `standalone: false`
  - This rule must claim its span, so the generic `GOVERNMENT_ID` labelled-token rule never also
    reports it. The existing `claimed` logic does this; the test checks it.

- [ ] **Step 1: Write the failing tests** (valid values built in the test file)

```python
# gap T89
@pytest.mark.parametrize("text,entity", [
    ("IC No: 850315-14-5678", "MY_NRIC"),
    ("Nombor kad pengenalan 850315145678", "MY_NRIC"),
    ("Thai ID 1-2345-67890-12-1", "TH_NATIONAL_ID"),
    ("ref 1-2345-67890-12-1 attached", "TH_NATIONAL_ID"),  # dashed: standalone
    ("เลขประจำตัวประชาชน 1234567890121", "TH_NATIONAL_ID"),
    ("เลขประจำตัวประชาชน1234567890121", "TH_NATIONAL_ID"),  # Review Focus 1: no space
    ("Pasport: A12345678", "PASSPORT"),
])
def test_my_th_identifiers(text, entity):
    assert entity in {d.entity for d in RuleDetector().detect(seg(text))}

def test_unlabelled_plain_numbers_are_not_reported():
    found = {d.entity for d in RuleDetector().detect(seg("order 850315145678 and 1234567890121"))}
    assert not found & {"MY_NRIC", "TH_NATIONAL_ID"}

def test_a_thai_id_is_not_also_a_generic_government_id():
    found = [d.entity for d in RuleDetector().detect(seg("national ID 1234567890121"))]
    assert found.count("TH_NATIONAL_ID") == 1 and "GOVERNMENT_ID" not in found

def test_the_label_decides_between_12_digit_ids():  # Review Focus 2
    found = {d.entity for d in RuleDetector().detect(seg("MyKad 850315145678"))}
    assert "MY_NRIC" in found and not found & {"IN_AADHAAR", "JP_MY_NUMBER"}

@pytest.mark.parametrize("value", ["000000-00-0000", "1-1111-11111-11-1", "851332-14-5678",
                                   "850315-00-5678"])
def test_placeholders_and_impossible_values_are_not_valid(value):  # Review Focus 5
    assert not (identifiers.mykad_valid(value) or identifiers.th_id_valid(value))
```

  The sample digits show the shapes. Compute each to pass (or, for the last test, fail) its check
  inside the test file.

- [ ] **Step 2: Run them to verify they fail.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit/test_my_th_ids.py`
  Expected: FAIL.

- [ ] **Step 3: Implement the checks, packs, labels, policy entities and catalog names. Regenerate
  the gold and the rules baseline.**

- [ ] **Step 4: Run the unit suite and the rules gates.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q tests/unit && PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.evaluate --gates`
  Expected: PASS, and both coverage rows read `measured`.

- [ ] **Step 5: Commit**

```bash
git add src/pii_app/detectors src/pii_app/policy src/pii_app/eval/build_corpus.py data/gold/rules \
  data/regulatory/coverage.yaml tests/unit/test_my_th_ids.py
git commit -m "Malaysia MyKad (date and place-of-birth code, label required) and Thai national ID (mod 11; dashed form standalone), Malay and Thai labels (gap T89)"
```

---

### Task 7: Release gate, docs and the full check

**Files:**
- Modify: `data/gold/model/results/release.json` (re-recorded)
- Modify: `CLAUDE.md`, the Detection core list:
  - `detectors/packs/` (country ID rules as YAML, checks in `identifiers.CHECKS`);
  - `eval/regulatory.py` (`python -m pii_app.eval.regulatory`);
  - `eval/sensitive_eval.py`.
- Modify: `docs/plans/2026-11-11-requirements-gap-plan.md`: T85, T86, T87, T89 and T95 become
  `[x]`, each with what was checked.
- Modify: `docs/plans/2026-11-30-regulatory-coverage-plan.md`: status line "slice 1 built",
  including the A2 finding for MyKad (label required).

- [ ] **Step 1: Run the full suite, lint and types.**
  Run: `PYTHONPATH=$PWD/src .venv/bin/python -m pytest -q && ruff check . && mypy && (cd web && npm test -- --run)`
  Expected: all pass; coverage 85% or more.

- [ ] **Step 2: Run the release gate with the model** (env sourced quietly; never print it)
  Run: `set -a; . ~/.privacy-scan-local/env.sh >/dev/null 2>&1; set +a; PII_NER_PROVIDER=gliner2 PYTHONPATH=$PWD/src scripts/release-gate`
  Expected: pass. Recall, precision, benign false positives and family gap are no worse than the
  current release.json. A new benign false positive from a new rule is a bug in that rule: fix
  the rule, never the corpus. Then
  `PYTHONPATH=$PWD/src .venv/bin/python -m pii_app.eval.release_gate --check` prints OK.

- [ ] **Step 3: Update the docs and commit.**

```bash
git add data/gold/model/results/release.json CLAUDE.md docs/plans/2026-11-11-requirements-gap-plan.md \
  docs/plans/2026-11-30-regulatory-coverage-plan.md
git commit -m "Release gate re-run for regulatory coverage slice 1 (rules 0.5.0, policy 0.4.2, packs fingerprinted); docs (gap T85-T87, T89, T95)"
```

- [ ] **Step 4: Scan the test databases** (pg-test, mysql-test) after the Docker image is rebuilt,
  if the user asks. This changes nothing in the repository. It confirms in the real app that
  Canada, Malaysia and Thailand values in a table are found once the user adds such rows.
