"""The task ledger's sealed references and key (gap T114; the scale plan's S4a): a raw object
reference is kept only sealed under PII_LEDGER_KEY_FILE, bound to its run and task, and the ledger
is refused on SQLite. The PostgreSQL behaviour is in tests/integration/test_task_ledger.py.
Invented names only."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from pii_app.audit.keys import KeyConfigError, LedgerKey, load_ledger_key
from pii_app.connectors.base import AssetRef
from pii_app.jobs.tasks import (
    LedgerError,
    object_key,
    seal_checkpoint,
    seal_keyset_checkpoint,
    seal_partition_checkpoint,
    seal_partition_ref,
    seal_ref,
    unseal_checkpoint,
    unseal_keyset_checkpoint,
    unseal_partition_checkpoint,
    unseal_partition_ref,
    unseal_ref,
)
from pii_app.store import store as store_mod
from pii_app.store.store import Lease, Store, StoreError, TaskClaim

KEY = LedgerKey(b"l" * 32)
REF = AssetRef("HR/asha-rao/contract.pdf", "contract.pdf", "123:456", {"size_bytes": 9})


def test_a_reference_is_sealed_for_its_run_and_task_only():
    blob = seal_ref(KEY, "run-1", "task-1", REF)
    assert b"asha-rao" not in blob and b"contract" not in blob
    assert unseal_ref(KEY, "run-1", "task-1", blob) == REF
    for run_id, task_id, key in (("run-2", "task-1", KEY), ("run-1", "task-2", KEY),
                                 ("run-1", "task-1", LedgerKey(b"m" * 32))):
        with pytest.raises(LedgerError) as error:
            unseal_ref(key, run_id, task_id, blob)
        assert error.value.code == "ledger_ref_unreadable"
    with pytest.raises(LedgerError):
        unseal_ref(KEY, "run-1", "task-1", b"\x02" + blob[1:])


def test_metadata_that_is_not_json_is_refused_not_dropped():
    with pytest.raises(LedgerError) as error:
        seal_ref(KEY, "r", "t", AssetRef("a", "a", "d", {"raw": b"bytes"}))
    assert error.value.code == "ledger_ref_unsealable"


def test_partition_references_are_nonce_independent_for_plan_identity_and_bound_to_partition():
    partition_id = "a" * 64
    descriptor = {"field": "BusinessPartner", "lower": "1000", "upper": "1999"}
    first, first_digest = seal_partition_ref(KEY, "run-1", partition_id, REF, descriptor)
    second, second_digest = seal_partition_ref(KEY, "run-1", partition_id, REF, descriptor)
    assert first != second  # AES-GCM nonce is randomized
    assert first_digest == second_digest
    _, other_key_digest = seal_partition_ref(LedgerKey(b"m" * 32), "run-1", partition_id,
                                             REF, descriptor)
    assert other_key_digest != first_digest
    assert b"asha-rao" not in first and b"BusinessPartner" not in first
    assert unseal_partition_ref(KEY, "run-1", partition_id, first) == (REF, descriptor)
    for run_id, other_partition, key in (
            ("run-2", partition_id, KEY), ("run-1", "b" * 64, KEY),
            ("run-1", partition_id, LedgerKey(b"m" * 32))):
        with pytest.raises(LedgerError) as error:
            unseal_partition_ref(key, run_id, other_partition, first)
        assert error.value.code == "ledger_partition_ref_unreadable"


def test_partition_checkpoints_are_encrypted_and_bound_to_one_partition():
    partition_id = "c" * 64
    cursor = "provider-cursor-private"
    blob = seal_partition_checkpoint(KEY, "run-1", partition_id, cursor)
    assert cursor.encode() not in blob
    assert unseal_partition_checkpoint(KEY, "run-1", partition_id, blob) == cursor
    assert unseal_partition_checkpoint(KEY, "run-1", partition_id, None) is None
    with pytest.raises(LedgerError, match="ledger_partition_checkpoint_unreadable"):
        unseal_partition_checkpoint(KEY, "run-2", partition_id, blob)


def test_the_object_key_is_keyed_per_run_and_hides_the_locator():
    one = object_key(KEY, "run-1", REF.locator)
    assert one == object_key(KEY, "run-1", REF.locator) and len(one) == 64
    assert one != object_key(KEY, "run-2", REF.locator)
    assert one != object_key(LedgerKey(b"m" * 32), "run-1", REF.locator)
    assert "asha" not in one


def test_provider_checkpoints_are_encrypted_and_bound_to_the_asset():
    context = "source:masked-asset:digest:configuration"
    cursor = "https://sap.example.test/service/Entity?$skiptoken=private-cursor"
    blob = seal_checkpoint(KEY, context, cursor)
    assert cursor not in blob and "private-cursor" not in blob
    assert unseal_checkpoint(KEY, context, blob) == cursor
    for other_context, key in ((context + "-changed", KEY),
                               (context, LedgerKey(b"m" * 32))):
        with pytest.raises(LedgerError) as error:
            unseal_checkpoint(key, other_context, blob)
        assert error.value.code == "ledger_checkpoint_unreadable"


def test_sql_keyset_checkpoints_keep_value_types_and_ordering_identity():
    state = ("ID", "CREATED_AT", "AMOUNT"), (42, datetime(2026, 1, 2, tzinfo=UTC), Decimal("12.30")), 900
    blob = seal_keyset_checkpoint(KEY, "source:asset:config", *state)
    encrypted = bytes.fromhex(blob)
    assert b'"v":42' not in encrypted and b"12.30" not in encrypted \
        and b"CREATED_AT" not in encrypted
    assert unseal_keyset_checkpoint(KEY, "source:asset:config", blob) == state
    with pytest.raises(LedgerError) as error:
        unseal_keyset_checkpoint(KEY, "other:asset:config", blob)
    assert error.value.code == "ledger_checkpoint_unreadable"
    with pytest.raises(LedgerError) as error:
        seal_keyset_checkpoint(KEY, "source:asset:config", ("ID",), (object(),), 900)
    assert error.value.code == "ledger_checkpoint_unsealable"


# sap R13: a keyset value Decimal cannot read, or a NaN or infinite one, is an explicit coded
# failure (ledger_checkpoint_unreadable / _unsealable), never an InvalidOperation crash.
@pytest.mark.parametrize("text", ["not-a-number", "NaN", "Infinity"])
def test_a_keyset_decimal_that_cannot_be_read_is_a_coded_failure(text):
    blob = seal_checkpoint(KEY, "source:asset:config", json.dumps(
        {"columns": ["AMOUNT"], "values": [{"t": "decimal", "v": text}], "total": 1}))
    with pytest.raises(LedgerError) as error:
        unseal_keyset_checkpoint(KEY, "source:asset:config", blob)
    assert error.value.code == "ledger_checkpoint_unreadable"
    if text != "not-a-number":
        with pytest.raises(LedgerError) as error:
            seal_keyset_checkpoint(KEY, "source:asset:config", ("AMOUNT",), (Decimal(text),), 1)
        assert error.value.code == "ledger_checkpoint_unsealable"


def test_the_ledger_key_file_follows_the_other_keys_rules(tmp_path):
    assert load_ledger_key(None) is None
    path = tmp_path / "ledger.key"
    path.write_bytes(b"k" * 32)
    path.chmod(0o600)
    key = load_ledger_key(str(path))
    assert bytes(key) == b"k" * 32 and "k" not in repr(key) and "k" not in str(key)
    path.chmod(0o644)
    with pytest.raises(KeyConfigError) as error:
        load_ledger_key(str(path))
    assert error.value.code == "ledger_key_insecure"


def test_the_ledger_is_refused_on_sqlite(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    lease = Lease("s", "r", 1)
    claim = TaskClaim("t", "r", "read", 1, lease, None, None)
    calls = [lambda: store.add_tasks(lease, [{"id": "t", "kind": "read", "object_key": "k"}]),
             lambda: store.claim_tasks("w"), lambda: store.heartbeat_task(claim),
             lambda: store.finish_task(claim), lambda: store.fail_task(claim, "x"),
             lambda: store.sweep_tasks(1000), lambda: store.task_counts("r")]
    for call in calls:
        with pytest.raises(StoreError) as error:
            call()
        assert error.value.code == "ledger_needs_postgres"
    store.close()
