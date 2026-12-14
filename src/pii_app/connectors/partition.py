"""Provider contract for durable, snapshot-consistent partition reads.

Declaring a plan does not enable partitioning by itself. The capability gate and the plan's
coverage, disjointness, and snapshot evidence are checked before the ledger may admit work.
Current SAP connectors do not implement this contract.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from ..schema import Document
from .base import AssetRef

_OPAQUE_ID = re.compile(r"^[a-f0-9]{64}$")


@dataclass(frozen=True)
class PartitionSpec:
    """One provider-defined, disjoint read scope. The scope is encrypted before persistence."""

    partition_id: str
    descriptor: dict[str, Any]


@dataclass(frozen=True)
class PartitionPlan:
    """A complete provider enumeration tied to one immutable source consistency context."""

    plan_version: str
    consistency_id: str
    partitions: tuple[PartitionSpec, ...]
    complete_enumeration: bool
    disjoint: bool
    snapshot_consistent: bool


@dataclass(frozen=True)
class PartitionChunk:
    """A bounded page from one partition; only the final chunk carries settled evidence."""

    documents: tuple[Document, ...]
    checkpoint: str | None
    consistency_id: str
    complete: bool = False
    coverage: dict[str, Any] | None = None
    table_profile: dict[str, dict[str, Any]] | None = None


class PartitionedReader(Protocol):
    """Optional connector extension used by the ledger partition coordinator."""

    def plan_partitions(self, ref: AssetRef) -> PartitionPlan: ...

    def read_partition(self, ref: AssetRef, descriptor: dict[str, Any],
                       checkpoint: str | None) -> Iterator[PartitionChunk]: ...


def validate_partition_plan(plan: PartitionPlan, *, partitioning: str,
                            consistent_snapshot: bool) -> None:
    """Reject incomplete or unsupported plans before any partition work is admitted."""
    if (partitioning == "none" or not consistent_snapshot or not plan.snapshot_consistent
            or not plan.complete_enumeration or not plan.disjoint):
        raise ValueError("sap_partition_consistency_unproven")
    if (not isinstance(plan.plan_version, str) or not plan.plan_version
            or len(plan.plan_version) > 100
            or not isinstance(plan.consistency_id, str)
            or not _OPAQUE_ID.fullmatch(plan.consistency_id)
            or not plan.partitions or len(plan.partitions) > 100_000):
        raise ValueError("sap_partition_plan_invalid")
    ids: set[str] = set()
    for part in plan.partitions:
        if (not _OPAQUE_ID.fullmatch(part.partition_id) or part.partition_id in ids
                or not isinstance(part.descriptor, dict)):
            raise ValueError("sap_partition_plan_invalid")
        ids.add(part.partition_id)
        try:
            json.dumps(part.descriptor, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("sap_partition_plan_invalid") from None


def validate_partition_chunk(chunk: PartitionChunk, expected_consistency_id: str) -> None:
    """Ensure streamed pages stay within the plan's snapshot and final evidence is explicit."""
    if (not _OPAQUE_ID.fullmatch(chunk.consistency_id)
            or chunk.consistency_id != expected_consistency_id):
        raise ValueError("sap_partition_consistency_mismatch")
    if len(chunk.documents) > 1000 or sum(
            len(segment.text) for document in chunk.documents for segment in document.segments
            ) > 16 * 1024 * 1024:
        raise ValueError("sap_partition_chunk_too_large")
    if chunk.complete and (chunk.coverage is None or chunk.table_profile is None
                           or chunk.coverage.get("complete") is not True):
        raise ValueError("sap_partition_outcome_incomplete")
    if not chunk.complete and (chunk.coverage is not None or chunk.table_profile is not None):
        raise ValueError("sap_partition_outcome_early")
    if chunk.coverage is not None and any(
            not isinstance(value, (bool, int, float)) for value in chunk.coverage.values()):
        raise ValueError("sap_partition_coverage_invalid")
    if chunk.checkpoint is not None and (
            not isinstance(chunk.checkpoint, str) or len(chunk.checkpoint.encode()) > 1_000_000):
        raise ValueError("sap_partition_checkpoint_invalid")
