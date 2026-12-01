# Privacy Classifier

Local-first document PII discovery and candidate regulatory classification.

- Model: **GLiNER2 PII** (`fastino/gliner2-privacy-filter-PII-multi`, Apache 2.0, self-hosted: no API key, no paid service, nothing sent out)
- Switchable by environment variables — extraction, OCR, policy rules, API, and CLI do not change
- Deterministic rule recognizers and a sensitive-category keyword detector stay active alongside any model

This is a discovery aid, not a compliance certification, anonymization service,
or safe-to-share guarantee. Raw detected values are never included in results.

## Layout

```
src/pii_app/
  schema.py      data contracts (segments, detections, findings, results)
  settings.py    environment-based configuration
  providers.py   provider factory (the single model-selection point)
  pipeline.py    orchestration, span validation, provenance
  cli.py         command-line scanner and `privacy-scan` commands
  worker.py      upload scan worker (`python -m pii_app.worker`)
  extract/       TXT / PDF / DOCX / PPTX / RTF / HTML / CSV / XLSX / XLS / JSON / EML / image extraction, OCR,
                 mainframe records, the isolated parsing child
  detectors/     rules, country IDs, special categories, dictionary, GLiNER2 adapter,
                 model labels and manifest, merge step
  resolution/    review-band resolution and the local verifier
  policy/        entity -> candidate mappings and internal labels, catalog, retention rules, policy file
  audit/         normalization, fingerprints and API keys, data-subject lookup
  transform/     redaction styles and writers, preview, results, folder redaction, transformed SQL copies
  api/           authenticated REST API (FastAPI; `pii_app.api:app`)
  store/         store, encrypted storage, migrations, upload retention
  jobs/          scheduled scanning: jobs, scheduler, watch, diff, discovery, reports, alerts
  connectors/    folder, SQL (SQLite, PostgreSQL, MySQL, MariaDB, Oracle, SQL Server, SAP HANA), DB2 for i, MongoDB, S3, SFTP, SharePoint (Online and Server), OneDrive, Microsoft 365 Mail, Salesforce, HubSpot, Outreach, Slack, Highspot, Firebase, SAP S/4HANA, SAP SuccessFactors, SAP ECC / S/4 tables (RFC), Google Drive
  train/         training data, LoRA fine-tuning, verifier training, review export
  eval/          span and value evaluation, gates, score calibration
tests/
  unit/          in-process unit/regression tests (no model needed)
  integration/   real model, PostgreSQL, MySQL, MariaDB, local servers, spawned processes
  fixtures/      synthetic extraction fixtures
```

How detection, classification and redaction work (rules vs the model, which model does what):
[docs/pii-detection.md](docs/pii-detection.md).

## Install

Python 3.11–3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"          # rules-only mode (no model)
python -m pip install -e ".[dev,gliner2]"  # + GLiNER2 PII (default)

pytest
ruff check .
```

Optional extras, added the same way (`".[dev,gliner2,postgres]"`): `train` (fine-tuning
and the verifier), `paddle` (PaddleOCR), `postgres` (a PostgreSQL store), `watch` (file
events for `watch: true` jobs), `s3`, `sftp`, `columnar` (Parquet, Avro), `msg`
(Outlook MSG), `ibmi` (DB2 for i sources; also needs Java and the JTOpen jar:
docs/runbooks/db2-for-i.md), `mongodb` (MongoDB sources: docs/runbooks/mongodb.md) and
`mysql` (MySQL and MariaDB sources and transform targets: docs/runbooks/mysql.md).

Reproducible install from the committed lockfile (`uv.lock`, exact versions + hashes):

```bash
uv sync --locked --extra dev                 # rules-only mode (no model)
uv sync --locked --extra dev --extra gliner2 # + GLiNER2 PII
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
huggingface-cli download fastino/gliner2-privacy-filter-PII-multi \
  --local-dir models/gliner2-pii
```

Record the revision hash you downloaded in `models/MODELS.md` (create it).

### Checksum manifest (recommended)

After provisioning, record the SHA-256 of every file in the model directory, and
keep that file somewhere the model's own storage cannot change (a config
repository, a read-only mount):

```bash
privacy-scan model manifest --path models/gliner2-pii --revision <hash> --out /etc/pii/model-manifest.json
export PII_MODEL_MANIFEST=/etc/pii/model-manifest.json
```

With `PII_MODEL_MANIFEST` set, the API, the worker and the CLI check the directory
before loading the model. A changed, missing or added file stops startup with
`model_files_differ_from_manifest`; nothing is loaded and nothing falls back to
rules. `privacy-scan model verify --path DIR --manifest FILE` lists which files
differ (exit code 1). Unset, the directory is not checked. The check
reads the whole directory on each start (a few seconds for a multi-gigabyte model).
`--revision` records the checkpoint revision in the manifest (gap T52c), so each scan
reports it and a mismatched `PII_MODEL_REVISION` fails startup.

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

# Raw text on stdin (gap T51c)
printf 'text to scan\n' | privacy-scan - --no-ocr

# Redacted copies of a folder's files, never in place (gap T45; docs/runbooks/)
privacy-scan redact --source DIR --target DIR [--policy config/policy.example.yaml] [--jurisdiction GDPR]

# A scheduled job's inventory report: csv (default), html, jsonl (findings) or summary (gap T48)
privacy-scan report --job job.yaml --format jsonl --out findings.jsonl

# Span-level scores against the gold file (gap T47)
privacy-scan eval [--gold data/gold/spans/gold.jsonl] [--format markdown]

# The action a policy file gives each data type, before using it (gap T44)
privacy-scan policy check --policy config/policy.example.yaml [--source-type sql] [--jurisdiction GDPR]

# A SQL job's tables copied to its target connection with found values transformed (job `transform:`)
privacy-scan transform --job job.yaml

# Re-encrypt the tokenize vault under a new key; API and worker stopped (docs/runbooks/vault.md)
privacy-scan vault rotate-key --new-key-file vault-new.key --reason "<why>"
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
together. Never set it to `*` when clients can reach the API directly. The session cookie is marked
Secure when the request came over https, which behind a trusted proxy means its
`X-Forwarded-Proto`; `PII_SESSION_COOKIE_SECURE=1` marks it Secure always. A call outside
the caller's role gets `403 role_required`. In the UI, actions outside a person's
role are shown switched off, with a line saying which role they need.

### The web UI on a server (production)

`pii_app.server` serves the built UI and the API on one origin, over https only
(docs/plans/2026-11-17-tls-ui-serving-plan.md). Use the image and
[deploy/compose.yaml](deploy/compose.yaml) (deploy/README.md, "Compose"; on this machine
`deploy/local-up.sh` serves it at https://localhost:8443); without the image:

```bash
(cd web && npm ci && npm run build)
export PII_UI_DIR="$PWD/web/dist" PII_UI_HOSTS=scan.example.com
uvicorn pii_app.server:create_app --factory --host 0.0.0.0 --port 8443 --no-access-log \
  --ssl-certfile tls.crt --ssl-keyfile tls.key
```

with the API's own settings (`PII_STORE_URL`, `PII_DATA_DIR`, `PII_STORAGE_KEY_FILE`,
`PII_HMAC_KEYRING`, `PII_API_KEYS_FILE`) and the worker (`python -m pii_app.worker`) beside it.

- `PII_UI_HOSTS` (required): the names people open, with the port unless 443. Any other
  Host header is refused (`host_not_allowed`), which stops DNS rebinding.
- Plain http is refused (`https_required`); every response carries HSTS (one year), a CSP
  that runs only the app's own scripts and forbids framing, and API answers are never cached.
  `PII_UI_ALLOW_HTTP=1` accepts http for a trial on one machine only.
- The browser calls `/api/...`, with the same checks as the development proxy (Host, Origin,
  `X-PII-CSRF` on writes; an `X-API-Key` header is dropped). Scripts and the CLI call
  `/v1/...` with `X-API-Key`, as before. `/docs` is not served.
- `PII_UI_API_KEY` is refused: it is the Vite dev server's single-user mode.
- TLS can end at your own proxy instead: [deploy/proxy/nginx.conf](deploy/proxy/nginx.conf)
  and [deploy/proxy/Caddyfile](deploy/proxy/Caddyfile) forward to the server's https port,
  keep the Host header, and set `X-Forwarded-For`/`X-Forwarded-Proto`. Start the server with
  `--forwarded-allow-ips <the proxy's address>` so sign-in limits see each person's address.
  A proxy that forwards plain http instead must set `X-Forwarded-Proto: https`, and the server
  believes it only from those addresses.
- When something fails: [docs/runbooks/upload-server.md](docs/runbooks/upload-server.md).

`scripts/start-local` (Vite on 127.0.0.1) stays the way to develop the UI.

### Scanning a folder in place

An admin can scan a folder on the machine the scanner runs on without uploading it or
writing a job file (gap T59): `GET /v1/folders?path=...` lists a folder's subfolders (names
only) and how many supported files it holds; `POST /v1/folder-sources` (name, path, an
optional `interval_minutes` of 15 or more, `scan_now`) saves it, and the worker reads it in
place, as a `kind: fs` job does: read-only, links never followed, unchanged files skipped
on later runs. `POST /v1/folder-sources/{name}/scan` asks for a scan now. Results show
under Sources and Findings. The worker runs a folder scan only when no upload scan or
redaction is waiting, and does not interrupt one that has started.

- The picker can show the name of any folder the server process can read (a container sees
  only its mounted volumes). `PII_SCAN_ROOTS` (absolute paths separated by `:`) limits it,
  and folder sources, to the folders under them.
- Browsing and folder sources are an admin's only.

### Sources added with their credentials (web W24)

The API can also save a source of any kind (a database, MongoDB, S3, SFTP, SharePoint Online and Server,
OneDrive, Microsoft 365 Mail, Salesforce, HubSpot, Outreach, Slack, Highspot, Firebase, SAP S/4HANA, SAP SuccessFactors, Google Drive, DB2 for i, SAP ECC / S/4 tables over RFC) with its credentials, test it, and have the worker run
it like a folder source. In the web UI an administrator uses Sources → Add Source: the
connector's form, Test Connection, then Save (W24b). The routes behind it:
`GET /v1/source-forms` (each kind's fields), `POST /v1/source-tests` (Test Connection before
saving), `POST /v1/saved-sources`, `PUT /v1/saved-sources/{name}`,
`POST /v1/saved-sources/{name}/test`, `.../scan`, `DELETE`, and `.../events`.

- `PII_SOURCE_KEY_FILE`: 32 bytes (or 64 hex characters) in a file only its owner can read,
  for example `head -c 32 /dev/urandom > source.key && chmod 600 source.key`. Credentials
  are encrypted under it and nothing else; without it, sources that need credentials are
  refused. Losing it means entering every source's credentials again.
- `PII_SOURCE_HOSTS` (optional): comma-separated entries limiting the hosts a source may
  name. Unset, an admin can point a source, and Test Connection, at any host the server can
  reach. Each entry is either:
  - an IP range, as CIDR or one address (`10.0.4.0/24`, `10.0.4.7`, `fd00::/8`): a host
    typed as an IP must be inside one, and a host name is also allowed when every address it
    resolves to is inside one;
  - a host name pattern (`db.internal`, `*.corp.example`): it matches names only, never an
    IP typed as the host.

  An IP written as a wildcard (`10.0.4.*`) is refused at start-up: as a name pattern it would
  also match a name like `10.0.4.x.example.net`, which resolves wherever its owner says. A
  name is checked when the source is saved, tested and run; the connector then looks it up
  again, so a name whose answer changes in between (DNS rebinding) is not covered.
- `PII_SECRET_REF_PREFIX` and `PII_SECRET_REF_DIR` (optional, web W43b): let a source name a
  secret on the server instead of typing it in the panel ("A secret on the server"): an
  environment variable starting with the prefix (`SCANNER_`; never `PII_`), or a file directly
  in the folder (`/run/secrets`). The name is kept with the source; the value is read when the
  source is tested or run, held in memory, and never stored, so no source key is needed for
  it. Unset, no names are allowed: the value goes to the host the admin names, so without
  these limits an admin could send any of the server's own variables or files there.
- Credentials are write-only: no route returns them. Changing where a source connects
  (host, port, user, TLS, endpoint, login URL, tenant, client id, SFTP host key) needs them
  entered again. Databases are separate fields; the server builds the URL.
- An SFTP server's host key is shown by Test Connection and pinned only when confirmed.
- Every change, test, run request and delete is recorded (`source_events`), never a value.
- Admins only; a security review comes before the panel is released (W24c).

## Model settings

| Variable | Values |
|---|---|
| `PII_NER_PROVIDER` | `gliner2` (default) or `none` (rules only, an explicit choice) |
| `PII_MODEL_PATH` | Absolute path to the local model directory (required unless the provider is `none`) |
| `PII_GLINER2_LABELS_PATH` | Optional YAML: GLiNER2 labels, the entity each becomes, and per-label score cut-offs (`threshold`, `review_threshold`) and context keywords (`context_positive`, `context_negative`); format in `src/pii_app/detectors/model_labels.py`. Unset: the built-in labels (0.40 / review 0.25 for restricted types, 0.50 / 0.50 for account and untrained labels, 0.55 / 0.35 for the rest; not calibrated) |
| `PII_MODEL_ADAPTER_PATH` | Optional LoRA adapter directory written by `privacy-scan train` (`<output_dir>/final`). Loaded on top of the model; each result's detector name carries a hash of the adapter weights. Integrity-checked by its own `PII_MODEL_ADAPTER_MANIFEST` (gap T52c), not `PII_MODEL_MANIFEST`; when `PII_MODEL_MANIFEST` is set, an adapter in use with no manifest is refused |
| `PII_MODEL_REVISION` | Pinned checkpoint revision; recorded in each result's `model_reference` as `<detector>@<revision>` (`@unpinned` if neither it nor the manifest sets one). When `PII_MODEL_MANIFEST` records a revision (`privacy-scan model manifest --revision`), a mismatch fails startup (gap T52c); the model files themselves are not re-hashed for it. |
| `PII_DEVICE` | `auto` (default: CUDA when a GPU is present, else CPU), `cpu`, or `cuda` (fails without a GPU). Upgrading: earlier versions ignored this variable, so any other value set before (`gpu`, `mps`) now stops startup, and a machine with a GPU now uses it; set `cpu` to keep the old behaviour |
| `PII_EXTERNAL_ADJUDICATOR` | `off` (default) / `on`. An interface for an adjudicator of review-band findings, e.g. a self-hosted LLM inside your network (gap T49). None ships, so `on` stops startup (`external_adjudicator_not_implemented`); scanning makes no network calls |
| `PII_EXTERNAL_ADJUDICATOR_ALLOWLIST` | Endpoints an adjudicator may call, comma or space separated, matched exactly; required when `PII_EXTERNAL_ADJUDICATOR=on` |
| `PII_OCR` | `on` (default) / `off` |
| `PII_FORCE_PDF_OCR` | `on` / `off` (default) |
| `PII_OCR_LANG` | Tesseract language, default `eng` (e.g. `eng+hin`; the container image ships both). On Hindi/mixed pages Tesseract `hin+eng` has a higher character error rate than PaddleOCR (`bench/ocr/`: 0.07 vs 0.03) |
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
evaluation suite (`python -m pii_app.eval.evaluate --provider --gates`, same
env as the model) before promoting a different provider.

## Security boundaries

- Local/private deployment only; this API is not internet-safe.
- Multipart parsing can occur before endpoint authentication and size checks;
  production must enforce auth and body limits at an ingress layer.
- A thread is not a parser sandbox; untrusted production files belong in
  isolated, resource-limited workers.
- Never commit `models/`, uploads, scan outputs, or real documents.
- An admin can list the names of folders the server process can read (folder sources,
  gap T59); set `PII_SCAN_ROOTS` to narrow it.
- An admin can point a saved source and its Test Connection at any host the server can
  reach (web W24); set `PII_SOURCE_HOSTS` to narrow it.
- See `CLAUDE.md` for the full rule set applied to development.
