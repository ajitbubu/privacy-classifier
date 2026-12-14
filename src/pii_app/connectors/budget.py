"""A SaaS provider's budget, shared by every worker reading it (gap T117; the scale plan's S9a,
infra T6, R12).

- A provider's Retry-After is honoured in full, in seconds or as an HTTP date; with none, a
  backoff with jitter. It is kept in the store for the provider scope, so every worker leaves the
  provider alone until then, not only the one that was told.
- A wait of up to MAX_SLEEP_SECONDS is slept. A longer one is never slept (the user's choice,
  2026-12-05): the request fails as Deferred, the connector reports the object throttled, and the
  run defers it: a ledger task waits in the ledger until the time, holding no worker; a plain run
  records it throttled (earlier findings stay unverified) and reads it next run. Later requests to
  that scope fail the same way at once, without a request.
- A source may set requests_per_minute, a per-minute allowance shared by every worker through the
  store; none by default (the user's choice: no built-in limits). sap R8: when several jobs share a
  provider scope (an SAP system, a Graph tenant and app), the strictest limit any of them declares
  applies to all their requests there, a job without one included, so no job raises another's.

The budget of a run is set for its duration (using()) and found by the HTTPS clients (current()),
so no connector is built with it. Scopes are kept in the store as digests only.
"""

import contextvars
import email.utils
import hashlib
import math
import random
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

MAX_SLEEP_SECONDS = 60  # longer waits are deferred, never slept
BACKOFF_BASE_SECONDS = 2.0
MAX_RETRY_AFTER_SECONDS = 86_400  # a longer Retry-After is held to a day (gap T117)
MAX_TURN_WAITS = 10  # waits for a request's turn before it is deferred (gap T117)
MAX_SLOT_WAIT_SECONDS = 5  # do not hold a worker indefinitely behind a busy source
SLOT_POLL_SECONDS = 0.25
SLOT_LEASE_MS = 120_000
SHARED_LIMIT_TTL_MS = 120_000  # a declared limit holds while its job keeps asking (sap R8)
SHARED_LIMIT_RECHECK_MS = 60_000  # how often a job without a limit looks for one

_active: contextvars.ContextVar["Budget | None"] = contextvars.ContextVar("budget", default=None)


class Deferred(Exception):
    """The provider asked to be left alone until until_ms, past what is slept."""

    def __init__(self, until_ms: int):
        self.until_ms = until_ms
        super().__init__(until_ms)


def retry_wait(value: str | None, attempt: int, now: float | None = None,
               jitter: Callable[[], float] = random.random) -> float:
    """Seconds to wait before the next try: the provider's Retry-After (seconds, or an HTTP date),
    else a backoff with jitter (BACKOFF_BASE_SECONDS * 2^attempt, times 0.5 to 1.5). A value that
    is no number of seconds (inf, nan) is not used, a negative one is none; a long one waits at most
    MAX_RETRY_AFTER_SECONDS (gap T117)."""
    if value:
        text = value.strip()
        seconds: float | None
        try:
            seconds = float(text)
        except ValueError:
            seconds = None
            try:
                moment = email.utils.parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError):
                moment = None
            if moment is not None and moment.tzinfo is not None:
                seconds = max(moment.timestamp() - (time.time() if now is None else now), 0.0)
        if seconds is not None and math.isfinite(seconds):
            return min(max(seconds, 0.0), float(MAX_RETRY_AFTER_SECONDS))
    return float(BACKOFF_BASE_SECONDS * (2 ** attempt) * (0.5 + jitter()))


class Budget:
    """One run's provider budget: the scope (a provider and tenant, else the source) and its
    optional per-minute allowance, kept in the store."""

    def __init__(self, store: Any, scope: str, per_minute: int | None = None,
                 max_concurrent: int | None = None):
        self.store, self.scope, self.per_minute = store, scope, per_minute  # time: store.clock()
        self.max_concurrent = max_concurrent
        self.deferred_until: int | None = None  # the last Deferred raised, for the run
        self._no_limit_until: dict[str, int] = {}  # host -> until when none was declared

    def _key(self, host: str) -> str:
        return hashlib.sha256(f"{self.scope}|{host}".encode()).hexdigest()

    def _limit(self, host: str, now_ms: int) -> int | None:
        """sap R8: the per-minute limit for a request to host: the strictest one declared by any
        job sharing the scope. A job without its own looks again at most once a minute."""
        if self.per_minute is None and self._no_limit_until.get(host, 0) > now_ms:
            return None
        key = hashlib.sha256(f"limit|{self.scope}|{host}".encode()).hexdigest()
        limit: int | None = self.store.shared_limit(key, self.per_minute, SHARED_LIMIT_TTL_MS)
        if limit is None:
            self._no_limit_until[host] = now_ms + SHARED_LIMIT_RECHECK_MS
        return limit

    def wait_before(self, host: str, waited_until: int = 0) -> float:
        """Seconds to wait before a request to host; Deferred if past MAX_SLEEP_SECONDS. A block
        no later than waited_until (epoch ms) was already waited out."""
        now_ms = int(self.store.clock())
        key = self._key(host)
        until = self.store.scope_blocked_until(key)
        if until > now_ms and until > waited_until:
            return self._wait(until, now_ms)
        limit = self._limit(host, now_ms)
        if limit is not None:
            return int(self.store.take_request(key, limit)) / 1000
        return 0.0

    def told(self, host: str, seconds: float) -> float:
        """The provider asked for seconds: kept for every worker. The wait, or Deferred."""
        now_ms = int(self.store.clock())
        until = now_ms + int(seconds * 1000)
        self.store.block_scope(self._key(host), until)
        return self._wait(until, now_ms)

    def acquire_slot(self, host: str) -> "ProviderSlot | None":
        """Acquire a cross-worker provider permit, or defer when all configured slots are busy."""
        if self.max_concurrent is None:
            return None
        scope = self._key(host)
        deadline = time.monotonic() + MAX_SLOT_WAIT_SECONDS
        while True:
            token = self.store.acquire_provider_slot(scope, self.max_concurrent, SLOT_LEASE_MS)
            if token is not None:
                return ProviderSlot(self.store, scope, token)
            if time.monotonic() >= deadline:
                self.deferred_until = int(self.store.clock()) + 30_000
                raise Deferred(self.deferred_until)
            time.sleep(SLOT_POLL_SECONDS)

    def _wait(self, until: int, now_ms: int) -> float:
        if until - now_ms > MAX_SLEEP_SECONDS * 1000:
            self.deferred_until = until
            raise Deferred(until)
        return (until - now_ms) / 1000


def current() -> Budget | None:
    return _active.get()


@contextmanager
def using(budget: Budget | None) -> Iterator[Budget | None]:
    token = _active.set(budget)
    try:
        yield budget
    finally:
        _active.reset(token)


class ProviderSlot:
    """A renewable provider permit held for a checked-out connection."""

    def __init__(self, store: Any, scope: str, token: str):
        self.store, self.scope, self.token = store, scope, token
        self.lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._renew, name="provider-slot-renew",
                                        daemon=True)
        self._thread.start()

    def _renew(self) -> None:
        interval = SLOT_LEASE_MS / 3000
        while not self._stop.wait(interval):
            try:
                if not self.store.renew_provider_slot(self.scope, self.token, SLOT_LEASE_MS):
                    self.lost = True
                    return
            except Exception:
                self.lost = True
                return

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        try:
            self.store.release_provider_slot(self.scope, self.token)
        except Exception:
            # The short lease expires if the store is temporarily unavailable.
            self.lost = True


def throttle_wait(host: str, retry_after: str | None, attempt: int) -> float:
    """A 429 or 503: the seconds to wait before trying again, shared through the run's budget;
    Deferred when longer than is slept. Without a budget (a Test Connection, a sign-in) a wait past
    MAX_SLEEP_SECONDS is Deferred too: never a retry before the provider's time."""
    seconds = retry_wait(retry_after, attempt)
    budget = current()
    if budget is not None:
        return budget.told(host, seconds)
    if seconds > MAX_SLEEP_SECONDS:
        raise Deferred(int((time.time() + seconds) * 1000))
    return seconds


def wait_turn(host: str, sleep: Callable[[float], None], tries: int | None = None,
              on_wait: Callable[[float], None] | None = None) -> None:
    """Sleep until the run's budget lets a request to host go: asked again after each wait, since
    another worker may have taken the minute's last request or the provider asked for more time
    meanwhile, and a wait for the next minute takes none of its allowance (gap T117). Deferred
    when it does not within tries waits."""
    budget = current()
    if budget is None:
        return
    waited_until = 0
    for _ in range(MAX_TURN_WAITS if tries is None else tries):
        wait = budget.wait_before(host, waited_until)
        if wait <= 0:
            return
        waited_until = int(budget.store.clock()) + int(wait * 1000)
        if on_wait is not None:
            on_wait(wait)
        sleep(wait)
    budget.deferred_until = until = int(budget.store.clock()) + 60_000
    raise Deferred(until)
