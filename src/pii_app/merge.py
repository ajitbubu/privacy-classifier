"""Merge step (gap T24): one finding where a model finding and another finding of the
same entity overlap. The loser is dropped.

Order of preference for an overlapping pair:
1. a rule or dictionary finding with evidence beats a model finding;
2. otherwise the longer span;
3. at equal length a rule finding beats a model finding; between two model findings
   the higher score.

Only findings of the same entity are merged (a scan keeps the selected data types after
detection, so a finding must never be dropped for one of another type), and two rule
findings are never merged. Bump MERGE_VERSION on any change to these rules.
"""

import re

from .schema import Detection

MERGE_VERSION = 1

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


def merge(detections: list[Detection]) -> list[Detection]:
    """One segment's detections with the losers of each overlap removed, in the order
    given. Without a model finding nothing is merged."""
    if not any(is_model(item.validation) for item in detections):
        return detections

    def rank(index: int):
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
    return [detections[index] for index in sorted(keep)]
