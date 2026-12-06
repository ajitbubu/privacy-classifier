---
name: docker-rebuild
description: Rebuild and restart the privacy-classifier Docker app (Compose project privacy-classifier, https://localhost:8443) from a chosen commit, keeping its store, secrets and model, and starting no scans. Use only when the user asks for a rebuild or deploy of the local app.
disable-model-invocation: true
---

# Rebuild the Docker app

Category: CI/CD & Deployment. Only on the user's word: the app is theirs and may be in use.

## Before

1. Say which commit you will build and what it adds (`git log --oneline <running>..<target>`).
   Find what runs now: `docker compose -f deploy/compose.yaml ps` and the image's build time.
2. Build from a clean checkout of the target. If the editor checkout is on another branch, use
   a temporary worktree of the target and point it at the main checkout's `deploy/secrets`.
3. Never print or copy `deploy/secrets/*`. Never recreate keys: a new `storage.key` loses
   every upload, a new `source.key` loses every saved source's credentials.

## Environment (every `build` and `up`)

```bash
export PII_SECRETS_DIR=<main checkout>/deploy/secrets
export PII_IMAGE=privacy-classifier:latest
export PII_NER_PROVIDER=gliner2
export PII_MODEL_DIR=<the gliner2-pii model directory>
export PII_ADAPTER_DIR=<the released adapter directory>      # see release gate notes
export PII_UI_HOSTS="localhost:8443,127.0.0.1:8443" PII_HTTPS_PORT="127.0.0.1:8443"
export PII_EXTRAS="gliner2 postgres s3 sftp columnar msg mysql mongodb oracle mssql spserver hana heic dicom doc ppt"
```

Without the full `PII_EXTRAS`, Compose's default list drops drivers and those sources fail
(`sql_driver_missing`).

## Build and start

```bash
docker compose -f deploy/compose.yaml -p privacy-classifier build api
docker compose -f deploy/compose.yaml -p privacy-classifier up --no-deps migrate   # store schema
docker compose -f deploy/compose.yaml -p privacy-classifier up -d --no-deps api worker
```

Run the build in the background; it takes minutes. The store volume stays.

## After

- `ps` shows api and worker healthy; the migrate service exited 0 at the expected revision.
- Open `https://localhost:8443` and check the page the user asked about (see `drive-local-app`).
- No scan started: saved sources have no due run unless the user scheduled one.
- Report the commit now running, the store revision, and anything not checked.
