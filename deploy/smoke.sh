#!/usr/bin/env bash
# Build the image and check it the way the plan asks (T16): it runs as a non-root user,
# and a scan works with the network disabled and a read-only root filesystem. Then the
# upload product (serve S5): compose.yaml (gap T79: one project) from this image, signed in over https.
# Invented data only. Needs docker compose, openssl and curl.
# Usage: deploy/smoke.sh [image tag]
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${1:-privacy-classifier:smoke}"

# gap T66: no image of a detection change that has no release gate run on file (no model needed)
PYTHONPATH="$PWD/src" "${PYTHON:-$( [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3 )}" \
  -m pii_app.eval.release_gate --check || { echo "FAIL: run scripts/release-gate with the model" >&2; exit 1; }

docker build --build-arg EXTRAS="postgres" -t "$IMAGE" .

uid="$(docker run --rm --entrypoint id "$IMAGE" -u)"
[ "$uid" != "0" ] || { echo "FAIL: image runs as root" >&2; exit 1; }

docker run --rm --network none --entrypoint python "$IMAGE" -c "import pii_app.api, pii_app.worker" \
  || { echo "FAIL: the API or worker does not import" >&2; exit 1; }

# --- DB2 for i (gap T53): only an image built with "ibmi" has Java and JTOpen ---
if docker run --rm --network none --entrypoint sh "$IMAGE" -c 'command -v java || test -e /opt/jtopen'; then
  echo "FAIL: the default image has Java or JTOpen" >&2; exit 1
fi
IBMI_IMAGE="${IMAGE}-ibmi"
docker build --build-arg EXTRAS="postgres ibmi" -t "$IBMI_IMAGE" .
jtopen_sha="$(sed -n 's/^ARG JTOPEN_SHA256=//p' Dockerfile)"
docker run --rm --network none --entrypoint sh "$IBMI_IMAGE" -c \
  "java -version && echo '$jtopen_sha  /opt/jtopen/jt400.jar' | sha256sum -c - \
   && test -s /opt/jtopen/LICENSE && test -s /opt/jtopen/NOTICE" \
  || { echo "FAIL: Java, the JTOpen jar's checksum or its licence" >&2; exit 1; }
# A connection with the network off: JPype starts the JVM and loads JTOpen's driver, and the
# connection fails with its fixed code (no IBM i system here).
docker run -i --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint python "$IBMI_IMAGE" - <<'PY' \
  || { echo "FAIL: JTOpen through JPype" >&2; exit 1; }
import jpype
from pii_app.connectors.base import SourceError
from pii_app.connectors.db2i import DEFAULT_JAR, jdbc_connect, properties
try:
    jdbc_connect(DEFAULT_JAR, "ibmi.invalid", properties("SCANUSR", "invented", True))
except SourceError as exc:
    assert exc.code == "db2i_connect_failed", exc.code
else:
    raise SystemExit("connected with the network off")
assert jpype.isJVMStarted()
PY

work="$(mktemp -d)"
project="pii-smoke-$$"
compose() { docker compose -p "$project" -f deploy/compose.yaml "$@"; }
# Files the container's user (uid 10001) came to own go back to us before removal.
as_root() { docker run --rm --user 0 --network none -v "$work:/w" --entrypoint "$1" "$IMAGE" "${@:2}"; }
cleanup() {
  docker rm -f "$project-nginx" "$project-caddy" >/dev/null 2>&1 || true
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  as_root chown -R "$(id -u):$(id -g)" /w >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
mkdir -p "$work/source" "$work/state" "$work/secrets" "$work/jobs"
chmod 0755 "$work"         # mktemp makes it 0700; the container's user is uid 10001
chmod 0777 "$work/state"   # written by that user
printf 'Email alex@example.com. SSN 123-45-6789.\n' > "$work/source/a.txt"
python3 -c 'import json, secrets; print(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))' \
  > "$work/secrets/keyring.json"
cat > "$work/jobs/job.yaml" <<'JOB'
version: 1
name: smoke
source: {kind: fs, root: /source}
JOB

run() {
  docker run --rm --network none --read-only --tmpfs /tmp \
    --cap-drop ALL --security-opt no-new-privileges \
    -v "$work/source:/source:ro" -v "$work/state:/state" \
    -v "$work/secrets:/run/secrets:ro" -v "$work/jobs:/jobs:ro" \
    -e PII_STORE_URL=sqlite:////state/store.db \
    -e PII_HMAC_KEYRING=/run/secrets/keyring.json \
    -e PII_NER_PROVIDER=none -e PII_OCR=off \
    "$IMAGE" "$@"
}

run migrate
run sources test --job /jobs/job.yaml
run run --job /jobs/job.yaml > "$work/run.json"
grep -q '"status": "completed"' "$work/run.json" || { cat "$work/run.json"; echo "FAIL: run" >&2; exit 1; }
grep -q '"new_findings": 2' "$work/run.json" || { cat "$work/run.json"; echo "FAIL: findings" >&2; exit 1; }
run report --job /jobs/job.yaml > "$work/report.csv"
grep -q 'EMAIL' "$work/report.csv" || { echo "FAIL: report" >&2; exit 1; }
if grep -q 'alex@example.com' "$work/report.csv" "$work/run.json"; then
  echo "FAIL: a detected value left the scanner" >&2; exit 1
fi

# --- The upload product over https (serve S5) ---
up="$work/upload"
mkdir -p "$up"
port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
host="scan.test:$port"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 \
  -subj /CN=scan.test -addext subjectAltName=DNS:scan.test \
  -keyout "$up/tls.key" -out "$up/tls.crt" 2>/dev/null
key="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
python3 - "$key" > "$up/api-keys.json" <<'PY'
import hashlib, json, sys
print(json.dumps({hashlib.sha256(sys.argv[1].encode()).hexdigest(): "smoke"}))
PY
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$up/storage.key"
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$up/source.key"
: > "$up/webhook.url"   # the scanner profile's; not started here
cp "$work/secrets/keyring.json" "$up/keyring.json"
# As on a server: the secrets belong to the container's user, the storage key to it alone.
chmod 0755 "$up"
as_root chown 10001:10001 /w/upload/storage.key /w/upload/source.key /w/upload/tls.key \
  /w/upload/api-keys.json /w/upload/keyring.json
as_root chmod 0600 /w/upload/storage.key /w/upload/source.key /w/upload/tls.key

export PII_IMAGE="$IMAGE" PII_SECRETS_DIR="$up" PII_NER_PROVIDER=none PII_OCR=off \
  PII_UI_HOSTS="$host" PII_HTTPS_PORT="$port"
compose up -d api worker
https() { curl -sS --cacert "$up/tls.crt" --resolve "scan.test:$port:127.0.0.1" "$@"; }
# -f: only a 200 is ready (the API starts after the port opens).
for _ in $(seq 60); do
  https -f -o /dev/null "https://$host/" 2>/dev/null && break
  sleep 1
done
fail() { echo "FAIL: $1" >&2; compose logs --no-color --tail 40 >&2; exit 1; }

https -D "$work/page.h" -o "$work/page.html" "https://$host/" || fail "the UI is not served over https"
grep -q 'id="root"' "$work/page.html" || fail "the UI page"
grep -qi "^content-security-policy: default-src 'self'; script-src 'self';" "$work/page.h" \
  || fail "no CSP on the page"
grep -qi '^strict-transport-security: max-age=31536000' "$work/page.h" || fail "no HSTS"

origin=(-H "Origin: https://$host" -H "X-PII-CSRF: 1" -H "Content-Type: application/json")
status="$(https -o /dev/null -w '%{http_code}' -H "Content-Type: application/json" \
  -H "X-PII-CSRF: 1" -d "{\"api_key\": \"$key\"}" "https://$host/api/v1/session")"
[ "$status" = "403" ] || fail "a sign-in without our Origin got $status"
https -D "$work/signin.h" -o /dev/null -c "$work/jar" "${origin[@]}" \
  -d "{\"api_key\": \"$key\"}" "https://$host/api/v1/session"
grep -q '^HTTP/[0-9.]* 200' "$work/signin.h" || fail "sign-in"
grep -qi '^set-cookie:.*; *secure' "$work/signin.h" || fail "the session cookie is not Secure"
https -b "$work/jar" "https://$host/api/v1/session" | grep -q '"actor": *"smoke"' \
  || fail "the session does not name the person"
compose ps --status running --services | grep -qx worker || fail "the worker is not running"
if compose logs --no-color 2>&1 | grep -q "$key"; then fail "the API key was logged"; fi


# --- The proxy examples (deploy/proxy/), in front of that stack (serve S7) ---
# Each runs its file as written, with only the upstream address (here the api service)
# and the certificate paths' files supplied; each signs in through the proxy.
net="${project}_web"
mkdir -p "$up/proxy"
cp "$up/tls.crt" "$up/proxy/scan.example.com.crt"
cp "$up/tls.crt" "$up/proxy/privacy-classifier-api.crt"
as_root cat /w/upload/tls.key > "$up/proxy/scan.example.com.key"
chmod 0644 "$up/proxy/"*
sed -e 's/scan\.example\.com;/scan.test;/; s/proxy_ssl_name scan\.example\.com;/proxy_ssl_name scan.test;/' \
    -e 's|https://127\.0\.0\.1:8443|https://api:8443|' deploy/proxy/nginx.conf > "$up/proxy/nginx.conf"
sed -e 's/^scan\.example\.com {/scan.test {/; s/tls_server_name scan\.example\.com/tls_server_name scan.test/' \
    -e 's|https://127\.0\.0\.1:8443|https://api:8443|' deploy/proxy/Caddyfile > "$up/proxy/Caddyfile"
grep -q 'api:8443' "$up/proxy/nginx.conf" && grep -q 'api:8443' "$up/proxy/Caddyfile" \
  || fail "the proxy examples changed shape: update this check"

through() {  # name, port: sign in through the proxy on that port, read the page and session
  local name="$1" p="$2" h="scan.test:$2"
  # -f: the proxy answers 502 while the API it forwards to is still starting.
  for _ in $(seq 60); do
    curl -fsS -o /dev/null --cacert "$up/tls.crt" --resolve "scan.test:$p:127.0.0.1" "https://$h/" \
      2>/dev/null && break
    sleep 1
  done
  local via=(--cacert "$up/tls.crt" --resolve "scan.test:$p:127.0.0.1")
  curl -sS "${via[@]}" -o "$work/$name.html" "https://$h/" || fail "$name: no page"
  grep -q 'id="root"' "$work/$name.html" || fail "$name: the UI page"
  curl -sS "${via[@]}" -o /dev/null -c "$work/$name.jar" -H "Origin: https://$h" \
    -H "X-PII-CSRF: 1" -H "Content-Type: application/json" \
    -d "{\"api_key\": \"$key\"}" -w '%{http_code}' "https://$h/api/v1/session" \
    | grep -qx 200 || fail "$name: sign-in through the proxy"
  curl -sS "${via[@]}" -b "$work/$name.jar" "https://$h/api/v1/session" \
    | grep -q '"actor": *"smoke"' || fail "$name: the session through the proxy"
}
nginx_port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
caddy_port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
# The API is told the names people use through each proxy, and trusts the proxies' network.
subnet="$(docker network inspect "$net" -f '{{(index .IPAM.Config 0).Subnet}}')"
export PII_UI_HOSTS="$host,scan.test:$nginx_port,scan.test:$caddy_port" PII_FORWARDED_ALLOW_IPS="$subnet"
compose up -d api >/dev/null 2>&1
docker run -d --rm --name "$project-nginx" --network "$net" -p "127.0.0.1:$nginx_port:443" \
  -v "$up/proxy:/etc/nginx/tls:ro" -v "$up/proxy/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
  nginx:1.27-alpine >/dev/null
docker run -d --rm --name "$project-caddy" --network "$net" -p "127.0.0.1:$caddy_port:443" \
  -v "$up/proxy:/etc/caddy/tls:ro" -v "$up/proxy/Caddyfile:/etc/caddy/Caddyfile:ro" \
  caddy:2.10-alpine >/dev/null
through nginx "$nginx_port"
through caddy "$caddy_port"

echo "OK: non-root (uid $uid), scan with no network and a read-only root filesystem;"
echo "OK: DB2 for i: Java and the pinned JTOpen only with ibmi; the driver loads through JPype;"
echo "OK: the UI and the API over https from compose.yaml, signed in, worker running;"
echo "OK: signed in through deploy/proxy/nginx.conf and deploy/proxy/Caddyfile"
