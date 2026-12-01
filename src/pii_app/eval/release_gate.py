"""The release gate with the model loaded (gap T66).

    PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... scripts/release-gate   # measure, compare, record
    scripts/release-gate --accept "why this trade-off is wanted"         # record despite a failure
    python -m pii_app.eval.release_gate --check                          # no model: is a run on file?
    scripts/release-gate --dry-run                                       # measure and compare; record nothing

User decisions 2026-11-28 (gap T66): both, phased, and a local script (CI has no model).

- A release fails on a regression against the last recorded release
  (data/gold/model/results/release.json): high-risk recall or precision lower, or the benign
  flag rate or the family F1 gap higher, by more than `release_regression_tolerance`; or more
  false positives on the benign corpus than before (a count: no tolerance).
- The fixed limits in config/eval_gates.yaml are printed. Each becomes blocking once it has
  passed in a recorded release (it may not fail again), and all of them from
  `release_limits_enforced_from` (a date) when it is set.
- A passing run writes the record: model reference, measures, the limits passed so far and
  a fingerprint of what the measures depend on (FINGERPRINTED). `--accept "reason"` records a
  failing run, with the reason and what failed kept in the file.
- `--check` needs no model: it fails when the fingerprint of the checkout differs from the
  record's, so a detection change cannot ship without a gate run (deploy/smoke.sh, CI).

Measured with the whole pipeline (rules and model, as a scan runs), on the model corpus and
the benign corpus, as `evaluate --provider --gates` measures. Counts and rates only: no
document text or value is printed or recorded.
"""

import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from pii_app.eval.evaluate import (
    GATES,
    MODEL_RESULTS,
    ROOT,
    check_gates,
    gate_inputs,
    model_pipeline,
)
from pii_app.pipeline import Pipeline

RECORD = MODEL_RESULTS / "release.json"
# What the measures depend on: the detection core, the scoring, the gates and both corpora.
# Extraction is left out: the corpora are plain text (gap T66).
FINGERPRINTED = (
    "src/pii_app/detectors/*.py", "src/pii_app/detectors/packs/*.yaml",  # gap T85 slice
    "src/pii_app/resolution/*.py", "src/pii_app/policy/policy.py",
    "src/pii_app/pipeline.py", "src/pii_app/audit/normalize.py", "src/pii_app/eval/evaluate.py",
    "config/eval_gates.yaml", "data/gold/model/gold.json", "data/gold/model/corpus/**/*",
    "data/benign/gold.json", "data/benign/corpus/**/*",
)
HIGHER_IS_BETTER = {"recall_high_risk_min", "precision_all_min"}


def fingerprint(root: Path = ROOT) -> str:
    """SHA-256 over the fingerprinted files' relative paths and bytes, in path order."""
    paths = sorted({path for pattern in FINGERPRINTED for path in root.glob(pattern)
                    if path.is_file() and "__pycache__" not in path.parts})
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def measure(pipeline: Pipeline, gates: dict[str, Any]) -> dict[str, Any]:
    """The gate measures for this pipeline: each fixed gate's value, limit and pass, and the
    benign corpus's false positives and flagged documents."""
    found, benign = gate_inputs(pipeline)
    return {
        "model_reference": pipeline.model_reference,
        "gates": {name: {"value": value, "limit": limit, "passed": passed}
                  for name, value, limit, passed in check_gates(found, benign, gates)},
        "benign_false_positives": sum(m["fp"] for m in benign["metrics"].values()),
        "benign_documents_flagged": benign["documents_flagged"],
        "documents": {"model": found["documents"], "benign": benign["documents"]},
    }


def regressions(now: dict[str, Any], before: dict[str, Any] | None, tolerance: float) -> list[str]:
    """What got worse than the recorded release, in words with the numbers."""
    if before is None:
        return []  # the first release: nothing to compare with
    found = []
    for name, was in before["gates"].items():
        old, new = was["value"], now["gates"].get(name, {}).get("value")
        if old is None:
            continue
        if new is None:
            found.append(f"{name}: was {old:.2f}, now not measured")
        elif (new < old - tolerance) if name in HIGHER_IS_BETTER else (new > old + tolerance):
            found.append(f"{name}: {old:.2f} -> {new:.2f}")
    if now["benign_false_positives"] > before["benign_false_positives"]:
        found.append(f"benign false positives: {before['benign_false_positives']} -> "
                     f"{now['benign_false_positives']}")
    return found


def blocking_limits(now: dict[str, Any], before: dict[str, Any] | None,
                    enforced_from: date | None, today: date) -> list[str]:
    """The fixed limits failing now that may not fail: passed in a recorded release, or all
    of them once the enforcement date has come."""
    ever = set(before.get("limits_passed", [])) if before else set()
    everything = enforced_from is not None and today >= enforced_from
    return [name for name, gate in now["gates"].items()
            if not gate["passed"] and (everything or name in ever)]


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.exists() else None


def check(root: Path = ROOT, record: Path = RECORD) -> tuple[bool, str]:
    """--check: (ok, message). No model is loaded."""
    held = _load(record)
    if held is None:
        return False, "no release recorded: run scripts/release-gate with the model"
    if held.get("fingerprint") != fingerprint(root):
        return False, ("the detection code, scoring, gates or corpora changed since the last "
                       f"release ({held.get('recorded')}): run scripts/release-gate with the model")
    return True, f"release gate on file: {held.get('recorded')}, {held.get('model_reference')}"


def gate(pipeline: Pipeline, *, accept: str | None = None, today: date | None = None,
         record: Path = RECORD, root: Path = ROOT, dry_run: bool = False) -> bool:
    """Measure, compare with the recorded release, print, and record when it passes (or is
    accepted). True when the release may go ahead."""
    import yaml

    today = today or date.today()
    settings = yaml.safe_load(GATES.read_text())
    tolerance = float(settings.get("release_regression_tolerance", 0.0))
    enforced = settings.get("release_limits_enforced_from")
    enforced_from = date.fromisoformat(str(enforced)) if enforced else None
    before = _load(record)
    now = measure(pipeline, settings)
    worse = regressions(now, before, tolerance)
    blocked = blocking_limits(now, before, enforced_from, today)

    print(f"release gate for {now['model_reference']} "
          f"(model corpus {now['documents']['model']} docs, benign {now['documents']['benign']})")
    print(f"  compared with: {before['recorded'] + ', ' + str(before['model_reference']) if before else 'nothing (first release)'}")
    for name, g in now["gates"].items():
        shown = "not measured" if g["value"] is None else f"{g['value']:.2f}"
        state = "pass" if g["passed"] else ("FAIL, blocking" if name in blocked else "fail, known gap")
        print(f"  {name:26} {shown:>12}   limit {g['limit']:.2f}   {state}")
    print(f"  benign false positives: {now['benign_false_positives']}; benign documents flagged: "
          f"{now['benign_documents_flagged']} of {now['documents']['benign']}")
    for line in worse:
        print(f"  REGRESSION  {line}")
    passed = not worse and not blocked
    if dry_run:  # gap T67: a candidate model is compared without becoming the release
        print(f"release gate: {'would PASS' if passed else 'would FAIL'} (dry run: nothing recorded)")
        return passed
    if not passed and not accept:
        print("release gate: FAIL (nothing recorded; --accept \"reason\" records a wanted trade-off)")
        return False

    limits = sorted(set(before.get("limits_passed", []) if before else [])
                    | {name for name, g in now["gates"].items() if g["passed"]})
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({
        **now, "recorded": today.isoformat(), "fingerprint": fingerprint(root),
        "limits_passed": limits,
        "accepted": None if passed else {"reason": accept, "regressions": worse, "blocking": blocked},
    }, indent=1, sort_keys=True) + "\n")
    print(f"release gate: {'PASS' if passed else 'ACCEPTED'}; recorded {record.relative_to(root)}"
          " (commit it with the change)")
    return True


def main() -> None:
    if "--check" in sys.argv:
        ok, message = check()
        print(message)
        raise SystemExit(0 if ok else 1)
    accept = None
    if "--accept" in sys.argv:
        position = sys.argv.index("--accept")
        accept = sys.argv[position + 1].strip() if position + 1 < len(sys.argv) else ""
        if not accept:
            raise SystemExit('--accept needs a reason: --accept "why this trade-off is wanted"')
    pipeline = model_pipeline("the release gate measures the model: set PII_NER_PROVIDER and "
                              "PII_MODEL_PATH (rules-only numbers are never recorded as a release)")
    raise SystemExit(0 if gate(pipeline, accept=accept, dry_run="--dry-run" in sys.argv) else 1)


if __name__ == "__main__":
    main()
