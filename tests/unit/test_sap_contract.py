"""The shared SAP capability declaration reports only behavior already implemented."""

from dataclasses import replace

import pytest

from pii_app.audit.keys import KeyRing
from pii_app.connectors.partition import (
    PartitionChunk,
    PartitionPlan,
    PartitionSpec,
    validate_partition_chunk,
    validate_partition_plan,
)
from pii_app.connectors.s4hana import S4HanaConnector
from pii_app.connectors.sap_contract import (
    S4HANA_ODATA,
    S4HANA_ODATA_V4,
    SAP_CONNECTORS_BY_KIND,
    SAP_HANA_SQL,
    SAP_RFC,
    SUCCESSFACTORS_ODATA,
    SapCapabilities,
    bind_connector_contract,
    capabilities_of,
    connector_contract,
)
from pii_app.connectors.sap_rfc import SapRfcConnector
from pii_app.connectors.sql import SqlConnector
from pii_app.connectors.successfactors import SuccessFactorsConnector
from pii_app.jobs.jobs import run_versions
from pii_app.pipeline import Pipeline


def test_odata_adapters_declare_bounded_resumable_reads_without_snapshot_claims():
    for connector_type, expected in ((S4HanaConnector, S4HANA_ODATA),
                                     (SuccessFactorsConnector, SUCCESSFACTORS_ODATA)):
        connector = object.__new__(connector_type)
        capabilities = capabilities_of(connector)
        assert isinstance(capabilities, SapCapabilities)
        assert capabilities is expected
        assert capabilities.bounded_full_read and capabilities.resumable_full_read
        assert capabilities.resume_key_required and not capabilities.consistent_snapshot
        assert capabilities.partitioning == "none"
        assert capabilities.resume_strategy == "odata_cursor"
        assert capabilities.modes == {"sampled", "full", "metadata_only"}


def test_rfc_and_non_sap_connectors_do_not_claim_odata_capabilities():
    rfc = capabilities_of(object.__new__(SapRfcConnector))
    assert rfc is SAP_RFC and rfc.bounded_full_read and not rfc.resumable_full_read
    assert rfc.partitioning == "none" and rfc.resume_strategy == "restart"
    assert capabilities_of(object.__new__(SqlConnector)) is None
    assert capabilities_of(object()) is None
    assert isinstance(rfc, SapCapabilities)


def test_hana_declares_keyset_resume_with_no_snapshot_guarantee():
    assert SAP_HANA_SQL.bounded_full_read and SAP_HANA_SQL.resumable_full_read
    assert SAP_HANA_SQL.resume_key_required and not SAP_HANA_SQL.consistent_snapshot
    assert SAP_HANA_SQL.partitioning == "none" and SAP_HANA_SQL.resume_strategy == "keyset"
    assert SAP_HANA_SQL.run_plan("full") == {
        "product": "sap_hana_sql", "contract_version": "1", "mode": "full", "bounded": True,
        "resumable": True, "resume_key_required": True, "incremental": False,
        "consistent_snapshot": False, "partitioning": "none", "resume_strategy": "keyset",
    }
    try:
        SAP_HANA_SQL.run_plan("delta")
    except ValueError as exc:
        assert str(exc) == "sap_mode_unsupported"
    else:
        raise AssertionError("unsupported SAP scan mode was accepted")


def test_sap_partitioning_cannot_be_advertised_without_snapshot_consistency():
    unsafe = replace(SAP_HANA_SQL, partitioning="key_ranges")
    with pytest.raises(ValueError, match="sap_partition_consistency_unproven"):
        unsafe.run_plan("full")


def test_partition_plan_contract_requires_complete_disjoint_snapshot_scopes():
    plan = PartitionPlan(
        plan_version="provider-v1", consistency_id="c" * 64,
        partitions=(PartitionSpec("a" * 64, {"low": "0", "high": "49"}),
                    PartitionSpec("b" * 64, {"low": "50", "high": "99"})),
        complete_enumeration=True, disjoint=True, snapshot_consistent=True)
    validate_partition_plan(plan, partitioning="key_ranges", consistent_snapshot=True)
    for unsupported, snapshot in (("none", True), ("key_ranges", False)):
        with pytest.raises(ValueError, match="sap_partition_consistency_unproven"):
            validate_partition_plan(plan, partitioning=unsupported,
                                    consistent_snapshot=snapshot)
    incomplete = replace(plan, complete_enumeration=False)
    with pytest.raises(ValueError, match="sap_partition_consistency_unproven"):
        validate_partition_plan(incomplete, partitioning="key_ranges",
                                consistent_snapshot=True)


def test_partition_plan_contract_rejects_duplicate_ids_and_non_json_scope():
    partition = PartitionSpec("a" * 64, {"low": 0})
    duplicate = PartitionPlan("v1", "c" * 64, (partition, partition), True, True, True)
    with pytest.raises(ValueError, match="sap_partition_plan_invalid"):
        validate_partition_plan(duplicate, partitioning="key_ranges",
                                consistent_snapshot=True)
    non_json = PartitionPlan("v1", "c" * 64,
                             (PartitionSpec("b" * 64, {"low": object()}),),
                             True, True, True)
    with pytest.raises(ValueError, match="sap_partition_plan_invalid"):
        validate_partition_plan(non_json, partitioning="key_ranges",
                                consistent_snapshot=True)


def test_partition_chunks_must_match_plan_snapshot_and_finish_with_complete_evidence():
    chunk = PartitionChunk((), None, "c" * 64, complete=True,
                           coverage={"complete": True}, table_profile={})
    validate_partition_chunk(chunk, "c" * 64)
    with pytest.raises(ValueError, match="sap_partition_consistency_mismatch"):
        validate_partition_chunk(replace(chunk, consistency_id="d" * 64), "c" * 64)
    with pytest.raises(ValueError, match="sap_partition_outcome_incomplete"):
        validate_partition_chunk(replace(chunk, coverage={"complete": False}), "c" * 64)
    with pytest.raises(ValueError, match="sap_partition_outcome_early"):
        validate_partition_chunk(replace(chunk, complete=False), "c" * 64)


def test_connector_contract_version_changes_scan_identity(monkeypatch):
    base = "base-config-hash"
    before = bind_connector_contract(base, "s4hana")
    monkeypatch.setitem(SAP_CONNECTORS_BY_KIND, "s4hana", replace(S4HANA_ODATA, version="4"))
    assert bind_connector_contract(base, "s4hana") != before
    assert bind_connector_contract(base, "salesforce") == base
    assert connector_contract("sql") == {"kind": "sql_connector", "version": "1"}


def test_s4hana_protocol_is_pinned_in_connector_contract_and_scan_identity():
    base = "base-config-hash"
    assert connector_contract("s4hana", "v2") == {
        "kind": "s4hana_odata_v2", "version": "3"}
    assert connector_contract("s4hana", "v4") == {
        "kind": "s4hana_odata_v4", "version": "3"}
    assert S4HANA_ODATA_V4.product == "s4hana_odata_v4"
    assert bind_connector_contract(base, "s4hana", "v2") != \
        bind_connector_contract(base, "s4hana", "v4")
    v4_versions = run_versions(Pipeline(), KeyRing("test", {"test": b"k" * 32}),
                               "hash", "s4hana", protocol_version="v4")
    assert v4_versions["connector_contract"] == {
        "kind": "s4hana_odata_v4", "version": "3"}


def test_sap_r19_run_versions_pin_the_connector_and_detection_schema():
    versions = run_versions(Pipeline(), KeyRing("test", {"test": b"k" * 32}), "hash", "s4hana")
    assert versions["connector_contract"] == {"kind": "s4hana_odata_v2", "version": "3"}
    assert versions["extraction_version"] > 0
    assert versions["result_schema_version"] == "1.2"
    assert versions["store_schema_revision"] is None
