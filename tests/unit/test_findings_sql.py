"""The Findings page's sources scope asked of the database (gap T121; infra R36, T10): counts
grouped there and rows a page at a time, with the same rows, order and counts as filtering every
row in Python, which _matches still does for uploads. Invented values and names."""

import itertools

import pytest
from test_store import ENGINES, _reset_postgres, asset, start

from pii_app.api import findings as page_mod
from pii_app.api.findings import _matches, _SourceQuery, list_findings
from pii_app.policy.catalog import pack_entities
from pii_app.schema import Anchor, Fingerprint, StoredFinding
from pii_app.store import store as store_mod
from pii_app.store.store import Store

ENTITIES = ["EMAIL", "PHONE", "IN_AADHAAR", "SECRET", "CUSTOM_EMPLOYEE_CODE"]


@pytest.fixture
def pg_url():
    import os

    url = os.environ["PII_TEST_POSTGRES_URL"]
    _reset_postgres(url)
    return url


def stored(entity, n, path):
    return StoredFinding(
        segment_id="s1", start=0, end=5, entity=entity, detector="rules", id="x",
        anchor=Anchor(path="csv/row/2"), internal_label="CONFIDENTIAL", mappings=[],
        structural_path=path,
        fingerprint=Fingerprint(key_id="k1", normalization_version="1", digest=f"{entity}-{n}"))


@pytest.fixture(params=ENGINES)  # PostgreSQL too when PII_TEST_POSTGRES_URL is set
def store(request, tmp_path):
    if request.param == "postgres":
        url = request.getfixturevalue("pg_url")
    else:
        url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    instance = Store(url)
    n = 0
    for name, kind, files in (("HR share", "fs", ["staff.csv", "payroll_2026.csv", "notes.txt"]),
                              ("Sales_DB", "sql", ["crm.contacts", "crm.leads"]),
                              ("archive 100%", "s3", ["old/emails.csv"])):
        source_id = instance.ensure_source(name, kind)
        _, lease = start(instance, source_id)
        for f, locator in enumerate(files):
            items = []
            for e, entity in enumerate(ENTITIES):
                if (f + e) % 3 == 0:
                    continue
                for path in ("col/a", "col/b")[: 1 + (f + e) % 2]:
                    n += 1
                    items.append(stored(entity, n, path))
            instance.record_asset(lease, asset(locator), items)
        instance.finish_run(lease, "completed", {})
    every = instance.source_findings()
    for item in every[::4]:
        instance.suppress_finding(item["id"], "reviewed", "alex")
    yield instance
    instance.close()


def reference(store, status, category, pack, source, query):
    """The page as it was: every row read, then filtered and counted here."""
    rows = _SourceQuery(store, "").rows("all", None, None, None)
    pack_set = set(pack_entities(pack)) if pack else None
    matching = [r for r in rows if _matches(r, status, category, pack_set, source, query)]
    by_status = {s: sum(1 for r in rows if r["status"] == s
                        and _matches(r, "all", category, pack_set, source, query))
                 for s in page_mod.SOURCE_STATUSES}
    return matching, by_status


def test_every_filter_gives_the_rows_and_counts_filtering_every_row_gave(store):
    sources = {r["source_id"] for r in _SourceQuery(store, "").rows("all", None, None, None)}
    checked = 0
    for status, category, pack, source, query in itertools.product(
            ("needs_action", "all", "open", "not_sensitive"),
            (None, "pi", "cred", "custom", "phi"),
            (None, "GDPR", "DPDP"),
            (None, *sorted(sources)),
            ("", "csv", "HR", "email", "100%", "_db", "payroll_2", "no such thing")):
        want, want_counts = reference(store, status, category, pack, source, query)
        got = list_findings(store, "sources", status=status, category=category, pack=pack,
                            source=source, query=query, offset=0, limit=10_000)
        assert [r["id"] for r in got["rows"]] == [r["id"] for r in want]
        assert got["rows"] == want
        assert got["total"] == len(want) and got["status_counts"] == want_counts
        checked += bool(want)
    assert checked > 100  # most combinations find something


def test_pages_are_slices_of_the_whole_list(store):
    whole = list_findings(store, "sources", status="all", limit=10_000)["rows"]
    pages = [list_findings(store, "sources", status="all", offset=o, limit=7)["rows"]
             for o in range(0, len(whole), 7)]
    assert [r for p in pages for r in p] == whole and len(pages) > 3


def test_counts_category_and_types_match_the_rows(store):
    page = list_findings(store, "sources", status="all", limit=10_000)
    rows = page["rows"]
    for entry in page["category_counts"]:
        for state in page_mod.SOURCE_STATUSES:
            assert entry[state] == sum(1 for r in rows if r["category"] == entry["id"]
                                       and r["status"] == state)
    for entry in page["type_counts"]:
        assert entry["count"] == sum(1 for r in rows if r["entity"] == entry["entity"]
                                     and r["status"] == "open")
    names = {s["name"] for s in list_findings(store, "sources", query="no such thing")["sources"]}
    assert names == {"HR share", "Sales_DB", "archive 100%"}  # the picker ignores the search


def test_a_page_reads_one_page_of_rows(store, monkeypatch):
    """The rows query is limited in the database, never sliced after reading all."""
    seen = []
    real = store.source_findings

    def spy(**kwargs):
        rows = real(**kwargs)
        seen.append(len(rows))
        return rows

    monkeypatch.setattr(store, "source_findings", spy)
    list_findings(store, "sources", status="all", limit=5)
    assert seen == [5]


def test_one_finding_and_the_export_are_asked_alike(store):
    from pii_app.api.findings import export_csv, finding_detail

    [first] = list_findings(store, "sources", status="all", limit=1)["rows"]
    detail = finding_detail(store, "sources", first["id"])
    assert detail is not None and detail["id"] == first["id"] and detail["history"][0]["what"] == "found"
    assert finding_detail(store, "sources", "no-such-id") is None
    lines = "".join(export_csv(store, "sources", "all", None, None, None, "crm")).splitlines()
    want = reference(store, "all", None, None, None, "crm")[0]
    assert len(lines) - 1 == len(want) > 0


# gap T132 (infra T10, R22): keyset pages, the rows after a given row in the list's order
def keyset_pages(store, size, **filters):
    pages, after = [], None
    while True:
        page = list_findings(store, "sources", limit=size, after=after, **filters)
        pages.append(page["rows"])
        after = page["next_after"]
        if after is None:
            return pages


def test_keyset_pages_are_the_whole_list_in_order(store):
    sources = sorted({r["source_id"] for r in _SourceQuery(store, "").rows("all", None, None, None)})
    for filters in ({"status": "all"}, {"status": "needs_action"}, {"status": "not_sensitive"},
                    {"status": "all", "source": sources[0]}, {"status": "all", "query": "csv"},
                    {"status": "open", "category": "pi", "pack": "GDPR"}):
        whole = list_findings(store, "sources", limit=10_000, **filters)
        for size in (1, 4, 7):
            pages = keyset_pages(store, size, **filters)
            assert [r for p in pages for r in p] == whole["rows"], (filters, size)
            assert all(len(p) == size for p in pages[:-1])
    assert len(keyset_pages(store, 4, status="all")) > 5


def test_a_row_marked_meanwhile_shifts_no_keyset_page(store):
    """On the needs-action tab a reviewer's mark takes a row out: an offset page then skips the
    row that moved up into its place; the keyset page after the last row seen does not."""
    first = list_findings(store, "sources", status="needs_action", limit=5)
    store.suppress_finding(first["rows"][0]["id"], "reviewed", "alex")
    whole = list_findings(store, "sources", status="needs_action", limit=10_000)["rows"]
    want = [r["id"] for r in whole]
    start = want.index(first["rows"][-1]["id"]) + 1
    keyset = list_findings(store, "sources", status="needs_action", limit=5,
                           after=first["next_after"])["rows"]
    assert [r["id"] for r in keyset] == want[start:start + 5]
    by_offset = list_findings(store, "sources", status="needs_action", offset=5, limit=5)["rows"]
    assert by_offset[0]["id"] == want[start + 1]  # the offset page skipped want[start]


def test_a_keyset_page_reads_one_page_of_rows(store, monkeypatch):
    after = list_findings(store, "sources", status="all", limit=30)["next_after"]
    seen = []
    real = store.source_findings

    def spy(**kwargs):
        rows = real(**kwargs)
        seen.append((kwargs["after"], kwargs["offset"], len(rows)))
        return rows

    monkeypatch.setattr(store, "source_findings", spy)
    list_findings(store, "sources", status="all", limit=5, after=after)
    assert seen == [(after, 0, 5)]


def test_an_unknown_row_to_page_after_is_refused(store):
    with pytest.raises(LookupError):
        list_findings(store, "sources", status="all", after="no-such-id")
    last = list_findings(store, "sources", status="all", limit=10_000)
    assert last["next_after"] is None


# Review fix (gap T121): the GROUP BY runs only when counts, names or a filter need it
def test_one_finding_and_a_plain_export_count_nothing(store, monkeypatch):
    from pii_app.api.findings import export_csv, finding_detail

    [first] = list_findings(store, "sources", status="all", limit=1)["rows"]
    calls = []
    real = store.source_finding_groups
    monkeypatch.setattr(store, "source_finding_groups",
                        lambda **kw: calls.append(kw) or real(**kw))
    assert finding_detail(store, "sources", first["id"]) is not None
    "".join(export_csv(store, "sources", "all", None, None, None, ""))
    assert calls == []
    "".join(export_csv(store, "sources", "all", "pi", None, None, ""))  # a category needs names
    assert len(calls) == 1


# Review fix (gap T121, T132): the export reads sources a keyset page at a time
def test_the_export_reads_sources_a_page_at_a_time(store, monkeypatch):
    from pii_app.api import findings as module

    monkeypatch.setattr(module, "EXPORT_PAGE", 3)
    want = reference(store, "all", None, None, None, "")[0]
    asked = []
    real = store.source_findings
    monkeypatch.setattr(store, "source_findings",
                        lambda **kw: asked.append((kw["limit"], kw["after"])) or real(**kw))
    lines = "".join(module.export_csv(store, "sources", "all", None, None, None, "")).splitlines()
    assert len(lines) - 1 == len(want) > 6
    assert all(limit == 3 for limit, _ in asked) and asked[0][1] is None
    assert len(asked) == len(want) // 3 + 1 and len({a for _, a in asked}) == len(asked)


def test_the_export_reads_its_first_page_before_it_starts(store, monkeypatch):
    """A query that fails fails the request, not a download already under way."""
    from pii_app.api.findings import export_csv

    def broken(**kw):
        raise RuntimeError("database gone")

    monkeypatch.setattr(store, "source_findings", broken)
    with pytest.raises(RuntimeError):
        export_csv(store, "sources", "all", None, None, None, "")


# Review fix (gap T132): a page asked by `after` does not claim an offset it never counted
def test_a_keyset_page_has_no_offset(store):
    first = list_findings(store, "sources", status="all", limit=2)
    assert first["offset"] == 0
    later = list_findings(store, "sources", status="all", limit=2, after=first["next_after"])
    assert later["offset"] is None
