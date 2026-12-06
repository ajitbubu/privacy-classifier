"""A ledger worker waits out a database that drops (gap T133; infra T12, F12): a connection error
is logged by type and waited out, twice as long each time up to a limit, then the worker goes on;
any other error still ends it. No database needed: the worker's step is a stand-in."""

import logging

import pytest
import sqlalchemy as sa

from pii_app.jobs.ledger import LedgerWorker


class Stop:
    """A stop event that records each wait and stops once the steps run out."""

    def __init__(self):
        self.waits, self.stopped = [], False

    def is_set(self):
        return self.stopped

    def wait(self, seconds):
        self.waits.append(seconds)


class Steps:
    def __init__(self, stop, *outcomes):
        self.stop, self.outcomes, self.calls = stop, list(outcomes), 0

    def step(self):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if not self.outcomes:
            self.stop.stopped = True
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def dropped(text="server closed the connection unexpectedly at db.internal /srv/hr.csv"):
    return sa.exc.OperationalError("SELECT 1", {}, ConnectionError(text))


def test_a_dropped_database_is_waited_out_longer_each_time_then_the_worker_goes_on():
    stop = Stop()
    worker = Steps(stop, True, dropped(), dropped(), dropped(), True, False, True)
    LedgerWorker.serve(worker, stop, idle_seconds=2.0)  # type: ignore[arg-type]
    assert worker.calls == 7
    assert stop.waits == [2.0, 4.0, 8.0, 2.0]  # the outage backs off; idle after work, as before


def test_the_wait_is_capped():
    stop = Stop()
    worker = Steps(stop, *[dropped()] * 8, True)
    LedgerWorker.serve(worker, stop, idle_seconds=2.0, max_wait_seconds=10.0)  # type: ignore[arg-type]
    assert stop.waits == [2.0, 4.0, 8.0, 10.0, 10.0, 10.0, 10.0, 10.0]


def test_an_invalidated_connection_is_an_outage_too():
    stop = Stop()
    lost = sa.exc.DBAPIError("SELECT 1", {}, ConnectionError("gone"), connection_invalidated=True)
    worker = Steps(stop, lost, True)
    LedgerWorker.serve(worker, stop)  # type: ignore[arg-type]
    assert worker.calls == 2


def test_any_other_database_error_still_ends_the_worker():
    stop = Stop()
    broken = sa.exc.IntegrityError("INSERT", {}, ValueError("duplicate key"))
    worker = Steps(stop, broken, True)
    with pytest.raises(sa.exc.IntegrityError):
        LedgerWorker.serve(worker, stop)  # type: ignore[arg-type]
    assert worker.calls == 1


def test_only_the_errors_type_is_logged(caplog):
    stop = Stop()
    worker = Steps(stop, dropped(), True)
    with caplog.at_level(logging.WARNING, logger="pii_app.jobs.ledger"):
        LedgerWorker.serve(worker, stop)  # type: ignore[arg-type]
    text = caplog.text
    assert "ledger_database_unavailable ConnectionError" in text
    for leaked in ("db.internal", "hr.csv", "server closed", "SELECT"):
        assert leaked not in text
