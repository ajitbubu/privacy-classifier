"""Merge step (gap T24, T37): one finding where a model finding and another finding of the
same entity overlap. The loser is dropped.

Order of preference for an overlapping pair:
1. a rule or dictionary finding with evidence beats a model finding;
2. otherwise the longer span;
3. at equal length a rule finding beats a model finding; between two model findings
   the higher score.

Two rule findings are never merged. Across entities one case only (gap T37): a model
finding on exactly the span of a rule or dictionary finding with evidence is dropped when
it adds nothing to it. That means: the scan keeps the rule finding's data type (a scan
keeps only the selected types, after detection), every policy trait of the model's
entity is one the rule finding's entity has, and the model's entity is not RESTRICTED
where the other is not. Any other finding of another entity is left alone.
Bump MERGE_VERSION on any change to these rules.
"""

import re

from ..policy.policy import ENTITY_TRAITS, RESTRICTED
from ..schema import Detection

MERGE_VERSION = 2

# Strict (ui eng D9, design 7A): "only flags findings confirmed by a checksum or a
# nearby label". Detectors name their evidence in the validation code; format-
# only matches (format_candidate, ipv4_format_valid, structure_plausible_...)
# and model-only results are not evidence.
_EVIDENCE = re.compile(r"checksum_pass|luhn_pass|(?:^|_)label(?:_|$)|column_header")


def is_model(validation: str) -> bool:
    return validation.startswith("model_")


def has_evidence(validation: str) -> bool:
    return (not is_model(validation) and "failed" not in validation
            and _EVIDENCE.search(validation) is not None)


def adds_nothing(entity: str, kept: str) -> bool:
    """gap T37: a finding of `entity` beside one of `kept` on the same value carries no
    policy trait and no tier the kept one lacks."""
    return (entity in ENTITY_TRAITS and kept in ENTITY_TRAITS
            and ENTITY_TRAITS[entity] <= ENTITY_TRAITS[kept]
            and (entity not in RESTRICTED or kept in RESTRICTED))


def merge(detections: list[Detection], selected: set[str] | None = None) -> list[Detection]:
    """One segment's detections with the losers of each overlap removed, in the order
    given. Without a model finding nothing is merged. selected: the data types the scan
    keeps (None: all of them)."""
    if not any(is_model(item.validation) for item in detections):
        return detections

    def rank(index: int) -> tuple[bool, int, bool, float, int]:
        item = detections[index]
        model = is_model(item.validation)
        return (not has_evidence(item.validation), -(item.end - item.start), model,
                -(item.score or 0.0), index)

    kept: dict[str, list[Detection]] = {}
    keep: list[int] = []
    for index in sorted(range(len(detections)), key=rank):
        item = detections[index]
        model = is_model(item.validation)
        winners = kept.setdefault(item.entity, [])
        if any(other.start < item.end and item.start < other.end
               and (model or is_model(other.validation)) for other in winners):
            continue
        winners.append(item)
        keep.append(index)
    merged = [detections[index] for index in sorted(keep)]
    # gap T37: a rule finding with evidence, kept by this scan, on exactly the same span.
    certain: dict[tuple[int, int], list[str]] = {}
    for item in merged:
        if has_evidence(item.validation) and (selected is None or item.entity in selected):
            certain.setdefault((item.start, item.end), []).append(item.entity)
    return [item for item in merged
            if not (is_model(item.validation)
                    and any(kept != item.entity and adds_nothing(item.entity, kept)
                            for kept in certain.get((item.start, item.end), ())))]
