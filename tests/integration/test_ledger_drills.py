"""Failure drills for ledger runs (gap T133; infra T12, F12 "database restore and worker
interruption recover"), with real worker processes (`python -m pii_app.worker --role all`) on
PostgreSQL: a worker killed mid-run is replaced and the run completes; the database dropping
mid-run (every connection cut, then refused for a while) ends no worker. Each drilled run must
find exactly what one plain run_job finds on the same files (the reference comparison).
Runs only when PII_TEST_POSTGRES_URL points at a disposable test database. Invented values."""

import os
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from test_ledger_runs import CONFIG, KEYRING, SETTINGS, URL, found, job, store  # noqa: F401

from pii_app.jobs.jobs import run_job
from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod

pytestmark = pytest.mark.skipif(not URL, reason="PII_TEST_POSTGRES_URL not set")
FILES = 160


@pytest.fixture
def big_share(tmp_path):
    root = tmp_path / "share"
    for n in range(FILES):
        folder = root / f"team{n % 8}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"note{n}.txt").write_text(
            f"Ticket {n}: write to person{n}@example.com or call +1 415 555 {n:04d}\n"
            + "Nothing else to see here.\n" * 40)
    return root


def env(tmp_path, url=URL):
    ring = tmp_path / "ring.json"
    ring.write_text('{"active": "k1", "keys": {"k1": "' + "6b" * 32 + '"}}')  # KEYRING's key
    key = tmp_path / "ledger.key"
    key.write_text("6c" * 32)
    key.chmod(0o600)
    return {**os.environ, "PII_STORE_URL": url, "PII_HMAC_KEYRING": str(ring),
            "PII_LEDGER_KEY_FILE": str(key), "PII_NER_PROVIDER": "none", "PII_OCR": "off",
            "PII_HEARTBEAT_SECONDS": "1", "PII_LEASE_STALE_SECONDS": "3"}


def queue(tmp_path, root):
    path = tmp_path / "drill.yaml"
    path.write_text(f"version: 1\nname: drill\nsource: {{kind: fs, root: '{root}'}}\n")
    done = subprocess.run([sys.executable, "-m", "pii_app.cli", "run", "--job", str(path),
                           "--ledger"], capture_output=True, text=True, env=env(tmp_path),
                          timeout=120)
    assert done.returncode == 0, done.stderr


def worker_process(tmp_path, url=URL):
    return subprocess.Popen([sys.executable, "-m", "pii_app.worker", "--role", "all"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                            env=env(tmp_path, url))


def tasks(store):  # noqa: F811
    with store.engine.connect() as conn:
        return {r.status: r.n for r in conn.execute(
            sa.select(store_mod.tasks.c.status, sa.func.count().label("n"))
            .group_by(store_mod.tasks.c.status))}


def run_status(store):  # noqa: F811
    with store.engine.connect() as conn:
        return conn.execute(sa.select(store_mod.runs.c.status)
                            .join(store_mod.sources, store_mod.sources.c.id == store_mod.runs.c.source_id)
                            .where(store_mod.sources.c.name == "drill")).scalar()


def wait_for(check, timeout, what):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def reference(store, root):  # noqa: F811
    run_job(job("direct", root), store=store, pipeline=Pipeline(), keyring=KEYRING,
            settings=SETTINGS, config=CONFIG)
    return found(store, "direct")


def stop(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_a_worker_killed_mid_run_is_replaced_and_the_run_finds_what_a_run_finds(
        store, big_share, tmp_path):  # noqa: F811
    queue(tmp_path, big_share)
    first = worker_process(tmp_path)
    try:
        wait_for(lambda: tasks(store).get("done", 0) >= 3, 120, "the first objects read")
        first.send_signal(signal.SIGKILL)  # no goodbye: its claim is left as it was
        first.wait(timeout=30)
    finally:
        first.kill()
    left = tasks(store)
    assert left.get("done", 0) < FILES + 1, "the run ended before the kill: no drill"
    second = worker_process(tmp_path)
    try:
        wait_for(lambda: run_status(store) == "completed", 240, "the run to complete")
    finally:
        stop(second)
    assert tasks(store) == {"done": FILES + 1}  # the discovery and every file, once each
    assert found(store, "drill") == reference(store, big_share)


class Proxy:
    """A TCP relay to the test database that can drop every connection and refuse new ones."""

    def __init__(self, host, port):
        self.target = (host, port)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.refusing = threading.Event()
        self.live = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            if self.refusing.is_set():
                client.close()
                continue
            upstream = socket.create_connection(self.target)
            with self.lock:
                self.live += [client, upstream]
            threading.Thread(target=self._relay, args=(client, upstream), daemon=True).start()

    @staticmethod
    def _relay(a, b):
        selector = selectors.DefaultSelector()
        selector.register(a, selectors.EVENT_READ, b)
        selector.register(b, selectors.EVENT_READ, a)
        try:
            while True:
                for key, _ in selector.select():
                    data = key.fileobj.recv(65536)
                    if not data:
                        return
                    key.data.sendall(data)
        except OSError:
            return
        finally:
            a.close()
            b.close()

    def cut(self):
        self.refusing.set()
        with self.lock:
            for s in self.live:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()
            self.live = []

    def restore(self):
        self.refusing.clear()

    def close(self):
        self.listener.close()


def test_the_database_dropping_mid_run_ends_no_worker(store, big_share, tmp_path):  # noqa: F811
    url = make_url(URL)
    proxy = Proxy(url.host or "127.0.0.1", url.port or 5432)
    through = url.set(host="127.0.0.1", port=proxy.port).render_as_string(hide_password=False)
    queue(tmp_path, big_share)
    worker = worker_process(tmp_path, through)
    try:
        wait_for(lambda: tasks(store).get("done", 0) >= 3, 120, "the first objects read")
        proxy.cut()  # every connection dropped, new ones refused: the database is down
        time.sleep(4)
        assert worker.poll() is None, worker.stderr.read() if worker.stderr else ""
        assert tasks(store).get("done", 0) < FILES + 1, "the run ended before the outage"
        proxy.restore()
        wait_for(lambda: run_status(store) == "completed", 240, "the run to complete")
        assert worker.poll() is None  # still serving
    finally:
        stop(worker)
        proxy.close()
    log = worker.stderr.read() if worker.stderr else ""
    assert "ledger_database_unavailable" in log
    assert tasks(store) == {"done": FILES + 1}
    assert found(store, "drill") == reference(store, big_share)


def _tables(conn):
    names = sa.inspect(conn).get_table_names()
    return [n for n in names if n != "alembic_version" and not n.startswith("drill_")]


def test_a_store_restored_to_an_earlier_state_mid_run_still_completes(
        store, big_share, tmp_path):  # noqa: F811
    """The database is restored from a backup taken mid-run: work done after the backup is
    lost and the claims it held are as they were. The worker waits out the outage, the old
    claims go stale and are claimed again, and the run finds exactly what a run finds, every
    object once."""
    url = make_url(URL)
    proxy = Proxy(url.host or "127.0.0.1", url.port or 5432)
    through = url.set(host="127.0.0.1", port=proxy.port).render_as_string(hide_password=False)
    queue(tmp_path, big_share)
    worker = worker_process(tmp_path, through)
    try:
        wait_for(lambda: tasks(store).get("done", 0) >= 3, 120, "the first objects read")
        with store.engine.connect() as conn:  # the backup: one consistent snapshot
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                for name in _tables(conn):
                    conn.execute(sa.text(f'CREATE TABLE "drill_{name}" AS SELECT * FROM "{name}"'))
        with store.engine.connect() as conn:
            backed_up = conn.execute(sa.text(
                "SELECT count(*) FROM drill_tasks WHERE status = 'done'")).scalar()
        wait_for(lambda: tasks(store).get("done", 0) >= backed_up + 5, 120, "work after the backup")
        proxy.cut()  # the database goes down for the restore
        with store.engine.connect() as conn, conn.begin():
            names = _tables(conn)
            conn.execute(sa.text("TRUNCATE " + ", ".join(f'"{n}"' for n in names) + " CASCADE"))
            conn.execute(sa.text("SET session_replication_role = replica"))  # load in any order
            for name in names:
                conn.execute(sa.text(f'INSERT INTO "{name}" SELECT * FROM "drill_{name}"'))
                conn.execute(sa.text(f'DROP TABLE "drill_{name}"'))
            conn.execute(sa.text("SET session_replication_role = origin"))
        assert tasks(store).get("done", 0) == backed_up < FILES + 1  # the later work is gone
        time.sleep(2)
        assert worker.poll() is None, worker.stderr.read() if worker.stderr else ""
        proxy.restore()
        wait_for(lambda: run_status(store) == "completed", 240, "the run to complete")
    finally:
        stop(worker)
        proxy.close()
    assert tasks(store) == {"done": FILES + 1}
    assert found(store, "drill") == reference(store, big_share)
