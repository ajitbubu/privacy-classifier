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
    assert copied == [  # nothing else goes in: the Python project and the web UI's sources
        "web/package.json web/package-lock.json ./",
        "web/tsconfig.json web/vite.config.ts web/index.html ./",
        "web/public ./public", "web/src ./src", "scripts/check-bundle.mjs /src/scripts/",
        "pyproject.toml uv.lock ./", "src ./src",
        # gap T53: JTOpen's licence and notice (two text files), kept only with EXTRAS ibmi
        "deploy/third_party/jtopen /tmp/jtopen"]
    ignore = [line for line in (ROOT / ".dockerignore").read_text().splitlines()
              if line and not line.startswith("#")]
    assert ignore[0] == "*"  # everything is left out unless listed
    assert [line for line in ignore if line.startswith("!")] == [
        "!pyproject.toml", "!uv.lock", "!src", "!web/package.json", "!web/package-lock.json",
        "!web/tsconfig.json", "!web/vite.config.ts", "!web/index.html", "!web/public",
        "!web/src", "!scripts/check-bundle.mjs", "!deploy/third_party"]
    assert sorted(p.name for p in (ROOT / "deploy/third_party").rglob("*") if p.is_file()) == [
        "LICENSE", "NOTICE"]


# gap T53: Java and JTOpen only with EXTRAS ibmi; the jar pinned and checked during the build.
def test_jtopen_is_pinned_checked_and_only_in_an_ibmi_image():
    runtime = re.split(r"^FROM ", (ROOT / "Dockerfile").read_text(), flags=re.M)[-1]
    sha = re.search(r"^ARG JTOPEN_SHA256=([0-9a-f]{64})$", runtime, re.M)
    version = re.search(r"^ARG JTOPEN_VERSION=(\d+\.\d+\.\d+)$", runtime, re.M)
    assert sha and version
    branch = runtime.split('*" ibmi "*)', 1)[1].split(";;", 1)[0]
    assert "default-jre-headless" in branch and "jt400-${JTOPEN_VERSION}.jar" in branch
    assert 'echo "${JTOPEN_SHA256}  /opt/jtopen/jt400.jar" | sha256sum -c -' in branch
    assert "java" not in runtime.split('case " ${EXTRAS} " in', 1)[0].split("RUN apt-get", 1)[1]
    notice = (ROOT / "deploy/third_party/jtopen/NOTICE").read_text()
    assert sha.group(1) in notice and f"Version:  {version.group(1)}" in notice
    licence = (ROOT / "deploy/third_party/jtopen/LICENSE").read_text()
    assert licence.startswith("IBM Public License Version 1.0")
    assert "jury trial in any resulting litigation." in licence
    from pii_app.connectors.db2i import DEFAULT_JAR
    from pii_app.jobs.jobs import Db2iSource

    assert DEFAULT_JAR == "/opt/jtopen/jt400.jar" == Db2iSource.model_fields["driver_jar"].default


def test_the_image_holds_the_built_ui_and_no_node():
    """serve S5: the UI is built in its own stage, checked for inline script, and only
    its output is copied into the image; the runtime has no Node."""
    dockerfile = (ROOT / "Dockerfile").read_text()
    stages = re.split(r"^FROM ", dockerfile, flags=re.M)[1:]
    assert [stage.split()[0] for stage in stages] == ["${NODE_IMAGE}", "${PYTHON_IMAGE}",
                                                       "${PYTHON_IMAGE}"]
    web, runtime = stages[0], stages[-1]
    assert "npm ci" in web and "npm run build" in web and "npm run check:bundle" in web
    assert "COPY --from=web /src/web/dist /opt/pii-ui" in runtime
    assert "PII_UI_DIR=/opt/pii-ui" in runtime
    assert "node" not in runtime.lower().replace("node_image", "")


def test_compose_runs_the_upload_product_over_https_locked_down():
    """serve S5: the API serves the UI over TLS on the only published port; migrate has no
    network, the worker only the sources network and no port; every required setting is
    required. gap T79: one project, every service in it."""
    compose = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    assert compose["name"] == "privacy-classifier"
    services = compose["services"]
    app = {name: s for name, s in services.items() if "profiles" not in s}
    assert set(app) == {"migrate", "api", "worker"}
    for name, service in app.items():
        assert service["user"] == "10001:10001" and service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        environment = service["environment"]
        for setting in ("PII_NER_PROVIDER", "PII_UI_HOSTS"):
            assert ":?" in environment[setting], (name, setting)
        assert "PII_UI_API_KEY" not in environment  # serve D3
        # gap T59: the folder picker sees only the read-only /scan mount, never the container
        assert environment["PII_SCAN_ROOTS"] == "/scan"
        assert any(v.endswith(":/scan:ro") for v in service["volumes"]), name
        assert {"storage_key", "hmac_keyring", "api_keys", "source_key"} <= set(service["secrets"])
    assert services["migrate"]["network_mode"] == "none" and "ports" not in services["migrate"]
    assert services["worker"]["networks"] == ["sources"] and "ports" not in services["worker"]
    api_service = services["api"]
    assert api_service["entrypoint"] == ["uvicorn"]
    command = api_service["command"]
    assert command[:2] == ["pii_app.server:create_app", "--factory"]
    assert command[command.index("--ssl-certfile") + 1] == "/run/secrets/tls_cert"
    assert command[command.index("--ssl-keyfile") + 1] == "/run/secrets/tls_key"
    assert "--no-access-log" in command
    assert api_service["ports"] == ["${PII_HTTPS_PORT:-8443}:8443"]
    assert "PII_UI_ALLOW_HTTP" not in api_service["environment"]
    assert "network_mode" not in api_service
    # serve S7: trusts forwarded headers only from the proxy the operator names.
    assert command[command.index("--forwarded-allow-ips") + 1] == "${PII_FORWARDED_ALLOW_IPS:-127.0.0.1}"


# gap T79: the scanner and the test databases are profiles of the same project; each part
# keeps its own store; the test databases listen on loopback only
def test_compose_keeps_the_scanner_and_test_databases_apart_in_profiles():
    compose = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    services = compose["services"]
    assert services["scanner"]["profiles"] == services["scanner-migrate"]["profiles"] == ["scanner"]
    assert any(v.startswith("scanner-store:") for v in services["scanner"]["volumes"])
    assert not any(v.startswith("store:") for v in services["scanner"]["volumes"])
    tests = {name: s for name, s in services.items() if name.startswith("test-")}
    assert set(tests) == {"test-postgres", "test-mysql", "test-mariadb", "test-mongodb",
                          "test-mssql", "test-oracle"}
    for name, service in tests.items():
        assert service["profiles"] in (["test-db"], ["test-oracle"]), name
        assert all(port.startswith("127.0.0.1:") for port in service["ports"]), name
    assert not (DEPLOY / "compose.upload.yaml").exists()  # folded into compose.yaml


# gap T79: the released model is the base model and a LoRA adapter, which loads through peft:
# the model extra the image installs carries it (it was only in the train extra)
def test_the_model_extra_can_load_the_adapter():
    import tomllib

    extras = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["optional-dependencies"]
    assert any(item.startswith("peft") for item in extras["gliner2"])
    assert '"gliner2 postgres"' in (ROOT / "Dockerfile").read_text()  # the default image has it


@pytest.mark.parametrize("name", ["nginx.conf", "Caddyfile"])
def test_the_proxy_examples_keep_tls_and_the_host_on_both_sides(name):
    """serve S7: the proxy ends the browser's TLS and forwards to the API's https port,
    verifying its certificate; the Host header the API checks is the browser's. deploy/smoke.sh
    runs both files in front of the stack."""
    text = (DEPLOY / "proxy" / name).read_text()
    assert "https://127.0.0.1:8443" in text and "http://127.0.0.1" not in text
    if name == "nginx.conf":
        assert "proxy_ssl_verify on;" in text and "proxy_ssl_trusted_certificate" in text
        assert "proxy_set_header Host $http_host;" in text
        assert "proxy_set_header X-Forwarded-Proto https;" in text
        assert "$proxy_add_x_forwarded_for" in text
    else:
        assert "tls_trust_pool file" in text and "tls_insecure_skip_verify" not in text
        assert "header_up Host" not in text  # Caddy keeps the browser's Host by default
    smoke = (DEPLOY / "smoke.sh").read_text()
    assert f"deploy/proxy/{name}" in smoke


def test_compose_runs_the_scanner_locked_down_with_no_route_out():
    compose = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    assert compose["networks"]["sinks"] == {"internal": True}
    for name in ("scanner-migrate", "scanner"):
        service = compose["services"][name]
        assert service["user"] == "10001:10001" and service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["networks"] == ["sinks"]
        assert "ports" not in service
    environment = compose["services"]["scanner"]["environment"]
    assert ":?" in environment["PII_NER_PROVIDER"]  # rules-only is never a silent default
    source = next(v for v in compose["services"]["scanner"]["volumes"] if ":/source" in v)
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
