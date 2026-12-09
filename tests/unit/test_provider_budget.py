"""A SaaS provider's budget shared by every worker (gap T117; the scale plan's S9a, infra F5,
R12): Retry-After honoured in full (seconds or an HTTP date, backoff with jitter without one),
kept for every worker of the scope; a wait past MAX_SLEEP_SECONDS never slept but deferred, and
a scope already waiting given no request at all; a source's per-minute allowance shared through
the store. A local server and invented bytes only."""

import email.utils
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import sqlalchemy as sa

from pii_app.connectors import budget
from pii_app.connectors.budget import Budget, Deferred, retry_wait
from pii_app.connectors.http import Http, HttpStatus
from pii_app.jobs.jobs import Job, source_budget
from pii_app.store import store as store_mod
from pii_app.store.store import Store


class Clock:
    def __init__(self, now=1_700_000_000_000):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def store(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    opened = Store(url, clock=Clock())
    yield opened
    opened.close()


def test_sap_sources_share_rate_limit_scope_by_system_and_tenant():
    s4_a = Job.model_validate({"version": 1, "name": "one", "source": {
        "kind": "s4hana", "base_url": "https://sap-one.example",
        "username": "scan", "password_secret": "/secret"}})
    s4_b = Job.model_validate({"version": 1, "name": "two", "source": {
        "kind": "s4hana", "base_url": "https://sap-one.example",
        "username": "other", "password_secret": "/secret-2"}})
    s4_other = Job.model_validate({"version": 1, "name": "three", "source": {
        "kind": "s4hana", "base_url": "https://sap-two.example",
        "username": "scan", "password_secret": "/secret"}})
    sf_a = Job.model_validate({"version": 1, "name": "sf-one", "source": {
        "kind": "successfactors", "api_url": "https://api4.successfactors.com",
        "company_id": "ACME", "client_id": "app-1", "user_id": "scanner",
        "private_key_secret": "/key"}})
    sf_b = Job.model_validate({"version": 1, "name": "sf-two", "source": {
        "kind": "successfactors", "api_url": "https://api4.successfactors.com",
        "company_id": "OTHER", "client_id": "app-1", "user_id": "scanner",
        "private_key_secret": "/key"}})
    assert source_budget(s4_a, object()).scope == source_budget(s4_b, object()).scope
    assert source_budget(s4_a, object()).scope != source_budget(s4_other, object()).scope
    assert source_budget(sf_a, object()).scope != source_budget(sf_b, object()).scope


# sap R8: HANA jobs on one database host share its budget, keyed by the host the connector
# connected to; the job's URL secret is never read to choose it (it may not even be readable).
def test_hana_sql_jobs_share_the_database_host_budget_without_reading_the_secret(tmp_path):
    def hana_job(name):
        return Job.model_validate({"version": 1, "name": name, "requests_per_minute": 30,
                                   "source": {"kind": "sql",
                                              "url_secret": str(tmp_path / "missing.url"),
                                              "mode": "full", "max_concurrent_requests": 2}})

    first, second = source_budget(hana_job("first"), object()), source_budget(hana_job("second"), object())
    assert first._key("hana.internal:30015") == second._key("hana.internal:30015")
    assert first._key("hana.internal:30015") != first._key("hana-2.internal:30015")
    assert first.max_concurrent == 2 and first.per_minute == 30


def test_provider_connection_slots_are_shared_renewable_and_expire(store, tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    other_worker = Store(url, clock=store.clock)
    try:
        first = store.acquire_provider_slot("hana-host", 1, 10_000)
        assert first is not None
        assert other_worker.acquire_provider_slot("hana-host", 1, 10_000) is None
        store.clock.now += 9_000
        assert store.renew_provider_slot("hana-host", first, 10_000)
        assert other_worker.acquire_provider_slot("hana-host", 1, 10_000) is None
        store.clock.now += 10_001
        replacement = other_worker.acquire_provider_slot("hana-host", 1, 10_000)
        assert replacement is not None
        assert not store.renew_provider_slot("hana-host", first, 10_000)
        other_worker.release_provider_slot("hana-host", replacement)

        barrier = threading.Barrier(3)
        claimed = []
        result_lock = threading.Lock()

        def race(worker_store):
            barrier.wait()
            token = worker_store.acquire_provider_slot("hana-race", 1, 10_000)
            with result_lock:
                claimed.append((worker_store, token))

        one = threading.Thread(target=race, args=(store,))
        two = threading.Thread(target=race, args=(other_worker,))
        one.start()
        two.start()
        barrier.wait()
        one.join()
        two.join()
        winners = [(worker_store, token) for worker_store, token in claimed if token is not None]
        assert len(winners) == 1
        winner_store, winner_token = winners[0]
        winner_store.release_provider_slot("hana-race", winner_token)
    finally:
        other_worker.close()


def test_provider_slot_migration_upgrades_existing_stores(tmp_path):
    url = f"sqlite:///{tmp_path / 'upgrade.db'}"
    assert store_mod.migrate(url, revision="0046") == "0046"
    assert store_mod.migrate(url) == "0054"
    upgraded = Store(url)
    try:
        token = upgraded.acquire_provider_slot("scope", 1, 10_000)
        assert token is not None
        upgraded.release_provider_slot("scope", token)
    finally:
        upgraded.close()


def test_partition_migrations_can_roll_back_and_forward(tmp_path):
    url = f"sqlite:///{tmp_path / 'partition-migration.db'}"
    assert store_mod.migrate(url) == "0054"
    with store_mod.create_store_engine(url).connect() as conn:
        assert "partition_manifests" in sa.inspect(conn).get_table_names()
        assert "partition_findings" in sa.inspect(conn).get_table_names()
    assert store_mod.migrate(url, revision="0048") == "0048"
    with store_mod.create_store_engine(url).connect() as conn:
        assert "partition_manifests" in sa.inspect(conn).get_table_names()
        assert "partition_findings" not in sa.inspect(conn).get_table_names()
    assert store_mod.migrate(url) == "0054"
    with store_mod.create_store_engine(url).connect() as conn:
        assert "partition_findings" in sa.inspect(conn).get_table_names()
        finding_columns = {column["name"] for column in sa.inspect(conn).get_columns("findings")}
        provisional_columns = {column["name"] for column in
                               sa.inspect(conn).get_columns("partition_findings")}
        assert {"record_identity_key_id", "record_identity_digest"} <= finding_columns
        assert {"record_identity_key_id", "record_identity_digest"} <= provisional_columns


@pytest.fixture
def server():
    state = {"requests": 0, "answers": []}  # answers: (status, Retry-After) used before 200s

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"] += 1
            if state["answers"]:
                status, after = state["answers"].pop(0)
                self.send_response(status)
                if after is not None:
                    self.send_header("Retry-After", after)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield state, f"http://127.0.0.1:{httpd.server_port}/api"
    httpd.shutdown()


def worker(store, slept):
    """One worker's HTTPS client; its sleep moves the shared clock on."""
    def sleep(seconds):
        slept.append(round(seconds, 3))
        store.clock.now += int(seconds * 1000)
    return Http({}, sleep=sleep)


def get(client, url):
    return client.send(urllib.request.Request(url))


def test_retry_after_in_seconds_as_a_date_or_backoff_with_jitter():
    assert retry_wait("120", 0) == 120 and retry_wait(" -5 ", 0) == 0
    in_90s = email.utils.formatdate(1_000_090, usegmt=True)
    assert retry_wait(in_90s, 0, now=1_000_000) == pytest.approx(90)
    assert retry_wait(None, 0, jitter=lambda: 0.0) == 1.0  # 2 s * 2^0 * 0.5
    assert retry_wait("soon", 3, jitter=lambda: 1.0) == 24.0  # 2 s * 2^3 * 1.5
    assert 1.0 <= retry_wait(None, 0) <= 3.0


def test_a_retry_after_that_is_no_number_of_seconds_or_too_long_is_held_back():
    """gap T117: inf and nan are not waits (they would fail the deferral's arithmetic); a
    huge value waits a day, not forever."""
    assert retry_wait("inf", 0, jitter=lambda: 0.0) == 1.0
    assert retry_wait("nan", 1, jitter=lambda: 0.0) == 2.0
    assert retry_wait("1e300", 0) == 86_400
    far = email.utils.formatdate(1_000_000 + 10 * 86_400, usegmt=True)
    assert retry_wait(far, 0, now=1_000_000) == 86_400


def test_a_long_retry_after_is_deferred_for_every_worker_never_slept(store, server):
    state, url = server
    state["answers"] = [(429, "120")]
    slept_a, slept_b = [], []
    a, b = worker(store, slept_a), worker(store, slept_b)
    first = Budget(store, "graph:tenant-1:app-1")
    with budget.using(first), pytest.raises(HttpStatus) as error:
        get(a, url)
    assert error.value.status == 429 and slept_a == [] and state["requests"] == 1
    assert a.stats["provider_budget_deferrals"] == 1
    assert first.deferred_until == store.clock.now + 120_000
    other = Budget(store, "graph:tenant-1:app-1")  # another worker, the same tenant and app
    with budget.using(other), pytest.raises(HttpStatus):
        get(b, url)
    assert state["requests"] == 1 and slept_b == []  # no request while the provider waits
    assert b.stats["provider_budget_deferrals"] == 1
    with budget.using(Budget(store, "graph:tenant-2:app-1")):
        assert get(b, url) == b"ok"  # another tenant is not held
    store.clock.now += 121_000
    with budget.using(other):
        assert get(b, url) == b"ok"


def test_a_short_retry_after_is_slept_by_every_worker_of_the_scope(store, server):
    state, url = server
    state["answers"] = [(503, "5")]
    slept_a, slept_b = [], []
    client_a = worker(store, slept_a)
    with budget.using(Budget(store, "source:crm")):
        assert get(client_a, url) == b"ok"
    assert slept_a == [5.0] and state["requests"] == 2
    assert client_a.stats["throttle_retry_wait_ms"] == 5_000
    store.clock.now -= 3_000  # another worker, two seconds into the provider's five
    client_b = worker(store, slept_b)
    with budget.using(Budget(store, "source:crm")):
        assert get(client_b, url) == b"ok"
    assert slept_b == [3.0]
    assert client_b.stats["provider_budget_wait_ms"] == 3_000


def test_a_date_past_the_sleep_limit_is_deferred(store, server):
    state, url = server
    later = email.utils.formatdate(time.time() + 600, usegmt=True)  # a date is read on the wall clock
    state["answers"] = [(429, later)]
    chosen = Budget(store, "source:crm")
    with budget.using(chosen), pytest.raises(HttpStatus):
        get(worker(store, []), url)
    assert chosen.deferred_until is not None


def test_without_a_budget_a_long_retry_after_is_never_retried_early(server):
    state, url = server
    state["answers"] = [(429, "3600")]
    slept = []
    with pytest.raises(HttpStatus) as error:
        get(Http({}, sleep=slept.append), url)
    assert error.value.status == 429 and slept == [] and state["requests"] == 1


def test_a_per_minute_allowance_is_shared_by_every_worker(store, server):
    state, url = server
    store.clock.now = 1_700_000_020_000  # 40 s into a minute
    slept = []
    for _ in range(2):
        with budget.using(Budget(store, "source:crm", per_minute=2)):
            assert get(worker(store, slept), url) == b"ok"
    assert slept == []
    with budget.using(Budget(store, "source:crm", per_minute=2)):
        assert get(worker(store, slept), url) == b"ok"
    assert slept == [20.0] and state["requests"] == 3  # waited for the next minute


def test_the_store_keeps_the_later_block_and_counts_a_minute(store):
    store.block_scope("s" * 64, 5_000)
    store.block_scope("s" * 64, 2_000)
    assert store.scope_blocked_until("s" * 64) == 5_000
    assert store.scope_blocked_until("t" * 64) == 0
    store.clock.now = 120_000
    assert [store.take_request("t" * 64, 2) for _ in range(3)] == [0, 0, 60_000]
    store.clock.now = 180_000
    assert store.take_request("t" * 64, 2) == 0


def test_scopes_are_kept_as_digests_only(store):
    with budget.using(Budget(store, "graph:contoso-tenant:app")) as chosen:
        assert chosen is not None
        with pytest.raises(Deferred):
            chosen.told("graph.microsoft.com", 600)
    with store.engine.connect() as conn:
        rows = [dict(r._mapping) for r in conn.execute(store_mod.provider_budgets.select())]
    assert len(rows) == 1 and "contoso" not in json.dumps(rows) and len(rows[0]["scope"]) == 64


def test_a_wait_for_the_next_minute_still_takes_a_request_of_it(store, server):
    """gap T117: after waiting for the next minute a request takes one of that minute's
    allowance, asked again, so the workers together keep to it."""
    state, url = server
    store.clock.now = 1_700_000_020_000  # 40 s into a minute
    slept = []
    for _ in range(4):
        with budget.using(Budget(store, "source:crm", per_minute=2)):
            assert get(worker(store, slept), url) == b"ok"
    assert slept == [20.0] and state["requests"] == 4  # the third and fourth: the next minute's
    with budget.using(Budget(store, "source:crm", per_minute=2)):
        assert get(worker(store, slept), url) == b"ok"
    assert slept == [20.0, 60.0]  # its allowance spent: the minute after


def test_a_wait_that_never_comes_is_deferred(store, server, monkeypatch):
    """gap T117: a request whose turn does not come within MAX_TURN_WAITS waits is deferred."""
    state, url = server
    monkeypatch.setattr(budget, "MAX_TURN_WAITS", 2)
    monkeypatch.setattr(store, "take_request", lambda scope, per_minute: 30_000)  # never a turn
    chosen = Budget(store, "source:crm", per_minute=1)
    slept = []
    with budget.using(chosen), pytest.raises(HttpStatus) as error:
        get(worker(store, slept), url)
    assert error.value.status == 429 and slept == [30.0, 30.0] and state["requests"] == 0
    assert chosen.deferred_until == store.clock.now + 60_000


def test_the_last_throttled_answer_is_kept_for_every_worker(store, server):
    """gap T117: when the attempts run out on a 429 or 503 its Retry-After is still kept, so
    the next worker of the scope waits for it rather than asking at once."""
    state, url = server
    state["answers"] = [(503, "5")] * 5  # every attempt
    slept_a, slept_b = [], []
    with budget.using(Budget(store, "source:crm")), pytest.raises(HttpStatus) as error:
        get(worker(store, slept_a), url)
    assert error.value.status == 503 and slept_a == [5.0] * 4 and state["requests"] == 5
    with budget.using(Budget(store, "source:crm")):
        assert get(worker(store, slept_b), url) == b"ok"
    assert slept_b == [5.0]


# sap R8: jobs sharing a provider scope (one SAP system) combine their per-minute limits by the
# strictest: a looser job, or one with no limit, cannot raise a stricter job's limit. A limit
# holds while its job keeps asking; once it stops for SHARED_LIMIT_TTL_MS, the others' apply.
def test_jobs_sharing_a_scope_are_held_to_the_strictest_limit(store):
    store.clock.now = 1_699_999_980_000  # the start of a minute
    strict = Budget(store, "sap:s4hana:https://s4.example.com", per_minute=1)
    loose = Budget(store, "sap:s4hana:https://s4.example.com", per_minute=5)
    unlimited = Budget(store, "sap:s4hana:https://s4.example.com")
    other = Budget(store, "sap:s4hana:https://other.example.com", per_minute=5)
    host = "s4.example.com"
    assert strict.wait_before(host) == 0  # the minute's one request
    assert loose.wait_before(host) == 60.0  # held to 1, not its own 5
    assert unlimited.wait_before(host) == 60.0  # counted against it too
    assert other.wait_before(host) == 0  # another system keeps its own
    store.clock.now += 60_000
    assert loose.wait_before(host) == 0  # a new minute: still 1, the strict job is live
    assert strict.wait_before(host) == 60.0
    store.clock.now += budget.SHARED_LIMIT_TTL_MS + 60_000  # the strict job stopped asking
    assert [loose.wait_before(host) for _ in range(6)] == [0] * 5 + [60.0]
