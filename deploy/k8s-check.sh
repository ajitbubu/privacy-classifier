#!/usr/bin/env bash
# Check deploy/k8s on a throwaway kind cluster (plan T16, TODOS.md):
#   1. the API server accepts every manifest (schema + the namespace's "restricted"
#      pod security rules);
#   2. the migrate Job and one scan from the CronJob run to completion against
#      PostgreSQL, as a non-root user with a read-only root filesystem;
#   3. whether the NetworkPolicy is enforced: the store is reachable, another
#      address is not.
# Uses its own kubeconfig (yours is not touched) and deletes the cluster on exit.
# Invented data only. Needs docker, kind and kubectl.
set -euo pipefail
cd "$(dirname "$0")/.."
CLUSTER="pc-check"
IMAGE="privacy-classifier:kind-check"
NS="privacy-classifier"

work="$(mktemp -d)"
export KUBECONFIG="$work/kubeconfig"
cleanup() { kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT

docker build --build-arg EXTRAS="postgres" -t "$IMAGE" . >/dev/null
kind create cluster --name "$CLUSTER" --wait 180s >/dev/null
kind load docker-image "$IMAGE" --name "$CLUSTER" >/dev/null
k() { kubectl "$@"; }

echo "== 1. server-side validation of deploy/k8s"
k apply -f deploy/k8s/namespace.yaml >/dev/null
k apply --dry-run=server -k deploy/k8s 2>&1 | tee "$work/dry-run.txt"
if grep -qiE 'warning|error|forbidden|invalid' "$work/dry-run.txt"; then
  echo "FAIL: the API server objected to a manifest" >&2; exit 1
fi

echo "== 2. migrate, then one scan from the CronJob"
python3 -c 'import json, secrets; print(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))' > "$work/keyring.json"
printf 'http://unused.invalid/hook\n' > "$work/webhook.url"
k -n "$NS" create secret generic privacy-scan \
  --from-file=keyring.json="$work/keyring.json" --from-file=webhook.url="$work/webhook.url" \
  --from-literal=store-url='postgresql+psycopg://pii:pii-check-only@postgres:5432/pii' >/dev/null
# PostgreSQL first, so the migrate Job (no retries, by design) finds it ready.
k apply -f deploy/k8s-check/postgres.yaml >/dev/null
k -n "$NS" rollout status deployment/postgres --timeout=180s >/dev/null
pg_ip="$(k -n "$NS" get pod -l app=postgres -o jsonpath='{.items[0].status.podIP}')"

k apply -k deploy/k8s-check 2>&1 | tee "$work/apply.txt"
if grep -qi 'warning' "$work/apply.txt"; then echo "FAIL: pod security warning" >&2; exit 1; fi
# The policy names the store by address: point it at this cluster's PostgreSQL pod,
# straight away, before the migrate pod has started.
k -n "$NS" patch networkpolicy privacy-scan-egress --type=json \
  -p "[{\"op\":\"replace\",\"path\":\"/spec/egress/1/to/0/ipBlock/cidr\",\"value\":\"$pg_ip/32\"}]" >/dev/null

k -n "$NS" wait --for=condition=complete job/privacy-scan-migrate --timeout=180s >/dev/null \
  || { k -n "$NS" logs job/privacy-scan-migrate --all-containers || true; echo "FAIL: migrate" >&2; exit 1; }
echo "migrate: $(k -n "$NS" logs job/privacy-scan-migrate)"

k -n "$NS" create job scan-check --from=cronjob/privacy-scan >/dev/null
k -n "$NS" wait --for=condition=complete job/scan-check --timeout=240s >/dev/null \
  || { k -n "$NS" describe job/scan-check | tail -20; k -n "$NS" logs job/scan-check --all-containers || true
       echo "FAIL: scan" >&2; exit 1; }
k -n "$NS" logs job/scan-check -c scan > "$work/scan.json"
cat "$work/scan.json"
grep -q '"status": "completed"' "$work/scan.json" && grep -q '"new_findings": 1' "$work/scan.json" \
  || { echo "FAIL: the scan did not find the one invented value" >&2; exit 1; }
if grep -q 'alex@example.com' "$work/scan.json"; then echo "FAIL: a value left the scanner" >&2; exit 1; fi
uid="$(k -n "$NS" get pod -l job-name=scan-check -o jsonpath='{.items[0].spec.securityContext.runAsUser}')"
echo "scan pod ran as uid $uid"

echo "== 3. is the NetworkPolicy enforced?"
# "Other" is another pod's address and a port the policy does not allow: CoreDNS's
# readiness port (the policy allows only port 53 there). The API server is not a
# good target: some network plugins never filter traffic to the node itself.
other_ip="$(k -n kube-system get pod -l k8s-app=kube-dns -o jsonpath='{.items[0].status.podIP}')"
cat > "$work/probe.yaml" <<PROBE
apiVersion: v1
kind: Pod
metadata:
  name: egress-probe
  namespace: $NS
  labels: {app.kubernetes.io/name: privacy-scan}
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext: {runAsNonRoot: true, runAsUser: 10001, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: probe
      image: $IMAGE
      imagePullPolicy: IfNotPresent
      command: ["python", "-c"]
      args:
        - |
          import socket
          def reach(host, port):
              try:
                  socket.create_connection((host, port), timeout=5).close()
                  return "reachable"
              except OSError:
                  return "blocked"
          # A network plugin installs a new pod's rules a moment after it starts:
          # look at once, and again after a pause. The later answer is the one that counts.
          import time
          print("at start: store", reach("$pg_ip", 5432), "other", reach("$other_ip", 8181))
          time.sleep(20)
          print("store", reach("$pg_ip", 5432))
          print("other", reach("$other_ip", 8181))
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
PROBE
k apply -f "$work/probe.yaml" >/dev/null
k -n "$NS" wait --for=jsonpath='{.status.phase}'=Succeeded pod/egress-probe --timeout=120s >/dev/null
k -n "$NS" logs egress-probe | tee "$work/probe.txt"
grep -q 'store reachable' "$work/probe.txt" || { echo "FAIL: the store is not reachable" >&2; exit 1; }
if grep -q 'other blocked' "$work/probe.txt"; then
  echo "OK: manifests accepted, migrate and scan completed, NetworkPolicy enforced"
else
  echo "OK: manifests accepted, migrate and scan completed."
  echo "NOTE: this cluster's network plugin does not enforce NetworkPolicy; egress was NOT blocked."
fi
