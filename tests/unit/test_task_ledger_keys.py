"""The task ledger's sealed references and key (gap T114; the scale plan's S4a): a raw object
reference is kept only sealed under PII_LEDGER_KEY_FILE, bound to its run and task, and the ledger
is refused on SQLite. The PostgreSQL behaviour is in tests/integration/test_task_ledger.py.
Invented names only."""

import pytest

from pii_app.audit.keys import KeyConfigError, LedgerKey, load_ledger_key
from pii_app.connectors.base import AssetRef
from pii_app.jobs.tasks import LedgerError, object_key, seal_ref, unseal_ref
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


def test_the_object_key_is_keyed_per_run_and_hides_the_locator():
    one = object_key(KEY, "run-1", REF.locator)
    assert one == object_key(KEY, "run-1", REF.locator) and len(one) == 64
    assert one != object_key(KEY, "run-2", REF.locator)
    assert one != object_key(LedgerKey(b"m" * 32), "run-1", REF.locator)
    assert "asha" not in one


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
