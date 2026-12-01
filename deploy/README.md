# Deploying Privacy Classifier

One image runs the `privacy-scan` CLI, the API with the built web UI, and the workers.

- `compose.yaml`: every service in **one Docker Compose project, `privacy-classifier`** (one
  group in Docker Desktop; gap T79). By default the app: `migrate`, `api` (the web UI and the
  API over HTTPS) and `worker`. Profiles add the scheduled scanner (`scanner`) and disposable
  test databases (`test-db`, `test-oracle`). Each part keeps its own store volume.
- `local-up.sh`: the app on this machine over HTTPS (secrets, a certificate for localhost, an
  administrator's key, the model): see [On this machine](#on-this-machine-https).
- `k8s/` and `helm/`: the scheduled scanner on Kubernetes, PostgreSQL store, a CronJob.

## Build

```bash
docker build -t privacy-classifier:0.2.0 .                               # model-backed
docker build --build-arg EXTRAS="postgres" -t privacy-classifier:0.2.0 . # rules only
deploy/smoke.sh                                                           # build + checks
```

`EXTRAS` lists extras from pyproject.toml. Versions come from `uv.lock`. The model is never
in the image. Add `watch` (`EXTRAS="gliner2 postgres watch"`) for jobs that set `watch: true`.

Size, measured on arm64: rules only 556 MB; model-backed 1.93 GB. On Linux the lock takes
`torch` from the CPU-only index (`2.15.0+cpu`); with the default CUDA build the same image was
9.85 GB. An amd64 build has not been measured.

For a site with no internet access, carry the image as a file:

```bash
docker save privacy-classifier:0.2.0 | gzip > privacy-classifier-0.2.0.tar.gz
docker load < privacy-classifier-0.2.0.tar.gz        # on the target
```

## What you provide

| What | Compose | Kubernetes |
|---|---|---|
| The share to scan, read-only | `PII_SOURCE_DIR` | PersistentVolumeClaim `privacy-scan-source` |
| The provisioned model | `PII_MODEL_DIR` | PersistentVolumeClaim `privacy-scan-model` |
| Fingerprint key ring | `secrets/keyring.json` | Secret `privacy-scan`, key `keyring.json` |
| Webhook URL | `secrets/webhook.url` | Secret `privacy-scan`, key `webhook.url` |
| Job file | `jobs/job.yaml` (copy `jobs/job.example.yaml`) | `k8s/configmap-job.yaml` |
| Store | a Docker volume (SQLite) | Secret `privacy-scan`, key `store-url` |

The key ring format and how to rotate it are in
[docs/runbooks/key-rotation.md](../docs/runbooks/key-rotation.md). `deploy/secrets/` is
ignored by git.

The container runs as uid 10001. On a Linux host the secret files and the store volume must
be readable by that uid, for example `chown 10001 secrets/* && chmod 0400 secrets/*`.

Rules-only mode is a choice you make explicitly: `PII_NER_PROVIDER=none`. Names, free-form
addresses and contextual personal data are then not comprehensively detected.

## On this machine (https)

```bash
deploy/local-up.sh                                     # rules + the base model (models/gliner2-pii)
PII_ADAPTER_DIR=~/.privacy-scan-local/adapters/gliner2-lora-6 deploy/local-up.sh   # the released model
PII_SCAN_DIR=~/scan-me deploy/local-up.sh              # folders offered by the folder picker (read-only)
deploy/local-up.sh down                                # stop; the store volume stays
```

It builds `privacy-classifier:latest` if it is missing (every connector's extra, not `ibmi`),
creates what is missing in `deploy/secrets/` (never overwrites; ignored by git), publishes
port 8443 on 127.0.0.1 only and waits until `https://localhost:8443` answers. Sign in with
the key in `deploy/secrets/admin-api-key.txt` (an administrator; never printed). The
certificate is self-signed for `localhost`: the browser warns until you trust it, for
example `security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db
deploy/secrets/tls.crt` on macOS. Plain http is refused. The store starts empty: sources
added in the web UI are saved here, encrypted under `secrets/source.key`.

## Compose

All services are in `compose.yaml`, project `privacy-classifier`:

| Service | Profile | What | Network |
|---|---|---|---|
| `migrate` | (default) | creates or upgrades the app's store, then exits | none |
| `api` | (default) | the web UI and the API over HTTPS on 8443 (`pii_app.server`) | `web` |
| `worker` | (default) | upload scans, redactions, saved sources (web W24) | `sources` (no port) |
| `scanner-migrate`, `scanner` | `scanner` | the scheduled scanner (`privacy-scan serve`), its own store | `sinks` (internal) |
| `test-postgres`, `test-mysql`, `test-mariadb`, `test-mongodb`, `test-mssql` | `test-db` | disposable connector-test databases | loopback ports |
| `test-oracle` | `test-oracle` | Oracle Free for the Oracle tests (large image) | loopback port |

### The app

| What | Where |
|---|---|
| The names people open, with the port unless 443 | `PII_UI_HOSTS`, e.g. `scan.example.com:8443` |
| Storage key (64 hex characters; readable by uid 10001 only) | `secrets/storage.key` |
| Fingerprint key ring | `secrets/keyring.json` |
| People's API keys (`{sha256 of the key: name}` or `{"actor", "role"}`) | `secrets/api-keys.json` |
| Saved sources' credentials key (64 hex characters; uid 10001 only) | `secrets/source.key` |
| TLS certificate and key | `secrets/tls.crt`, `secrets/tls.key` |
| The model, and the fine-tuned adapter (optional) | `PII_MODEL_DIR`, `PII_ADAPTER_DIR` |
| Folders the folder picker offers (optional, read-only) | `PII_SCAN_DIR` (mounted at `/scan`) |
| Hosts saved sources may reach (optional) | `PII_SOURCE_HOSTS` |

```bash
cd deploy
chown 10001 secrets/* && chmod 0400 secrets/storage.key secrets/source.key secrets/tls.key
PII_UI_HOSTS=scan.example.com:8443 PII_NER_PROVIDER=gliner2 PII_MODEL_DIR=/srv/models/gliner2-pii \
  docker compose up -d
```

`migrate` has no network. The `worker` is on the `sources` network so it can reach the
saved sources it scans (databases, cloud drives, SFTP); it publishes no port, and uploads
and folders need no network; narrow it with `PII_SOURCE_HOSTS`. Only `api` publishes a
port. Plain http is refused. `PII_UI_API_KEY` (the Vite proxy's single-user mode) is
refused. `deploy/smoke.sh` starts this file from the image it builds and signs in over https.
When something fails: [docs/runbooks/upload-server.md](../docs/runbooks/upload-server.md).

### The scheduled scanner

```bash
cd deploy
cp jobs/job.example.yaml jobs/job.yaml         # then edit
PII_SOURCE_DIR=/mnt/share PII_MODEL_DIR=/srv/models/gliner2-pii PII_UI_HOSTS=scan.example.com:8443 \
  PII_NER_PROVIDER=gliner2 docker compose --profile scanner up -d scanner
docker compose logs scanner                    # one JSON line per run
docker compose exec scanner privacy-scan runs --job /jobs/job.yaml
docker compose exec scanner privacy-scan report --job /jobs/job.yaml --format html > inventory.html
```

Set `PII_SOURCE_DIR` before starting it: unset, `/source` is an empty folder. The scanner's
network is internal: it has no route out. To deliver alerts, attach the webhook receiver
(or a forwarding proxy) to the `privacy-classifier_sinks` network and use its service name
in `secrets/webhook.url`. If the job has no `alerts`, the file must still exist; it is not
read. Its store is the `scanner-store` volume, never the app's.

### Test databases

```bash
docker compose --profile test-db up -d test-mysql test-mariadb   # or any of them
PII_TEST_MYSQL_URL=mysql+pymysql://root:pw@127.0.0.1:33061/piitest \
PII_TEST_MARIADB_URL=mariadb+pymysql://root:pw@127.0.0.1:33062/piitest \
  pytest tests/integration/test_sql_connector.py
```

| Service | URL |
|---|---|
| `test-postgres` | `postgresql+psycopg://postgres:pw@127.0.0.1:55432/piitest` |
| `test-mysql` | `mysql+pymysql://root:pw@127.0.0.1:33061/piitest` |
| `test-mariadb` | `mariadb+pymysql://root:pw@127.0.0.1:33062/piitest` |
| `test-mongodb` | `mongodb://root:pw@127.0.0.1:27018/?authSource=admin` |
| `test-mssql` | `mssql+pymssql://sa:Pii-test-Pw1@127.0.0.1:14330/master?encrypt=require` |
| `test-oracle` (profile `test-oracle`) | `oracle+oracledb://piitest:pw@127.0.0.1:15210/?service_name=FREEPDB1` |

Invented passwords, loopback ports, invented data only: never point them at a real database.

### Behind your own TLS proxy

`proxy/nginx.conf` and `proxy/Caddyfile` end the browser's TLS with your certificate and
forward to port 8443 over https, verifying the API's certificate (`secrets/tls.crt`, which
may be self-signed for the same name). They keep the browser's Host header and set
`X-Forwarded-For` and `X-Forwarded-Proto`. Then:

- `PII_UI_HOSTS` is the name people open through the proxy (`scan.example.com` on 443);
- `PII_FORWARDED_ALLOW_IPS` is the proxy's address as the API sees it, so the sign-in
  limits count each person, not the proxy; never `*` while port 8443 is reachable by others;
- publish port 8443 only to the proxy (for a proxy on the same server,
  `PII_HTTPS_PORT=127.0.0.1:8443`).

`deploy/smoke.sh` runs both files, as written apart from the upstream address and the
name, in front of the stack, and signs in through each.

## Kubernetes

```bash
kubectl apply -f k8s/namespace.yaml
kubectl -n privacy-classifier create secret generic privacy-scan \
  --from-file=keyring.json --from-file=webhook.url \
  --from-literal=store-url='postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE'
# edit k8s/configmap-job.yaml, k8s/networkpolicy.yaml and the image name, then:
kubectl apply -k k8s
```

- `k8s/networkpolicy.yaml` allows DNS, the store and the webhook receiver, and nothing
  else. Replace its two example addresses. It only has effect with a network plugin that
  enforces NetworkPolicy.
- `k8s/job-migrate.yaml` creates or upgrades the schema. Run it again for each release,
  before the next scheduled scan (see
  [docs/runbooks/migration-failure.md](../docs/runbooks/migration-failure.md)).
- A scan that exits 4 (alerts pending) or 5 (partial or failed) shows as a failed Job. It is
  not retried; look at it with `privacy-scan runs`.
- The memory and CPU figures in `k8s/cronjob-scan.yaml` are starting points, not measured.

## Kubernetes with Helm

The chart in `helm/privacy-scan` renders the same objects as `k8s/` with its default
values, and makes the parts you edit into values: `image`, `schedule`, `jobFile` (the
whole job file), `secret.items`, `source.claimName` (`null` for a database, bucket, SFTP
or SharePoint source), `model.enabled` (`false` is rules only) and
`networkPolicy.egress`.

```bash
kubectl create namespace privacy-classifier
kubectl label namespace privacy-classifier pod-security.kubernetes.io/enforce=restricted
kubectl -n privacy-classifier create secret generic privacy-scan \
  --from-file=keyring.json --from-file=webhook.url \
  --from-literal=store-url='postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE'
helm install privacy-scan helm/privacy-scan -n privacy-classifier \
  --set namespace.create=false -f my-values.yaml
```

- The secret is never a chart value: create it first, as above.
- The migrate Job is a Helm hook: it runs after install and before every upgrade, so the
  schema is current before the next scheduled scan. An install or upgrade fails if it
  fails. A succeeded migrate Job is deleted; a failed one is kept for its logs until the
  next install or upgrade.
- Install with `namespace.create=false`. The default (`true`) only makes `helm template`
  render the same objects as `k8s/`: the namespace must exist before `helm install -n`,
  and hold the secret before the migrate hook runs, so the chart cannot create it.
- CI runs `helm lint` and `deploy/helm-check.py`, which compares `helm template` with `k8s/`,
  and `deploy/helm-check.sh`, which installs the chart on a kind cluster (below).

## What has been checked, and what has not

Checked on 2026-11-30, on Docker Desktop (arm64), gap T79: `local-up.sh` with every connector's
extra and the lora-6 adapter: `https://localhost:8443` serves the UI with HSTS and the CSP,
plain http is refused, the administrator's key signs in (Secure cookie), the API and the
worker report ok, and the worker's model is `gliner2/2.5.0+labels@870c496fa77a+adapter@6ad8aab0ae12`.
Not checked there: the `scanner` and `test-*` profiles running (their configuration is
validated by `docker compose config` and tests/unit/test_deploy.py).

Checked on 2026-11-15, on Docker Desktop (arm64):
- `deploy/smoke.sh`: the rules-only image runs as uid 10001, and migrate, `sources test`,
  a run and a report work with `--network none`, a read-only root filesystem and all
  capabilities dropped.
- `compose.yaml` (then the scanner's file): migrate, then one scheduled run, as uid 10001, with no route to the
  internet from inside the container.
- The default (model-backed) image builds, and `torch`, `transformers`, `psycopg` and the
  API import in it with the network disabled.
- `deploy/k8s-check.sh`, on a throwaway kind cluster (Kubernetes from kind v0.32.0):
  - the API server accepts every manifest in `k8s/`, with no warning from the namespace's
    "restricted" pod security rules;
  - the migrate Job and one scan started from the CronJob complete against PostgreSQL, as
    uid 10001 (rules only, invented data, through the `k8s-check/` test overlay);
  - the NetworkPolicy is enforced: the store is reachable and another pod's port is not.
- `deploy/helm-check.sh`, on a throwaway kind cluster (checked 2026-11-17 with helm v4.3.2;
  CI uses v3.16.4), installs the chart as above, with the source on a PersistentVolumeClaim:
  - `helm install` completes, with its migrate hook, against PostgreSQL, with no pod
    security warning;
  - one scan started from the chart's CronJob finds the one invented value and does not
    print it;
  - `helm upgrade` (its pre-upgrade migrate hook, and a changed schedule) completes;
  - `helm uninstall` leaves nothing of the chart behind, and keeps the namespace and secret.
  Before that check, a succeeded migrate Job stayed after uninstall (Helm never removes
  hooks); it is now deleted once it succeeds. Not checked: a failed migrate hook.

One thing that check showed: with kind's network plugin, a new pod's traffic is not
filtered for its first moments (a connection made within about a second of the pod starting
got through; 20 seconds later it was blocked). How long that window is depends on the
network plugin. Do not rely on the policy for traffic a pod sends the instant it starts.

Not checked:
- A model-backed scan in the image: no model was mounted.
- An amd64 build.
- The manifests on a managed Kubernetes service, or with another network plugin.
