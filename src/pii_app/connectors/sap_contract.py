"""Shared capability contract for the SAP adapters that exist in this repository.

The values describe implemented behavior, not vendor-wide guarantees. In particular, cursor
resume is conditional on PII_LEDGER_KEY_FILE and no current SAP path promises a source snapshot.
Increment `SapCapabilities.version` when the adapter's source-read or coverage contract changes.
Version pinning and invalidation behavior are specified by sap R19.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol

from .base import AssetRef
from .partition import PartitionedReader


@dataclass(frozen=True)
class SapCapabilities:
    product: str
    version: str
    modes: frozenset[str]
    bounded_full_read: bool
    resumable_full_read: bool
    resume_key_required: bool
    incremental_read: bool
    consistent_snapshot: bool
    partitioning: str = "none"
    resume_strategy: str = "restart"

    def run_plan(self, mode: str) -> dict[str, Any]:
        """Return a serializable description of the plan that this adapter can execute."""
        if mode not in self.modes:
            raise ValueError("sap_mode_unsupported")
        if self.partitioning != "none" and not self.consistent_snapshot:
            raise ValueError("sap_partition_consistency_unproven")
        return {
            "product": self.product,
            "contract_version": self.version,
            "mode": mode,
            "bounded": self.bounded_full_read if mode == "full" else True,
            "resumable": self.resumable_full_read if mode == "full" else False,
            "resume_key_required": self.resume_key_required if mode == "full" else False,
            "incremental": self.incremental_read,
            "consistent_snapshot": self.consistent_snapshot,
            # A resumable cursor/keyset read remains sequential; it is not a disjoint partition.
            "partitioning": self.partitioning,
            "resume_strategy": self.resume_strategy if mode == "full" else "none",
        }


class SapAdapter(Protocol):
    """Minimum common SAP adapter surface used by discovery and scan planning."""

    kind: str
    sap_capabilities: SapCapabilities

    def list_assets(self) -> Any: ...

    def probe(self, ref: AssetRef) -> None: ...

    def scan(self, ref: AssetRef, **options: Any) -> Any: ...


class SapPartitionedAdapter(SapAdapter, PartitionedReader, Protocol):
    """Optional extension; implement only when its capabilities prove a consistent snapshot."""

    pass


def capabilities_of(connector: object) -> SapCapabilities | None:
    """Return declared SAP behavior; legacy and non-SAP connectors remain unclassified."""
    capabilities = getattr(connector, "sap_capabilities", None)
    return capabilities if isinstance(capabilities, SapCapabilities) else None


S4HANA_ODATA_V2 = SapCapabilities(
    product="s4hana_odata_v2",
    version="3",
    modes=frozenset({"sampled", "full", "metadata_only"}),
    bounded_full_read=True,
    resumable_full_read=True,
    resume_key_required=True,
    incremental_read=False,
    consistent_snapshot=False,
    resume_strategy="odata_cursor",
)

S4HANA_ODATA_V4 = SapCapabilities(
    product="s4hana_odata_v4",
    version="3",
    modes=frozenset({"sampled", "full", "metadata_only"}),
    bounded_full_read=True,
    resumable_full_read=True,
    resume_key_required=True,
    incremental_read=False,
    consistent_snapshot=False,
    resume_strategy="odata_cursor",
)

# Backwards-compatible name for consumers that imported the original v2 contract.
S4HANA_ODATA = S4HANA_ODATA_V2

SUCCESSFACTORS_ODATA = SapCapabilities(
    product="successfactors_odata_v2",
    version="2",
    modes=frozenset({"sampled", "full", "metadata_only"}),
    bounded_full_read=True,
    resumable_full_read=True,
    resume_key_required=True,
    incremental_read=False,
    consistent_snapshot=False,
    resume_strategy="odata_cursor",
)

SAP_RFC = SapCapabilities(
    product="sap_rfc_soap",
    version="1",
    modes=frozenset({"sampled", "full", "metadata_only"}),
    bounded_full_read=True,
    resumable_full_read=False,
    resume_key_required=False,
    incremental_read=False,
    consistent_snapshot=False,
    resume_strategy="restart",
)

SAP_HANA_SQL = SapCapabilities(
    product="sap_hana_sql",
    version="1",
    modes=frozenset({"sampled", "full", "metadata_only"}),
    bounded_full_read=True,
    resumable_full_read=True,
    resume_key_required=True,
    incremental_read=False,
    consistent_snapshot=False,
    resume_strategy="keyset",
)

# Bump when a connector's read, identity, normalization, checkpoint or coverage contract changes.
# The SQL connector version covers HANA as well: job files keep their URL in a secret reference,
# so the dialect is not available when a ledger run is admitted.
SQL_CONNECTOR_VERSION = "1"
SAP_CONNECTORS_BY_KIND = {
    "s4hana": S4HANA_ODATA_V2,
    "successfactors": SUCCESSFACTORS_ODATA,
    "sap_rfc": SAP_RFC,
}


def connector_contract(kind: str, protocol_version: str | None = None) -> dict[str, str] | None:
    """Stable implementation contract recorded in a run; never contains source settings."""
    if kind == "s4hana" and protocol_version == "v4":
        return {"kind": S4HANA_ODATA_V4.product, "version": S4HANA_ODATA_V4.version}
    capabilities = SAP_CONNECTORS_BY_KIND.get(kind)
    if capabilities is not None:
        return {"kind": capabilities.product, "version": capabilities.version}
    if kind == "sql":
        return {"kind": "sql_connector", "version": SQL_CONNECTOR_VERSION}
    return None


def bind_connector_contract(config_hash: str, kind: str,
                            protocol_version: str | None = None) -> str:
    """Make SAP/SQL connector contract changes invalidate previously read assets."""
    contract = connector_contract(kind, protocol_version)
    if contract is None:
        return config_hash
    bound = json.dumps({"scan_config_hash": config_hash, "connector_contract": contract},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(bound.encode()).hexdigest()
