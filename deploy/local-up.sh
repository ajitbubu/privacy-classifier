#!/usr/bin/env bash
# Run the app (compose.yaml: migrate, api, worker) on this machine over HTTPS, in the one
# Docker Compose project `privacy-classifier`. Creates what is missing in deploy/secrets/
# (never overwrites): the storage key, the fingerprint key ring, the source key, a TLS
# certificate for localhost (self-signed: the browser warns until you trust it, see
# README.md) and an administrator's API key, written to secrets/admin-api-key.txt (0600)
# and never printed. Nothing leaves the machine: the port is published on 127.0.0.1 only.
#
#   deploy/local-up.sh                                 # rules + the base model
#   PII_ADAPTER_DIR=~/adapters/gliner2-lora-6 deploy/local-up.sh   # + a fine-tuned adapter
#   PII_SCAN_DIR=~/scan-me deploy/local-up.sh          # folders the folder picker offers
#   deploy/local-up.sh down                            # stop (the store volume stays)
#
# Settings: PII_MODEL_DIR (default models/gliner2-pii; PII_NER_PROVIDER=none for rules only),
# PII_HTTPS_PORT (default 8443), PII_IMAGE (default privacy-classifier:latest, built if absent).
set -euo pipefail
cd "$(dirname "$0")"
deploy="$PWD"
secrets="$deploy/secrets"
port="${PII_HTTPS_PORT:-8443}"

export PII_IMAGE="${PII_IMAGE:-privacy-classifier:latest}"
export PII_NER_PROVIDER="${PII_NER_PROVIDER:-gliner2}"
if [ "$PII_NER_PROVIDER" != "none" ]; then
  export PII_MODEL_DIR="${PII_MODEL_DIR:-$(cd .. && pwd)/models/gliner2-pii}"
  [ -d "$PII_MODEL_DIR" ] || { echo "No model at PII_MODEL_DIR ($PII_MODEL_DIR); set it, or PII_NER_PROVIDER=none" >&2; exit 1; }
fi
[ -z "${PII_ADAPTER_DIR:-}" ] || [ -d "$PII_ADAPTER_DIR" ] || { echo "No adapter at PII_ADAPTER_DIR" >&2; exit 1; }
[ -z "${PII_SCAN_DIR:-}" ] || [ -d "$PII_SCAN_DIR" ] || { echo "No folder at PII_SCAN_DIR" >&2; exit 1; }
export PII_UI_HOSTS="localhost:$port,127.0.0.1:$port"
export PII_HTTPS_PORT="127.0.0.1:$port"
compose() { docker compose -f "$deploy/compose.yaml" "$@"; }

if [ "${1:-}" = "down" ]; then compose down; exit 0; fi

docker image inspect "$PII_IMAGE" >/dev/null 2>&1 || compose build api

mkdir -p "$secrets"
chmod 0755 "$secrets"   # the container's user (uid 10001) reads the files in it
made=()
hex() { python3 -c 'import secrets; print(secrets.token_hex(32))'; }
new() { [ -e "$secrets/$1" ] && return 1; made+=("$1"); }
if new storage.key; then hex > "$secrets/storage.key"; fi
if new source.key; then hex > "$secrets/source.key"; fi
if new keyring.json; then
  python3 -c 'import json, secrets; print(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))' \
    > "$secrets/keyring.json"
fi
if new api-keys.json; then
  ( umask 077; hex > "$secrets/admin-api-key.txt" )
  python3 - "$secrets/admin-api-key.txt" > "$secrets/api-keys.json" <<'PY'
import hashlib, json, pathlib, sys
key = pathlib.Path(sys.argv[1]).read_text().strip()
print(json.dumps({hashlib.sha256(key.encode()).hexdigest(): {"actor": "admin", "role": "admin"}}))
PY
fi
if new tls.crt; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 365 \
    -subj /CN=localhost -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
    -keyout "$secrets/tls.key" -out "$secrets/tls.crt" 2>/dev/null
  made+=(tls.key)
fi
[ -e "$secrets/webhook.url" ] || : > "$secrets/webhook.url"   # the scanner profile's; unread without alerts
# As on a server: the secrets belong to the container's user, the keys to it alone.
if [ ${#made[@]} -gt 0 ]; then
  docker run --rm --user 0 --network none -v "$secrets:/w" --entrypoint sh "$PII_IMAGE" -c \
    'cd /w && chown 10001:10001 storage.key source.key keyring.json api-keys.json tls.key tls.crt \
     && chmod 0600 storage.key source.key tls.key && chmod 0644 tls.crt'
  echo "Created in deploy/secrets/: ${made[*]}"
fi

compose up -d migrate api worker
for _ in $(seq 120); do
  curl -fsS -o /dev/null --cacert "$secrets/tls.crt" "https://localhost:$port/" 2>/dev/null && break
  sleep 1
done
curl -fsS -o /dev/null --cacert "$secrets/tls.crt" "https://localhost:$port/" \
  || { compose logs --no-color --tail 40 >&2; echo "FAIL: https://localhost:$port is not answering" >&2; exit 1; }
echo "Running: https://localhost:$port (Docker Compose project privacy-classifier: migrate, api, worker)"
echo "Sign in with the key in deploy/secrets/admin-api-key.txt"
