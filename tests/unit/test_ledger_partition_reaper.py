"""The regular ledger worker loop also requeues abandoned provider partitions."""

from pii_app.audit.keys import KeyRing, LedgerKey
from pii_app.jobs.jobs import RunnerConfig
from pii_app.jobs.ledger import LedgerWorker
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings


class Store:
    def __init__(self):
        self.partition_sweeps = []

    def require_ledger(self):
        pass

    def sweep_tasks(self, stale_ms, max_attempts):
        return {"ready": 0, "dead": 0}

    def sweep_partitions(self, stale_ms, max_attempts):
        self.partition_sweeps.append((stale_ms, max_attempts))
        return {"ready": 1, "failed": 0}

    def keep_waiting_runs(self, _heartbeat_ms):
        pass

    def finish_ledger_runs(self, _compose_events):
        return []

    def claim_tasks(self, _worker, limit):
        assert limit == 1
        return []

    def claim_partitions(self, _worker, limit):
        assert limit == 1
        return []


def test_worker_step_sweeps_and_requeues_abandoned_partitions():
    store = Store()
    worker = LedgerWorker(
        store, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}),
        Settings(provider="none", ocr=False), LedgerKey(b"l" * 32),
        name="worker-1", config=RunnerConfig(60, 120, 300), max_attempts=4)

    assert worker.step() is True
    assert store.partition_sweeps == [(120_000, 4)]
