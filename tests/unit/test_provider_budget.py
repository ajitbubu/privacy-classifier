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

from pii_app.connectors import budget
from pii_app.connectors.budget import Budget, Deferred, retry_wait
from pii_app.connectors.http import Http, HttpStatus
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
    assert first.deferred_until == store.clock.now + 120_000
    other = Budget(store, "graph:tenant-1:app-1")  # another worker, the same tenant and app
    with budget.using(other), pytest.raises(HttpStatus):
        get(b, url)
    assert state["requests"] == 1 and slept_b == []  # no request while the provider waits
    with budget.using(Budget(store, "graph:tenant-2:app-1")):
        assert get(b, url) == b"ok"  # another tenant is not held
    store.clock.now += 121_000
    with budget.using(other):
        assert get(b, url) == b"ok"


def test_a_short_retry_after_is_slept_by_every_worker_of_the_scope(store, server):
    state, url = server
    state["answers"] = [(503, "5")]
    slept_a, slept_b = [], []
    with budget.using(Budget(store, "source:crm")):
        assert get(worker(store, slept_a), url) == b"ok"
    assert slept_a == [5.0] and state["requests"] == 2
    store.clock.now -= 3_000  # another worker, two seconds into the provider's five
    with budget.using(Budget(store, "source:crm")):
        assert get(worker(store, slept_b), url) == b"ok"
    assert slept_b == [3.0]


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
