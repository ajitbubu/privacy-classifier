#!/usr/bin/env python3
"""Check the Helm chart against deploy/k8s (plan T19c).

With default values, `helm template` must render the same objects as the plain
manifests, apart from Helm's hook annotations on the migrate Job. Run after
`helm lint deploy/helm/privacy-scan`. Needs helm on PATH and PyYAML.
"""

import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
HOOK = {"helm.sh/hook", "helm.sh/hook-delete-policy"}


def objects(documents) -> dict:
    found = {}
    for doc in documents:
        if not doc:
            continue
        meta = doc.get("metadata", {})
        annotations = {k: v for k, v in meta.get("annotations", {}).items() if k not in HOOK}
        if annotations:
            meta["annotations"] = annotations
        else:
            meta.pop("annotations", None)
        if doc.get("kind") == "ConfigMap":  # compare the job file as data, not text
            doc["data"] = {k: yaml.safe_load(v) for k, v in doc.get("data", {}).items()}
        found[(doc["kind"], meta["name"])] = doc
    return found


def main() -> int:
    rendered = subprocess.run(
        ["helm", "template", "privacy-scan", str(ROOT / "helm" / "privacy-scan")],
        check=True, capture_output=True, text=True).stdout
    chart = objects(yaml.safe_load_all(rendered))
    kustomization = yaml.safe_load((ROOT / "k8s" / "kustomization.yaml").read_text())
    plain = objects(doc for name in kustomization["resources"]
                    for doc in yaml.safe_load_all((ROOT / "k8s" / name).read_text()))
    problems = [f"only in deploy/k8s: {key}" for key in plain.keys() - chart.keys()]
    problems += [f"only in the chart: {key}" for key in chart.keys() - plain.keys()]
    problems += [f"differs: {key}" for key in plain.keys() & chart.keys() if plain[key] != chart[key]]
    for line in problems:
        print(line, file=sys.stderr)
    if not problems:
        print(f"chart matches deploy/k8s ({len(chart)} objects)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
