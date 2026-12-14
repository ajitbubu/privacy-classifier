"""web W135: the Overview and the Findings page read every listed upload scan in a few
queries, not several per scan. results_of gives each scan exactly what results() gives it
(live, approved, kept, deleted files); the number of queries stays the same as scans are
added; the Findings cap still cuts the oldest scans first. Invented values."""

import pytest
import sqlalchemy as sa
from test_decisions import PHONE_AND_EMAIL
from test_overview import NOW, redact_all, scanned
from test_worker import EMAIL_TEXT, env  # noqa: F401  (fixture)

from pii_app.api import findings
from pii_app.api.findings import list_findings
from pii_app.api.overview import overview
from pii_app.store.retention import delete_scan_files
from pii_app.transform.results import results, results_of


class Queries:
    """Counts the statements the store sends while in use."""

    def __init__(self, engine):
        self.engine, self.count = engine, 0

    def _on(self, *_):
        self.count += 1

    def __enter__(self):
        sa.event.listen(self.engine, "before_cursor_execute", self._on)
        return self

    def __exit__(self, *_):
        sa.event.remove(self.engine, "before_cursor_execute", self._on)


def scans_of_every_kind(store, storage):
    awaiting = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    redacted = scanned(store, storage, [PHONE_AND_EMAIL])
    redact_all(store, storage, redacted)
    kept = scanned(store, storage, [PHONE_AND_EMAIL])
    store.set_type_decision(kept, "PHONE", "keep", None, "Helpline", "alex")
    redact_all(store, storage, kept)
    deleted = scanned(store, storage, [EMAIL_TEXT])
    redact_all(store, storage, deleted)
    delete_scan_files(store, storage, deleted, "user", "alex")
    return awaiting, redacted, kept, deleted


def test_results_of_gives_each_scan_what_results_gives_it(env):  # noqa: F811
    store, storage = env
    ids = scans_of_every_kind(store, storage)
    many = results_of(store, store.list_scans())
    assert set(many) == set(ids)
    for scan_id in ids:
        assert many[scan_id] == results(store, scan_id)
    # each scan keeps its own approval's decisions: one redacted, one kept, one awaiting
    awaiting, redacted, kept, deleted = ids
    assert many[awaiting]["totals"]["awaiting"] == 3
    assert many[redacted]["totals"]["redacted"] == 2
    assert many[kept]["totals"]["not_redacted"] == 1 and many[kept]["totals"]["redacted"] == 1
    assert many[deleted]["from_snapshot"]


def test_results_of_no_scans_reads_nothing(env):  # noqa: F811
    store, _ = env
    with Queries(store.engine) as q:
        assert results_of(store, []) == {}
    assert q.count == 0


def queries_for(store, read):
    with Queries(store.engine) as q:
        read()
    return q.count


@pytest.mark.parametrize("read", [
    lambda store: overview(store, NOW, 8),
    lambda store: list_findings(store, "uploads", status="all"),
], ids=["overview", "findings"])
def test_queries_do_not_grow_with_the_number_of_scans(env, read):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    redact_all(store, storage, store.list_scans()[0]["id"])
    one = queries_for(store, lambda: read(store))
    for _ in range(4):
        scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
        redact_all(store, storage, scan_id)
    assert queries_for(store, lambda: read(store)) == one


def test_findings_cap_cuts_the_oldest_scans_first(env, monkeypatch):  # noqa: F811
    store, storage = env
    older = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    newer = scanned(store, storage, [PHONE_AND_EMAIL])  # two items
    monkeypatch.setattr(findings, "MAX_ROWS", 3)
    page = list_findings(store, "uploads", status="all", limit=10)
    assert page["truncated"] and page["total"] == 3
    assert [r["source_id"] for r in page["rows"]] == [newer, newer, older]
    monkeypatch.setattr(findings, "MAX_ROWS", 100)
    page = list_findings(store, "uploads", status="all", limit=10)
    assert not page["truncated"] and page["total"] == 5


# Review fix (web W135): the cap is a LIMIT in the database, the scans taken in the order given
def test_the_findings_cap_is_asked_of_the_database(env):  # noqa: F811
    store, storage = env
    older = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    newer = scanned(store, storage, [PHONE_AND_EMAIL])
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_):
        statements.append(statement)

    sa.event.listen(store.engine, "before_cursor_execute", seen)
    try:
        got = store.upload_occurrences_of({older: None, newer: None}, limit=3)
    finally:
        sa.event.remove(store.engine, "before_cursor_execute", seen)
    assert any("LIMIT" in s.upper() for s in statements)
    assert list(got) == [older] and len(got[older]) == 3
    both = store.upload_occurrences_of({newer: None, older: None}, limit=3)
    whole = store.upload_occurrences_of({newer: None, older: None})
    assert both == {newer: whole[newer], older: whole[older][:1]}


# Review fix (web W135): live scans are read a batch at a time, never all values at once
def test_results_of_reads_live_scans_a_batch_at_a_time(env, monkeypatch):  # noqa: F811
    from pii_app.transform import results as module

    store, storage = env
    ids = [scanned(store, storage, [PHONE_AND_EMAIL]) for _ in range(5)]
    whole = results_of(store, store.list_scans())
    monkeypatch.setattr(module, "RESULTS_BATCH", 2)
    asked: list[int] = []
    real = store.outcome_values_of
    monkeypatch.setattr(store, "outcome_values_of",
                        lambda approvals: asked.append(len(approvals)) or real(approvals))
    assert results_of(store, store.list_scans()) == whole and set(whole) == set(ids)
    assert asked == [2, 2, 1]
