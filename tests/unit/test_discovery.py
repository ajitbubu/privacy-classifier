"""Paged discovery (gap T113; the scale plan's S3): a run takes its source's listing a page at a
time (connectors.base.discover pages; LegacyAdapter pages today's list_assets()) and reads each
page before asking for the next, so a run's memory does not grow with the number of objects. The
total is known once the listing ends; a listing that fails part way ends the run as failed, the
objects read keep their results and the others their earlier state. Invented names only."""

import tracemalloc

import pytest
from test_folder_sources import CONFIG, KEYRING, SETTINGS  # noqa: F401
from test_worker import env  # noqa: F401  (fixture)

from pii_app.connectors import base
from pii_app.connectors.base import AssetRef, LegacyAdapter, Page, SourceError
from pii_app.jobs.jobs import Job, run_job
from pii_app.pipeline import Pipeline


class Listed:
    """A source of `count` small text objects; counts how far its listing has got ahead of the
    reads, and fails after `fail_after` objects if set."""

    kind = "fs"

    def __init__(self, count, fail_after=None):
        self.count, self.fail_after = count, fail_after
        self.listed = self.read_count = self.ahead = 0

    def list_assets(self):
        for i in range(self.count):
            if self.fail_after is not None and i == self.fail_after:
                raise SourceError("source_unreachable")
            self.listed += 1
            self.ahead = max(self.ahead, self.listed - self.read_count)
            yield AssetRef(f"dir/n{i}.txt", f"n{i}.txt", f"d{i}", {"size_bytes": 5})

    def read(self, ref):
        self.read_count += 1
        return b"hello"


def refs(count):
    return (AssetRef(f"dir/n{i}.txt", f"n{i}.txt", f"d{i}") for i in range(count))


class Generated:
    def __init__(self, count):
        self.count = count

    def list_assets(self):
        return refs(self.count)


def test_the_adapter_pages_a_listing_in_order_and_ends_with_no_cursor():
    adapter = LegacyAdapter(Generated(5), page_size=2)
    pages = [adapter.discover(None)]
    while pages[-1].cursor is not None:
        pages.append(adapter.discover(pages[-1].cursor))
    assert [[r.locator for r in p.items] for p in pages] == [
        ["dir/n0.txt", "dir/n1.txt"], ["dir/n2.txt", "dir/n3.txt"], ["dir/n4.txt"]]
    exact = LegacyAdapter(Generated(2), page_size=2)
    first = exact.discover(None)
    assert len(first.items) == 2 and exact.discover(first.cursor) == Page([], None)


def test_a_cursor_from_elsewhere_is_refused_never_a_fresh_start():
    adapter = LegacyAdapter(Generated(5), page_size=2)
    with pytest.raises(SourceError) as error:
        adapter.discover("1")  # never started here
    assert error.value.code == "listing_cursor_lost"
    first = adapter.discover(None)
    adapter.discover(first.cursor)
    with pytest.raises(SourceError):
        adapter.discover(first.cursor)  # the same page twice


def test_a_connector_with_its_own_discover_is_used_as_it_is():
    class Native:
        def discover(self, cursor):
            return Page([], None)

    native = Native()
    assert base.discovery(native) is native
    assert isinstance(base.discovery(Generated(1)), LegacyAdapter)


def test_a_million_object_listing_is_paged_in_bounded_memory():
    adapter = LegacyAdapter(Generated(1_000_000))
    tracemalloc.start()
    try:
        page, seen = adapter.discover(None), 0
        while True:
            seen += len(page.items)
            if page.cursor is None:
                break
            page = adapter.discover(page.cursor)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert seen == 1_000_000
    assert peak < 5_000_000  # a page at a time; the whole listing held would be hundreds of MB


def fs_job():
    return Job.model_validate({"version": 1, "name": "share", "source": {"kind": "fs",
                                                                         "root": "/unused"}})


def run(store, connector):
    return run_job(fs_job(), store=store, pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                   config=CONFIG, connector=connector)


def test_a_run_reads_each_page_before_listing_the_next(env, monkeypatch):  # noqa: F811
    store, _ = env
    monkeypatch.setattr(base, "PAGE_SIZE", 10)
    source = Listed(95)
    outcome = run(store, source)
    assert outcome.status == "completed" and source.read_count == 95
    assert source.ahead <= 10  # never more than a page listed ahead of the reads
    [latest] = store.source_runs(0)[0]
    assert (latest["assets_total"], latest["assets_done"]) == (95, 95)


def test_a_listing_that_fails_part_way_fails_the_run_and_keeps_what_was_read(env, monkeypatch):  # noqa: F811
    store, _ = env
    monkeypatch.setattr(base, "PAGE_SIZE", 10)
    assert run(store, Listed(30)).status == "completed"
    source_id = store.ensure_source("share", "fs")
    before = {a.locator: a.last_seen_run_id for a in store.assets_for_source(source_id)}
    outcome = run(store, Listed(30, fail_after=15))
    assert outcome.status == "failed" and outcome.summary["error"] == "source_unreachable"
    assert outcome.summary["assets"]  # what the run read before the listing failed
    after = {a.locator: a.last_seen_run_id for a in store.assets_for_source(source_id)}
    assert set(after) == set(before)  # nothing taken to be gone
    assert {k for k in after if after[k] == before[k]} >= {f"dir/n{i}.txt" for i in range(20, 30)}
    assert store.latest_run(source_id, ("completed", "partial")).id != outcome.run_id


def test_a_listing_that_fails_at_once_is_reported_as_before(env):  # noqa: F811
    store, _ = env
    outcome = run(store, Listed(5, fail_after=0))
    assert outcome.status == "failed" and outcome.summary["error"] == "source_unreachable"
    assert "assets" not in outcome.summary  # nothing was read: the summary is as it was
