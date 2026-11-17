#!/usr/bin/env bash
# Install the Helm chart on a throwaway kind cluster (gap T19c, TODOS.md):
#   1. `helm install` the way deploy/README.md says: namespace and secret first, then
#      the chart; it succeeds only if its post-install hook (migrate) completes against
#      PostgreSQL, which then deletes the hook's Job;
#   2. one scan from the chart's CronJob, with the source on a real PersistentVolumeClaim,
#      finds the one invented value and never prints it;
#   3. `helm upgrade` runs the pre-upgrade migrate hook again and applies the change;
#   4. `helm uninstall` removes the chart's objects and leaves the namespace and secret.
# deploy/k8s-check.sh covers the plain manifests and whether the NetworkPolicy is enforced.
# Uses its own kubeconfig (yours is not touched) and deletes the cluster on exit.
# Invented data only. Needs docker, kind, kubectl and helm.
set -euo pipefail
cd "$(dirname "$0")/.."
CLUSTER="pc-helm-check"
IMAGE="privacy-classifier:kind-check"
NS="privacy-classifier"
CHART="deploy/helm/privacy-scan"

work="$(mktemp -d)"
export KUBECONFIG="$work/kubeconfig"
cleanup() { kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT
k() { kubectl -n "$NS" "$@"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

docker build --build-arg EXTRAS="postgres" -t "$IMAGE" . >/dev/null
kind create cluster --name "$CLUSTER" --wait 180s >/dev/null
kind load docker-image "$IMAGE" --name "$CLUSTER" >/dev/null

echo "== 1. namespace, secret, store and source, then helm install"
kubectl create namespace "$NS" >/dev/null
kubectl label namespace "$NS" pod-security.kubernetes.io/enforce=restricted >/dev/null
python3 -c 'import json, secrets; print(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))' > "$work/keyring.json"
k create secret generic privacy-scan --from-file=keyring.json="$work/keyring.json" \
  --from-literal=store-url='postgresql+psycopg://pii:pii-check-only@postgres:5432/pii' >/dev/null
k apply -f deploy/k8s-check/postgres.yaml >/dev/null
k rollout status deployment/postgres --timeout=180s >/dev/null
pg_ip="$(k get pod -l app=postgres -o jsonpath='{.items[0].status.podIP}')"

# The folder source: a claim on kind's default storage class, written by a pod first.
cat > "$work/source.yaml" <<SOURCE
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: privacy-scan-source, namespace: $NS}
spec:
  accessModes: [ReadWriteOnce]
  resources: {requests: {storage: 64Mi}}
---
apiVersion: v1
kind: Pod
metadata: {name: seed, namespace: $NS}
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext:
    {runAsNonRoot: true, runAsUser: 10001, runAsGroup: 10001, fsGroup: 10001,
     seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: seed
      image: $IMAGE
      imagePullPolicy: IfNotPresent
      command: ["python", "-c", "open('/source/a.txt', 'w').write('Email alex@example.com.\\\\n')"]
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
      volumeMounts: [{name: source, mountPath: /source}]
  volumes: [{name: source, persistentVolumeClaim: {claimName: privacy-scan-source}}]
SOURCE
k apply -f "$work/source.yaml" >/dev/null
k wait --for=jsonpath='{.status.phase}'=Succeeded pod/seed --timeout=180s >/dev/null || fail "seed"
k delete pod seed >/dev/null

cat > "$work/values.yaml" <<VALUES
namespace: {create: false}
image: {tag: kind-check}
secret: {items: [keyring.json]}
model: {enabled: false}
jobFile: |
  version: 1
  name: share
  source:
    kind: fs
    root: /source
networkPolicy:
  egress:
    - to: [{ipBlock: {cidr: $pg_ip/32}}]
      ports: [{protocol: TCP, port: 5432}]
VALUES
helm install privacy-scan "$CHART" -n "$NS" -f "$work/values.yaml" --wait --timeout 5m \
  2>&1 | tee "$work/install.txt" \
  || { k logs job/privacy-scan-migrate --all-containers || true; fail "helm install"; }
if grep -qi 'warning' "$work/install.txt"; then fail "pod security warning"; fi
if k get job privacy-scan-migrate >/dev/null 2>&1; then fail "the migrate hook's Job was kept"; fi

echo "== 2. one scan from the chart's CronJob"
k create job scan-check --from=cronjob/privacy-scan >/dev/null
k wait --for=condition=complete job/scan-check --timeout=240s >/dev/null \
  || { k describe job/scan-check | tail -20; k logs job/scan-check --all-containers || true; fail "scan"; }
k logs job/scan-check -c scan > "$work/scan.json"
cat "$work/scan.json"
grep -q '"status": "completed"' "$work/scan.json" && grep -q '"new_findings": 1' "$work/scan.json" \
  || fail "the scan did not find the one invented value"
if grep -q 'alex@example.com' "$work/scan.json"; then fail "a value left the scanner"; fi
k delete job scan-check >/dev/null

echo "== 3. helm upgrade runs migrate again"
helm upgrade privacy-scan "$CHART" -n "$NS" -f "$work/values.yaml" --set schedule="0 2 * * *" \
  --wait --timeout 5m >/dev/null || fail "helm upgrade"
helm history privacy-scan -n "$NS" -o json | grep -q '"status":"deployed"' || fail "upgrade status"
[ "$(k get cronjob privacy-scan -o jsonpath='{.spec.schedule}')" = "0 2 * * *" ] || fail "upgrade not applied"

echo "== 4. helm uninstall"
helm uninstall privacy-scan -n "$NS" --wait >/dev/null
left="$(k get cronjob,configmap,networkpolicy,job -o name | grep privacy-scan || true)"
echo "left after uninstall: ${left:-nothing}"
[ -z "$left" ] || fail "left behind: $left"
k get secret privacy-scan >/dev/null || fail "the secret was removed"
echo "OK: installed, migrated, scanned, upgraded and uninstalled"
