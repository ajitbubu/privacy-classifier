"""Adapters side by side, scored the same way (gap T80c); trains nothing.

    PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... scripts/compare-adapters \\
        lora-6=artifacts/gliner2-lora-6/final,artifacts/gliner2-lora-6s2/final,... \\
        lora-9=... --release artifacts/gliner2-lora-6/final

A recipe is a name and its adapters, one per training seed. Each adapter is measured on:
the model alone (model corpus tp/fp/fn as evaluate.py --provider scores it, and the benign
corpus's false positives), calibration (how many of the model's scored findings on the span
gold and the benign corpus are right, as eval/calibrate.py counts them), and the whole
pipeline's gates (eval/release_gate.measure), with what regressed against the recorded release
(data/gold/model/results/release.json). Per recipe: the min and median seed, and whether it
meets the adoption rule proposed in docs/plans/2026-11-30-model-training-plan.md: all seeds
pass every gate limit; the median seed (by tp - fp - fn, then calibration) has no regression
and is at least as good as --release on the model alone and on calibration. Counts only.
"""

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pii_app.eval.calibrate import benign_documents, model_findings
from pii_app.eval.evaluate import BENIGN, CLASSES, GATES, MODEL, PARTS, evaluate
from pii_app.eval.release_gate import RECORD, measure, regressions
from pii_app.eval.spans import GOLD_SPANS, load_gold
from pii_app.pipeline import Pipeline

SEEDS = 3  # the adoption rule's number of seeds per recipe


@dataclass
class Measured:
    adapter: str
    model_reference: str | None
    tp: int
    fp: int
    fn: int
    benign_fp: int  # the model alone on the benign corpus
    calibration_right: int
    calibration_total: int
    gates: dict[str, dict[str, Any]]  # release_gate.measure's: value, limit, passed
    regressions: list[str] = field(default_factory=list)  # against the recorded release

    @property
    def net(self) -> int:
        return self.tp - self.fp - self.fn

    @property
    def calibration(self) -> float:
        return self.calibration_right / self.calibration_total if self.calibration_total else 0.0

    @property
    def failing(self) -> list[str]:
        return [name for name, gate in self.gates.items() if not gate["passed"]]


def measure_detector(adapter: str, detector: Any, revision: str | None = None,
                     verifier: Any = None, adjudicator: Any = None,
                     release: dict[str, Any] | None = None) -> Measured:
    """One adapter's measures, from its loaded model detector."""
    import yaml

    gates = yaml.safe_load(GATES.read_text())
    alone = Pipeline(model_detector=detector, model_revision=revision, verifier=verifier,
                     adjudicator=adjudicator)
    alone.detectors = [detector]
    names = {d.name for d in getattr(detector, "detectors", (detector,))}
    found = evaluate(alone, detectors=names, classes=CLASSES, parts=PARTS, **MODEL)
    benign = evaluate(alone, detectors=names, classes=CLASSES, parts=PARTS, **BENIGN)
    scored = model_findings(detector, load_gold(GOLD_SPANS) + benign_documents())
    whole = Pipeline(model_detector=detector, model_revision=revision, verifier=verifier,
                     adjudicator=adjudicator)
    gated = measure(whole, gates)

    def total(result: dict[str, Any], key: str) -> int:
        return sum(m[key] for m in result["metrics"].values())

    return Measured(
        adapter=adapter, model_reference=whole.model_reference,
        tp=total(found, "tp"), fp=total(found, "fp"), fn=total(found, "fn"),
        benign_fp=total(benign, "fp"),
        calibration_right=sum(right for *_, right in scored), calibration_total=len(scored),
        gates=gated["gates"],
        regressions=regressions(gated, release, gates.get("release_regression_tolerance", 0.0)),
    )


def label(adapter: str) -> str:
    """artifacts/gliner2-lora-6s2/final (or /best, gap T83a) -> gliner2-lora-6s2."""
    path = Path(adapter)
    return path.parent.name if path.name in ("final", "best") else path.name


def median_seed(seeds: list[Measured]) -> Measured:
    """The middle seed by tp - fp - fn, then calibration (the lower one for an even count)."""
    ranked = sorted(seeds, key=lambda m: (m.net, m.calibration))
    return ranked[(len(ranked) - 1) // 2]


def verdict(seeds: list[Measured], release: Measured | None) -> list[str]:
    """Why a recipe does not meet the proposed adoption rule; empty when it does."""
    why = []
    if len(seeds) < SEEDS:
        why.append(f"{len(seeds)} seed(s), the rule asks for {SEEDS}")
    for m in seeds:
        if m.failing:
            why.append(f"{label(m.adapter)} fails {', '.join(m.failing)}")
    median = median_seed(seeds)
    why += [f"median seed regressed: {r}" for r in median.regressions]
    if release is None:
        why.append("no --release to compare the model alone and calibration with")
    else:
        if median.net < release.net:
            why.append(f"median seed's model alone {median.net} < release {release.net}")
        if median.calibration < release.calibration:
            why.append(f"median seed's calibration {median.calibration:.3f} < release "
                       f"{release.calibration:.3f}")
    return why


def report(recipes: dict[str, list[Measured]], release: Measured | None) -> str:
    lines = [f"{'adapter':28} {'model alone tp/fp/fn':>21} {'net':>5} {'benign fp':>9} "
             f"{'calibration':>17}  gates"]

    def row(label: str, m: Measured) -> str:
        gates = "pass" if not m.failing else "fail: " + ", ".join(
            f"{name} {m.gates[name]['value']:.3f}" for name in m.failing)
        if m.regressions:
            gates += "; regressed: " + "; ".join(m.regressions)
        calibration = f"{m.calibration_right}/{m.calibration_total} ({m.calibration:.2f})"
        return (f"{label:28} {f'{m.tp} / {m.fp} / {m.fn}':>21} {m.net:5} {m.benign_fp:9} "
                f"{calibration:>17}  {gates}")

    if release is not None:
        lines.append(row("release", release))
    for name, seeds in recipes.items():
        for m in seeds:
            lines.append(row(f"{name} {label(m.adapter)}", m))
    lines.append("")
    for name, seeds in recipes.items():
        median = median_seed(seeds)
        worst = min(seeds, key=lambda m: (m.net, m.calibration))
        lines.append(f"{name}: min net {worst.net}, calibration {min(m.calibration for m in seeds):.2f}; "
                     f"median seed {label(median.adapter)} net {median.net}, "
                     f"calibration {median.calibration:.2f}")
        why = verdict(seeds, release)
        lines.append("  meets the proposed adoption rule" if not why
                     else "  does not meet the proposed adoption rule: " + "; ".join(why))
    return "\n".join(lines)


def _load_and_measure(adapter: str, release: dict[str, Any] | None) -> Measured:
    from pii_app.providers import build_adjudicator, build_model_detector, build_verifier
    from pii_app.settings import load_settings

    if not Path(adapter).is_dir():
        raise SystemExit(f"no adapter directory: {adapter}")
    os.environ["PII_MODEL_ADAPTER_PATH"] = adapter
    settings = load_settings()
    detector = build_model_detector(settings)
    if detector is None:
        raise SystemExit("PII_NER_PROVIDER=none: no model to compare; set PII_NER_PROVIDER "
                         "and PII_MODEL_PATH")
    return measure_detector(adapter, detector, settings.model_revision,
                            build_verifier(settings), build_adjudicator(settings), release)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scripts/compare-adapters")
    parser.add_argument("recipes", nargs="+", metavar="NAME=ADAPTER[,ADAPTER...]")
    parser.add_argument("--release", help="the released adapter, measured the same way")
    parser.add_argument("--json", action="store_true", help="print the measures as JSON")
    args = parser.parse_args(argv)
    recipes: dict[str, list[str]] = {}
    for item in args.recipes:
        name, sep, paths = item.partition("=")
        if not sep or not name or not paths:
            parser.error(f"not NAME=ADAPTER[,ADAPTER...]: {item}")
        recipes[name] = [path for path in paths.split(",") if path]
    record = json.loads(RECORD.read_text()) if RECORD.exists() else None
    done: dict[str, Measured] = {}

    def get(adapter: str) -> Measured:
        key = str(Path(adapter).resolve())
        if key not in done:
            print(f"measuring {adapter}", file=sys.stderr)
            done[key] = _load_and_measure(adapter, record)
        return done[key]

    release = get(args.release) if args.release else None
    measured = {name: [get(path) for path in paths] for name, paths in recipes.items()}
    if args.json:
        print(json.dumps({"release": asdict(release) if release else None,
                          "recipes": {n: [asdict(m) for m in s] for n, s in measured.items()}},
                         indent=1))
    else:
        print(report(measured, release))


if __name__ == "__main__":
    main()
