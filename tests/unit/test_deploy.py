"""Deployment files (Dockerfile, deploy/): the properties the plan asks of
them (gap T16) hold in the files themselves. deploy/smoke.sh and
deploy/k8s-check.sh run them for real, in CI; these checks need no Docker."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from pii_app.jobs.jobs import Job

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
K8S = sorted((DEPLOY / "k8s").glob("*.yaml")) + sorted((DEPLOY / "k8s-check").glob("*.yaml"))


def documents(path: Path) -> list[dict]:
    return [doc for doc in yaml.safe_load_all(path.read_text()) if doc]


def pod_specs():
    """(file, kind, pod spec) of every workload in deploy/k8s and deploy/k8s-check."""
    for path in K8S:
        for doc in documents(path):
            kind = doc.get("kind")
            if kind in ("Job", "Deployment"):
                yield path.name, kind, doc["spec"]["template"]["spec"]
            elif kind == "CronJob":
                yield path.name, kind, doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def test_the_image_runs_as_a_fixed_non_root_user_and_holds_no_model_or_secret():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^USER 10001:10001$", dockerfile, re.M)
    assert "uv sync --frozen" in dockerfile  # exactly the locked versions
    assert re.search(r"^ENTRYPOINT \[\"privacy-scan\"\]$", dockerfile, re.M)
    copied = re.findall(r"^COPY (?!--from)(.+)$", dockerfile, re.M)
    assert copied == ["pyproject.toml uv.lock ./", "src ./src"]  # nothing else goes in
    ignore = [line for line in (ROOT / ".dockerignore").read_text().splitlines()
              if line and not line.startswith("#")]
    assert ignore[0] == "*"  # everything is left out unless listed
    assert [line for line in ignore if line.startswith("!")] == ["!pyproject.toml", "!uv.lock", "!src"]


def test_compose_runs_the_scanner_locked_down_with_no_route_out():
    compose = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    assert compose["networks"]["sinks"] == {"internal": True}
    for name in ("migrate", "scan"):
        service = compose["services"][name]
        assert service["user"] == "10001:10001" and service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["networks"] == ["sinks"]
        assert "ports" not in service
    environment = compose["services"]["scan"]["environment"]
    assert ":?" in environment["PII_NER_PROVIDER"]  # rules-only is never a silent default
    source = next(v for v in compose["services"]["scan"]["volumes"] if ":/source" in v)
    assert source.endswith(":ro")


def test_every_kubernetes_workload_meets_the_restricted_pod_rules():
    specs = list(pod_specs())
    assert {kind for _file, kind, _spec in specs} == {"Job", "CronJob", "Deployment"}
    for file, kind, spec in specs:
        context = spec["securityContext"]
        assert context["runAsNonRoot"] is True, (file, kind)
        assert context["seccompProfile"] == {"type": "RuntimeDefault"}, (file, kind)
        assert spec["automountServiceAccountToken"] is False, (file, kind)
        for container in spec["containers"]:
            security = container["securityContext"]
            assert security["allowPrivilegeEscalation"] is False, (file, container["name"])
            assert security["capabilities"] == {"drop": ["ALL"]}, (file, container["name"])


def test_the_scanner_pods_have_a_read_only_root_and_never_retry():
    for file, kind, spec in pod_specs():
        if kind == "Deployment":
            continue  # the check's disposable PostgreSQL
        assert spec["restartPolicy"] == "Never", file
        assert all(c["securityContext"]["readOnlyRootFilesystem"] is True
                   for c in spec["containers"]), file
    cronjob = next(doc for doc in documents(DEPLOY / "k8s" / "cronjob-scan.yaml"))
    assert cronjob["spec"]["concurrencyPolicy"] == "Forbid"
    assert cronjob["spec"]["jobTemplate"]["spec"]["backoffLimit"] == 0
    mounts = {m["name"]: m for m in
              cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]}
    assert mounts["source"]["readOnly"] is True and mounts["secrets"]["readOnly"] is True


def test_the_network_policy_allows_only_dns_the_store_and_the_sink():
    [policy] = documents(DEPLOY / "k8s" / "networkpolicy.yaml")
    assert policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
    assert "ingress" not in policy["spec"]  # none allowed
    ports = [[(p["protocol"], p["port"]) for p in rule["ports"]] for rule in policy["spec"]["egress"]]
    assert ports == [[("UDP", 53), ("TCP", 53)], [("TCP", 5432)], [("TCP", 443)]]
    selector = policy["spec"]["podSelector"]["matchLabels"]
    labelled = [doc for path in sorted((DEPLOY / "k8s").glob("*.yaml")) for doc in documents(path)
                if doc.get("kind") in ("Job", "CronJob")]
    for doc in labelled:
        template = doc["spec"].get("jobTemplate", doc)["spec"]["template"]
        assert selector.items() <= template["metadata"]["labels"].items(), doc["metadata"]["name"]


def test_the_namespace_enforces_restricted_pod_security():
    [namespace] = documents(DEPLOY / "k8s" / "namespace.yaml")
    assert namespace["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"


def test_the_kustomizations_list_every_manifest():
    base = yaml.safe_load((DEPLOY / "k8s" / "kustomization.yaml").read_text())
    present = {p.name for p in (DEPLOY / "k8s").glob("*.yaml")} - {"kustomization.yaml"}
    assert set(base["resources"]) == present
    overlay = yaml.safe_load((DEPLOY / "k8s-check" / "kustomization.yaml").read_text())
    assert overlay["resources"] == ["../k8s", "postgres.yaml"]


def test_the_job_files_are_valid_jobs():
    example = yaml.safe_load((DEPLOY / "jobs" / "job.example.yaml").read_text())
    assert Job.model_validate(example).source.root == "/source"
    [configmap] = documents(DEPLOY / "k8s" / "configmap-job.yaml")
    assert Job.model_validate(yaml.safe_load(configmap["data"]["job.yaml"])).name == "share"


@pytest.mark.parametrize("script", ["smoke.sh", "k8s-check.sh", "helm-check.sh"])
def test_the_check_scripts_are_runnable_and_clean_up_after_themselves(script):
    path = DEPLOY / script
    assert os.access(path, os.X_OK)
    assert subprocess.run(["bash", "-n", str(path)], capture_output=True).returncode == 0
    text = path.read_text()
    assert "set -euo pipefail" in text and "trap " in text and "mktemp -d" in text
    assert "alex@example.com" in text  # invented data only


@pytest.mark.parametrize("script", ["k8s-check.sh", "helm-check.sh"])
def test_the_cluster_checks_never_touch_the_callers_kubeconfig(script):
    text = (DEPLOY / script).read_text()
    assert 'export KUBECONFIG="$work/kubeconfig"' in text
    assert "kind delete cluster" in text


def test_the_migrate_hook_is_removed_once_it_succeeds():
    """gap T19c: Helm never deletes hooks on uninstall; a succeeded migrate Job would stay."""
    text = (DEPLOY / "helm" / "privacy-scan" / "templates" / "job-migrate.yaml").read_text()
    [line] = [x for x in text.splitlines() if "helm.sh/hook-delete-policy:" in x]
    policy = line.split(":", 1)[1].strip().split(",")
    assert "hook-succeeded" in policy and "before-hook-creation" in policy
    assert "hook-failed" not in policy  # a failed migrate is kept for its logs
