"""The column classifier (gap T46; engine plan R-DET-8): which data types a database column
holds, from its name, its declared type and the rows read from it, used as a prior when
review-band model findings are settled (R-DET-7 step 1; resolve.py).

A column is labelled with a data type when:
- values: at least COLUMN_HIT_RATIO of its non-null cells read hold a settled finding of that
  type (rules with evidence, or the model at or above its threshold; a review-band finding
  never labels a column, so the prior cannot vouch for itself), or
- name: its name matches the data type (connectors/sql.py NAME_RULES, as metadata_only mode
  uses them) and at least one cell read holds a settled finding of that type.
- declared type: a BOOLEAN column is never labelled.

The cells read are the connector's (a sample of `sample_rows`, or every row in full mode).
Labels are kept with the asset (`column_labels`) and never lower a finding's tier: they
only settle review-band findings of the same type in the same column.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from ..schema import StoredFinding

COLUMN_HIT_RATIO = 0.3
NEVER_LABELLED = {"BOOLEAN"}


def column_of(item: StoredFinding) -> str | None:
    """The column a table finding sits in: its structural path is sql/<column>."""
    head, _, column = item.structural_path.partition("/")
    return column if head == "sql" and column else None


def classify_columns(findings: list[StoredFinding], profile: dict[str, dict[str, Any]],
                     settled: Callable[[str], bool]) -> dict[str, list[str]]:
    """Column -> data types, sorted. profile: column -> {"type", "non_null", "name_entities"};
    settled: whether a finding's validation code counts as settled."""
    rows: dict[tuple[str, str], set[str]] = defaultdict(set)  # (column, entity) -> segments
    for item in findings:
        column = column_of(item)
        if column in profile and settled(item.validation):
            rows[(column, item.entity)].add(item.segment_id)
    counts = {key: len(segments) for key, segments in rows.items()}
    return classify_column_counts(counts, profile)


def merge_column_profiles(profiles: Iterable[Mapping[str, Mapping[str, Any]]]
                           ) -> dict[str, dict[str, Any]]:
    """Combine per-partition column evidence without averaging away denominators.

    A column's ``non_null`` count is additive. Name priors are a union, and a declared-type
    conflict becomes MIXED (BOOLEAN remains excluded if any partition reports BOOLEAN).
    """
    merged: dict[str, dict[str, Any]] = {}
    for profile in profiles:
        for column, evidence in profile.items():
            count = evidence.get("non_null", 0)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError("invalid_column_evidence")
            names = evidence.get("name_entities", ())
            if not isinstance(names, (list, tuple, set)) or any(
                    not isinstance(name, str) for name in names):
                raise ValueError("invalid_column_evidence")
            declared_type = evidence.get("type")
            current = merged.get(column)
            if current is None:
                merged[column] = {"type": declared_type, "non_null": count,
                                  "name_entities": set(names)}
            else:
                current["non_null"] += count
                current["name_entities"].update(names)
                if declared_type != current["type"]:
                    current["type"] = ("BOOLEAN" if "BOOLEAN" in
                                        (declared_type, current["type"]) else "MIXED")
    return {column: {**evidence, "name_entities": sorted(evidence["name_entities"])}
            for column, evidence in sorted(merged.items())}


def classify_column_counts(counts: Mapping[tuple[str, str], int],
                           profile: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    """Apply the existing hit-ratio and name-prior rules to reduced partition counts."""
    labels: dict[str, set[str]] = defaultdict(set)
    for (column, entity), hits in counts.items():
        about = profile.get(column)
        if about is None:
            continue
        denominator = about.get("non_null")
        if (isinstance(denominator, bool) or not isinstance(denominator, int)
                or denominator <= 0 or hits <= 0):
            continue
        if about.get("type") in NEVER_LABELLED:
            continue
        if hits / denominator >= COLUMN_HIT_RATIO \
                or entity in about.get("name_entities", ()):
            labels[column].add(entity)
    return {column: sorted(entities) for column, entities in sorted(labels.items())}
