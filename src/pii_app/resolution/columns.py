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
from collections.abc import Callable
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
    labels: dict[str, set[str]] = defaultdict(set)
    for (column, entity), segments in rows.items():
        about = profile[column]
        if about.get("type") in NEVER_LABELLED or not about.get("non_null"):
            continue
        if len(segments) / about["non_null"] >= COLUMN_HIT_RATIO \
                or entity in about.get("name_entities", ()):
            labels[column].add(entity)
    return {column: sorted(entities) for column, entities in sorted(labels.items())}
