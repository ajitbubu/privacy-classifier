"""The regulatory coverage matrix (gap T85): which data types answer each category a regulation
names, and how far each is detected.

    .venv/bin/python -m pii_app.eval.regulatory      # the matrix, then a status count per framework

data/regulatory/coverage.yaml lists (framework, category) rows, each with entities and a status:

- measured: detected, and every entity has MEASURED_MIN gold examples or more
- detected: a detector emits every entity; not (yet) measured on enough gold
- keyword: a keyword or zero-shot model label notes the topic; not linked to a person
- planned: not detected yet; names the task that will add it
- out_of_reach: not detectable from text alone; names the task or decision that says so

problems() lists every row that claims more than the code and the gold show; a unit test holds it
empty, so a category can never silently lose its detector. A tool for the repository checkout: an
installed package has no data/. Counts only: no document text or value is read or printed.
"""

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..policy.policy import ENTITY_TRAITS

ROOT = Path(__file__).resolve().parents[3]  # the repository
COVERAGE = ROOT / "data" / "regulatory" / "coverage.yaml"
DETECTORS = ROOT / "src" / "pii_app" / "detectors"
GOLD_FILES = (ROOT / "data" / "gold" / "rules" / "gold.json",
              ROOT / "data" / "gold" / "model" / "gold.json",
              ROOT / "data" / "gold" / "sensitive" / "gold.json")
STATUSES = ("measured", "detected", "keyword", "planned", "out_of_reach")
NEEDS_DETECTOR = {"measured", "detected", "keyword"}
NEEDS_TASK = {"planned", "out_of_reach"}
MEASURED_MIN = 20
_QUOTED = re.compile(r"""["']([A-Z][A-Z0-9_]{2,})["']""")


@dataclass(frozen=True)
class Category:
    framework: str
    category: str
    entities: tuple[str, ...]
    status: str
    task: str | None
    note: str


def load_matrix(path: Path = COVERAGE) -> list[Category]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8"))["categories"]
    return [Category(row["framework"], row["category"], tuple(row["entities"]), row["status"],
                     row.get("task"), row.get("note", "")) for row in rows]


def emitted_entities() -> set[str]:
    """Entity names a detector can emit: quoted upper-case names in the detector modules and the
    `entity:` values of the country packs. A superset (other quoted constants match too), which
    is enough to show that an entity has some detector."""
    found: set[str] = set()
    for module in DETECTORS.glob("*.py"):
        found |= set(_QUOTED.findall(module.read_text(encoding="utf-8")))
    for pack in DETECTORS.glob("packs/*.yaml"):
        for rule in (yaml.safe_load(pack.read_text(encoding="utf-8")) or {}).get("rules", []):
            found.add(rule["entity"])
    return found


def gold_counts() -> Counter[str]:
    counts: Counter[str] = Counter()
    for path in GOLD_FILES:
        if path.exists():
            gold = json.loads(path.read_text(encoding="utf-8"))
            counts.update(entity for items in gold.values() for entity, *_ in items)
    return counts


def problems(matrix: list[Category], emitted: set[str], counts: Counter[str]) -> list[str]:
    found = []
    for row in matrix:
        where = f"{row.framework} {row.category}"
        if row.status not in STATUSES:
            found.append(f"{where}: unknown status {row.status}")
            continue
        if row.status in NEEDS_TASK:
            if not row.task:
                found.append(f"{where}: {row.status} needs a task")
            continue
        for entity in row.entities:
            if entity not in ENTITY_TRAITS:
                found.append(f"{where}: {entity} is not a policy entity")
            if row.status in NEEDS_DETECTOR and entity not in emitted:
                found.append(f"{where}: {entity} has no detector")
            if row.status == "measured" and counts[entity] < MEASURED_MIN:
                found.append(f"{where}: {entity} has {counts[entity]} gold, "
                             f"measured needs {MEASURED_MIN}")
    return found


def main(argv: list[str] | None = None) -> int:
    del argv  # no options
    matrix = load_matrix()
    for row in matrix:
        task = f" [{row.task}]" if row.task else ""
        print(f"{row.framework:18} {row.status:12} {row.category}{task}: {', '.join(row.entities)}")
    print()
    for framework in dict.fromkeys(row.framework for row in matrix):
        tally = Counter(row.status for row in matrix if row.framework == framework)
        print(f"{framework:18} " + ", ".join(f"{s} {tally[s]}" for s in STATUSES if tally[s]))
    issues = problems(matrix, emitted_entities(), gold_counts())
    for issue in issues:
        print(f"problem: {issue}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
