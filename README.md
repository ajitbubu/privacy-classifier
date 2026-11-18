# Privacy Classifier

Local-first document PII discovery and candidate regulatory classification.

- Default model backend: **GLiNER2 PII** (`fastino/gliner2-privacy-filter-PII-multi`, Apache 2.0, self-hosted)
- Alternative backend: **OpenAI Privacy Filter** (`openai/privacy-filter`, Apache 2.0, self-hosted — no OpenAI API key, no paid service)
- Switchable by environment variables — extraction, OCR, policy rules, API, and CLI do not change
- Both models together: `PII_NER_PROVIDER=openai_privacy_filter+gliner2`
- Deterministic rule recognizers and a sensitive-category keyword detector stay active alongside any model

This is a discovery aid, not a compliance certification, anonymization service,
or safe-to-share guarantee. Raw detected values are never included in results.

## Layout

```
src/pii_app/
  schema.py      data contracts (segments, detections, findings, results)
  extract.py     TXT / PDF / DOCX / CSV / XLSX / image extraction + OCR fallback
  ocr.py         OCR engines: Tesseract (default), PaddleOCR (optional)
  detect.py      rule detector + OpenAI Privacy Filter + GLiNER2 adapters
  identifiers.py country ID rules (format + checksum + nearby label)
  sensitive.py   special/sensitive-category keyword detector
  settings.py    environment-based configuration
  providers.py   provider factory (the single model-selection point)
  policy.py      entity -> candidate multi-jurisdiction mappings + internal labels
  pipeline.py    orchestration, span validation, provenance
  api.py         authenticated local REST API (FastAPI)
  cli.py         command-line scanner
tests/
  test_pipeline.py            unit/regression tests (no model needed)
  test_coverage.py            ID, keyword, GLiNER2-label and policy tests
  test_model_integration.py   real-checkpoint tests (run after provisioning)
```

## Install

Python 3.11–3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"          # rules-only mode (no model)
python -m pip install -e ".[dev,gliner2]"  # + GLiNER2 PII (default)
python -m pip install -e ".[dev,gliner2]"  # + GLiNER2 (alternative)

pytest
ruff check .
```

Reproducible install from the committed lockfile (`uv.lock`, exact versions + hashes):

```bash
uv sync --locked --extra dev                 # rules-only mode (no model)
uv sync --locked --extra dev --extra opf     # + OpenAI Privacy Filter
uv lock                                      # after changing pyproject.toml dependencies
```

OCR requires the system Tesseract binary. Debian/Ubuntu:

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-eng
```

### Optional: PaddleOCR (English + Hindi)

Measured in `bench/ocr/` on synthetic English/Hindi/mixed pages: character
error rate 0.03 vs 0.34 for Tesseract `eng` and 0.07 for Tesseract `hin+eng`,
at roughly 10 s/page on CPU (Tesseract: under 1 s). Uses the PP-OCRv5 server
detector and the Devanagari recognizer, which also reads English.

```bash
python -m pip install -e ".[paddle]"

# Provision once (downloads ~225 MB into models/ocr/official_models/)
PADDLE_PDX_CACHE_HOME="$PWD/models/ocr" python -c "from paddleocr import PaddleOCR; \
  PaddleOCR(lang='hi', use_doc_orientation_classify=False, use_doc_unwarping=False, \
  use_textline_orientation=False)"

# Scan with it (loads only from the directory; never downloads)
export PII_OCR_ENGINE=paddle
export PII_OCR_MODEL_PATH="$PWD/models/ocr/official_models"
```

A missing or broken model directory fails at startup (`ocr_model_missing`);
there is no fallback to Tesseract. Unlike Tesseract (30 s), PaddleOCR has no
per-page timeout. With either engine, Devanagari digits in OCR output
(०-९) are converted to 0-9 so ID rules and fingerprints see one form.

## Provision the model (once, offline from scanning)

Download the checkpoint into `models/` (git-ignored). Pin an exact revision —
do not track a moving `main` branch.

```bash
# GLiNER2 PII (default)
huggingface-cli download fastino/gliner2-privacy-filter-PII-multi \
  --local-dir models/gliner2-pii

# OpenAI Privacy Filter (alternative; pip extra `opf`)
huggingface-cli download openai/privacy-filter \
  --local-dir models/openai-privacy-filter
```

Record the revision hash you downloaded in `models/MODELS.md` (create it).

The OPF adapter needs `config.json`, `model.safetensors`, the tokenizer files and
`viterbi_calibration.json` from the top level of the repo; it fails to load
without the calibration file. `onnx/` and `original/` are not used and can be
skipped (`--exclude "onnx/*" "original/*"`).

### Checksum manifest (recommended)

After provisioning, record the SHA-256 of every file in the model directory, and
keep that file somewhere the model's own storage cannot change (a config
repository, a read-only mount):

```bash
privacy-scan model manifest --path models/openai-privacy-filter --out /etc/pii/opf-manifest.json
export PII_MODEL_MANIFEST=/etc/pii/opf-manifest.json
```

With `PII_MODEL_MANIFEST` set, the API, the worker and the CLI check the directory
before loading the model. A changed, missing or added file stops startup with
`model_files_differ_from_manifest`; nothing is loaded and nothing falls back to
rules. `privacy-scan model verify --path DIR --manifest FILE` lists which files
differ (exit code 1). Unset, the directory is not checked. For the combined
provider use `PII_OPF_MODEL_MANIFEST` and `PII_GLINER2_MODEL_MANIFEST`. The check
reads the whole directory on each start (a few seconds for a multi-gigabyte model).

## Run

### CLI

```bash
# Rules-only development mode (explicit, never a silent fallback)
PII_NER_PROVIDER=none privacy-scan example.txt --no-ocr

# With the default model (offline, local assets only)
export PII_NER_PROVIDER=gliner2
export PII_MODEL_PATH="$PWD/models/gliner2-pii"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
privacy-scan example.txt --no-ocr
```

### API

```bash
export PII_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export PII_NER_PROVIDER=gliner2
export PII_MODEL_PATH="$PWD/models/gliner2-pii"

uvicorn pii_app.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

Interactive docs: http://127.0.0.1:8000/docs

```bash
curl -X POST http://127.0.0.1:8000/v1/scans \
  -H "X-API-Key: YOUR_API_KEY" \
  -F "file=@example.txt"
```

#### Named keys and roles

`PII_API_KEYS_FILE` replaces the single `PII_API_KEY` with one key per person, so
approvals and suppressions record who made them. The file is a JSON object from
the SHA-256 (hex) of each key to the person:

```json
{
  "<sha256 of Asha's key>": {"actor": "asha", "role": "admin"},
  "<sha256 of Ravi's key>": {"actor": "ravi", "role": "reviewer"}
}
```

| Role | May |
|---|---|
| `viewer` | read scans, results, previews, reports and redacted copies |
| `reviewer` | also upload and run scans (and discard a draft upload), decide, approve, suppress |
| `admin` | also data-subject lookup, custom data types, saved policies, deleting a scan's files |

A file of plain names (`{"<sha256>": "priya"}`, no roles anywhere) works as it did
before roles existed: every key may do everything. A file that uses roles must give
one to every key, or the API refuses to start (`api_keys_role_missing`): a forgotten
role never means "may do everything". A role belongs to the person: two keys of
one person must agree. The API reads the file at startup.

A browser session belongs to the key it was signed in with: replacing a person's
key (and restarting the API) ends their sessions. Wrong keys at sign-in are
limited to 10 a minute per client address and 100 a minute in all; past either,
sign-in answers `429` until the minute has passed. The client address comes from
uvicorn: it takes `X-Forwarded-For` only from the addresses in `--forwarded-allow-ips`
(default `127.0.0.1`, the local UI proxy, which replaces any value the browser sent).
Behind another proxy, start the API with `--forwarded-allow-ips <that proxy's address>`
and have the proxy append the client's address (nginx: `$proxy_add_x_forwarded_for`);
otherwise every caller has the proxy's address and the first limit applies to everyone
together. Never set it to `*` when clients can reach the API directly. Behind a proxy that ends TLS,
set `PII_SESSION_COOKIE_SECURE=1` so the session cookie is still marked Secure. A call outside
the caller's role gets `403 role_required`. In the UI, actions outside a person's
role are shown switched off, with a line saying which role they need.

## Switching model providers

| Variable | Values |
|---|---|
| `PII_NER_PROVIDER` | `gliner2` (default), `openai_privacy_filter`, `openai_privacy_filter+gliner2`, `none` |
| `PII_MODEL_PATH` | Absolute path to the local model directory (required for a single model) |
| `PII_GLINER2_LABELS_PATH` | Optional YAML: GLiNER2 labels, the entity each becomes, and per-label score cut-offs (`threshold`, `review_threshold`) and context keywords (`context_positive`, `context_negative`); format in `src/pii_app/model_labels.py`. Unset: the built-in labels (0.40 / review 0.25 for restricted types, 0.55 / 0.35 for the rest; not calibrated) |
| `PII_OPF_MODEL_PATH`, `PII_GLINER2_MODEL_PATH` | Model directories for the combined provider (both required) |
| `PII_OPF_MODEL_REVISION`, `PII_GLINER2_MODEL_REVISION` | Pinned revisions for the combined provider; recorded as `<opf>+<gliner2>@<rev>+<rev>` |
| `PII_MODEL_REVISION` | Pinned checkpoint revision; recorded in each result's `model_reference` as `<detector>@<revision>` (`@unpinned` if unset). Not verified against the files on disk. |
| `PII_DEVICE` | `cpu` (default) or `cuda` |
| `PII_OCR` | `on` (default) / `off` |
| `PII_FORCE_PDF_OCR` | `on` / `off` (default) |
| `PII_OCR_LANG` | Tesseract language, default `eng` (e.g. `eng+hin`; the container image ships both). OCR accuracy on Hindi is not measured. |
| `PII_OCR_ENGINE` | `tesseract` (default) / `paddle` |
| `PII_OCR_MODEL_PATH` | Local PaddleOCR model directory (required for `paddle`) |

Switching is a restart, not a code change:

```bash
# Switch to GLiNER2 later
export PII_NER_PROVIDER=gliner2
export PII_MODEL_PATH="$PWD/models/gliner2-pii"
# restart the API / rerun the CLI
```

Switchable does not mean equivalent accuracy or coverage. Run the same
evaluation suite (planned; see HANDOVER.md backlog) before promoting a
different provider.

## Security boundaries

- Local/private deployment only; this API is not internet-safe.
- Multipart parsing can occur before endpoint authentication and size checks;
  production must enforce auth and body limits at an ingress layer.
- A thread is not a parser sandbox; untrusted production files belong in
  isolated, resource-limited workers.
- Never commit `models/`, uploads, scan outputs, or real documents.
- See `CLAUDE.md` for the full rule set applied to development.
