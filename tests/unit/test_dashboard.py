"""The Overview's estate cards (web W111): connected sources by family (only families in use),
objects by the inventory's shapes (upload files included), and how far they were read (sampled is
never "in full"). Counts only, never a name or locator. Invented values."""

import json
import time
import typing
from collections import Counter

from test_overview import scanned, scheduled
from test_worker import EMAIL_TEXT, env  # noqa: F401  (fixture)

from pii_app.api import inventory
from pii_app.api.dashboard import FAMILIES, FAMILY_ORDER, estate, shape_of_file
from pii_app.api.overview import overview
from pii_app.jobs.jobs import Job

NOW = int(time.time() * 1000)


def test_an_empty_store_has_no_family_object_or_read(env):  # noqa: F811
    store, _ = env
    view = overview(store, NOW, 8)
    assert view["source_families"] == []
    assert view["objects"] == {"total": 0, "from_sources": 0, "upload_files": 0, "shapes": [], "types": []}
    assert view["discovery"] == {"total": 0, "read_in_full": 0, "sampled": 0, "partly_read": 0,
                                 "not_read": 0}
    assert view["elements"] == {"tables": 0, "listed": 0, "read": 0}  # web W129


def test_a_folder_source_and_an_upload_are_counted_as_objects(env, tmp_path):  # noqa: F811
    store, storage = env
    scheduled(store, tmp_path)
    scanned(store, storage, [EMAIL_TEXT, b"nothing here\n"])
    view = overview(store, int(time.time() * 1000), 8)
    assert view["source_families"] == [{"id": "file_storage", "count": 1}]
    assert view["objects"] == {"total": 3, "from_sources": 1, "upload_files": 2,
                               "shapes": [{"id": "unstructured", "count": 3}],
                               "types": [{"id": "file", "count": 3}]}  # web W117: an upload's file is a file
    assert view["discovery"] == {"total": 3, "read_in_full": 3, "sampled": 0, "partly_read": 0,
                                 "not_read": 0}
    text = json.dumps({k: view[k] for k in ("source_families", "objects", "discovery")})
    assert "a.txt" not in text and "file-0" not in text and "share" not in text


def test_every_connector_kind_has_a_family():
    kinds = {typing.get_args(model.model_fields["kind"].annotation)[0]
             for model in typing.get_args(Job.model_fields["source"].annotation)}
    assert kinds == set(FAMILIES)
    assert set(FAMILIES.values()) < set(FAMILY_ORDER)


class FakeStore:
    """Only what estate reads: each source's listed assets and newest finished run."""

    def __init__(self, assets):
        self.assets = assets

    def inventory_assets(self, source_id):
        return self.assets[source_id]

    def latest_finished_runs(self):
        return {source_id: "run-1" for source_id in self.assets}


def asset(locator, coverage, kind=None):
    return {"id": locator, "locator": locator, "coverage": coverage,
            "asset_metadata": {"kind": kind} if kind else {}, "read_ms": 1}


def test_families_sort_by_count_and_reads_keep_sampled_apart():
    inventory.clear_caches()
    store = FakeStore({
        "db1": [asset("t1", "full", "table"), asset("t2", "sampled:100/5000", "table"),
                asset("t3", "metadata_only", "table")],
        "db2": [asset("c1", "failed:read_error", "collection")],
        "mail": [asset("box-a/m1", "full"), asset("box-a/m2", "failed:too_large"),
                 asset("box-b/m3", "full")],
        "files": [asset("x.json", "partial:ocr_timeout")],
    })
    sources = [{"id": "db1", "kind": "sql"}, {"id": "db2", "kind": "mongodb"},
               {"id": "mail", "kind": "m365mail"}, {"id": "files", "kind": "fs"},
               {"id": "db3", "kind": "sql"}]
    store.assets["db3"] = []
    view = estate(store, sources, Counter({"structured": 1}), Counter({"scanned": 1}))
    assert view["source_families"] == [{"id": "relational", "count": 2},
                                       {"id": "file_storage", "count": 1},
                                       {"id": "email_chat", "count": 1},
                                       {"id": "non_relational", "count": 1}]
    # a mailbox is one object, read only as well as its worst message
    assert view["objects"]["shapes"] == [{"id": "structured", "count": 4},
                                         {"id": "semi_structured", "count": 4}]
    assert view["discovery"] == {"total": 8, "read_in_full": 3, "sampled": 1, "partly_read": 2,
                                 "not_read": 2}
    # web W117: by the inventory's object type too, most first, a tie by name
    # (x.json and the upload's file are files)
    assert view["objects"]["types"] == [{"id": "table", "count": 3}, {"id": "file", "count": 2},
                                        {"id": "mailbox", "count": 2}, {"id": "collection", "count": 1}]
    inventory.clear_caches()


def test_an_upload_file_is_shaped_as_the_inventory_shapes_a_file():
    assert shape_of_file(".csv") == "structured"
    assert shape_of_file("notes.JSON") == "semi_structured"
    assert shape_of_file(".heic") == "unstructured"
    assert shape_of_file("no-extension") == "unknown"


# --- web W129 (the user's choice 2026-12-05): a data element is a column, counted in tables -----

def table(locator, coverage, columns, **skipped):
    return {"id": locator, "locator": locator, "coverage": coverage, "read_ms": 1,
            "asset_metadata": {"kind": "table", "column_names": columns, **skipped}}


def test_columns_listed_and_read_count_only_what_a_read_took_values_from():
    assert inventory.columns_of({"column_names": ["a", "b", "c"]}, "full") == Counter(tables=1, listed=3, read=3)
    assert inventory.columns_of({"column_names": ["a", "b"]}, "sampled:10/900")["read"] == 2  # a sample reads every column
    assert inventory.columns_of({"column_names": ["a", "b"]}, "metadata_only")["read"] == 0
    assert inventory.columns_of({"column_names": ["a", "b"]}, "failed:sql_read_failed")["read"] == 0
    skipped = {"column_names": ["a", "b", "c", "d"], "binary_columns_skipped": ["b"],
               "compound_fields_skipped": ["c"]}
    assert inventory.columns_of(skipped, "partial:binary_columns_skipped") == Counter(tables=1, listed=4, read=2)
    assert inventory.columns_of({"kind": "file"}, "full") == Counter()  # a file has no columns


def test_elements_are_summed_over_the_sources_tables_only():
    inventory.clear_caches()
    store = FakeStore({
        "db": [table("t1", "full", ["id", "email", "photo"], binary_columns_skipped=["photo"]),
               table("t2", "metadata_only", ["name", "dob"])],
        "crm": [table("Contact", "sampled:100/4000", ["Email", "Phone"])],
        "files": [asset("x.csv", "full")],
    })
    view = estate(store, [{"id": "db", "kind": "sql"}, {"id": "crm", "kind": "salesforce"},
                          {"id": "files", "kind": "fs"}], Counter({"structured": 1}), Counter({"scanned": 1}))
    assert view["elements"] == {"tables": 3, "listed": 7, "read": 4}
    inventory.clear_caches()
