#!/usr/bin/env bash
# Build the image and check it the way the plan asks (T16): it runs as a non-root user,
# and a scan works with the network disabled and a read-only root filesystem.
# Invented data only. Usage: deploy/smoke.sh [image tag]
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${1:-privacy-classifier:smoke}"

docker build --build-arg EXTRAS="postgres" -t "$IMAGE" .

uid="$(docker run --rm --entrypoint id "$IMAGE" -u)"
[ "$uid" != "0" ] || { echo "FAIL: image runs as root" >&2; exit 1; }

docker run --rm --network none --entrypoint python "$IMAGE" -c "import pii_app.api, pii_app.worker" \
  || { echo "FAIL: the API or worker does not import" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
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
echo "OK: non-root (uid $uid), scan with no network and a read-only root filesystem"
