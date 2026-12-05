"""web W114: the Data Inventory as the Data Ecosystem design: a system's family, the shape most
of its objects have and its size (the sizes its connector recorded, never guessed for a table);
an object's size and records; every object across the systems (the Data Objects tab); and the
uploaded files as a place of their own, never added into the systems' counts (web K15).
Invented values only."""

import pytest
from test_inventory import fresh_caches, labelled, record, run, store  # noqa: F401  (fixtures)
from test_inventory_api import KEYS, client  # noqa: F401  (fixture)
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.api import inventory as inv
from pii_app.api.overview import category_of


def systems(db):
    return {r["name"]: r for r in inv.inventory(db, inv.Filters())["systems"]}


def test_a_system_carries_its_family_shape_and_recorded_size(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.pdf", metadata={"size_bytes": 1_000}), [labelled("d1")]),
                       (record("b.docx", metadata={"size_bytes": 500}), []),
                       (record("c.csv"), [])])  # no size recorded: left out, never guessed
    db = store.ensure_source("hr", "sql")
    run(store, db, [(record("people", metadata={"kind": "table", "rows_total": 1200}), [])])
    store.add_saved_source("crm", "salesforce", None, "admin", False, settings={})
    rows = systems(store)
    assert (rows["share"]["family"], rows["share"]["shape"]) == ("file_storage", "unstructured")
    assert (rows["share"]["size_bytes"], rows["share"]["sized"]) == (1_500, 2)
    assert (rows["hr"]["family"], rows["hr"]["shape"]) == ("relational", "structured")
    assert (rows["hr"]["size_bytes"], rows["hr"]["sized"]) == (None, 0)  # a table has no size
    assert (rows["crm"]["family"], rows["crm"]["shape"], rows["crm"]["size_bytes"]) == (
        "enterprise_apps", None, None)  # not scanned yet

    view = inv.system_objects(store, "hr", inv.Filters())
    assert view["system"]["shape"] == "structured"
    [table] = view["objects"]
    assert (table["records"], table["size_bytes"]) == (1200, None)
    files = {o["name"]: o for o in inv.system_objects(store, "share", inv.Filters())["objects"]}
    assert (files["a.pdf"]["size_bytes"], files["a.pdf"]["records"]) == (1_000, None)
    assert files["c.csv"]["size_bytes"] is None


def test_a_mailbox_size_is_its_messages_and_odd_values_are_not_sizes(store):  # noqa: F811
    mail = store.ensure_source("mail", "m365mail")
    run(store, mail, [(record("[EMAIL#ab12cd34]/m1", metadata={"size_bytes": 300}), []),
                      (record("[EMAIL#ab12cd34]/m2", metadata={"size_bytes": 200}), []),
                      (record("[EMAIL#ab12cd34]/m3", metadata={"size_bytes": "big"}), []),
                      (record("[EMAIL#ab12cd34]/m4", metadata={"size_bytes": True}), [])])
    [box] = inv.system_objects(store, "mail", inv.Filters())["objects"]
    assert box["size_bytes"] == 500
    assert (systems(store)["mail"]["size_bytes"], systems(store)["mail"]["sized"]) == (500, 2)


def test_every_object_across_the_systems_by_system_then_name(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("b.csv", "failed:read_error"), []),
                       (record("a.pdf", metadata={"size_bytes": 10}), [labelled("d1")])])
    hr = store.ensure_source("hr", "sql")
    run(store, hr, [(record("people", "sampled:10/100", {"kind": "table", "rows_total": 100}), [])])
    store.add_saved_source("crm", "salesforce", None, "admin", False, settings={})
    page = inv.all_objects(store)
    assert [(o["system"], o["name"]) for o in page["objects"]] == [
        ("hr", "people"), ("share", "a.pdf"), ("share", "b.csv")]
    assert page["total"] == 3 and page["page"] == 10
    people, pdf, csv = page["objects"]
    assert (people["records"], people["coverage"]["worst"], people["kind"]) == (100, "sampled", "sql")
    assert (pdf["size_bytes"], pdf["shape"], pdf["coverage"]["worst"]) == (10, "unstructured", "complete")
    assert csv["coverage"]["worst"] == "failed"
    assert [o["name"] for o in inv.all_objects(store, q="A.P")["objects"]] == ["a.pdf"]
    assert [o["name"] for o in inv.all_objects(store, q="hr")["objects"]] == ["people"]  # by system
    second = inv.all_objects(store, offset=2, limit=10)
    assert [o["name"] for o in second["objects"]] == ["b.csv"] and second["total"] == 3


def test_uploaded_files_are_their_own_place_never_added_to_the_systems(env):  # noqa: F811
    db, storage = env
    draft = db.create_draft_scan("not started", "alex", retention_days=7)
    scan_id = make_scan(db, storage, [EMAIL_TEXT, b"nothing sensitive here\n"])
    assert make_worker(db, storage).run_once() is True
    db.ensure_source("share", "fs")
    view = inv.upload_files(db)
    assert view["summary"] == {"files": 2, "scans": 1,
                               "size_bytes": len(EMAIL_TEXT) + len(b"nothing sensitive here\n"),
                               "findings": 1, "shape": "unstructured",
                               "coverage": {"scanned": 2, "partial": 0, "not_scanned": 0, "failed": 0},
                               "by_category": {category_of("EMAIL"): 1}, "found": {"yes": 1, "no": 1}}  # web W132
    first, second = view["files"]
    assert (first["name"], first["scan_id"], first["findings"], first["coverage"]) == (
        "file-0.txt", scan_id, 1, "scanned")
    assert second["findings"] == 0 and first["scan_name"] == "Q3 records"
    assert draft not in {f["scan_id"] for f in view["files"]}  # a draft is not uploaded yet
    assert [f["name"] for f in inv.upload_files(db, q="-1")["files"]] == ["file-1.txt"]
    assert inv.upload_files(db, offset=1, limit=10)["total"] == 2
    assert inv.inventory(db, inv.Filters())["estate"]["objects"] == 0  # never in the systems


def test_a_file_still_in_its_scan_counts_as_not_scanned_and_has_no_findings_yet(env):  # noqa: F811
    db, storage = env
    make_scan(db, storage, [EMAIL_TEXT])  # queued, not run
    view = inv.upload_files(db)
    assert view["summary"]["coverage"]["not_scanned"] == 1 and view["summary"]["findings"] == 0
    assert view["files"][0]["findings"] is None


@pytest.mark.parametrize("path", ["/v1/inventory/objects?limit=7", "/v1/inventory/sources/share?limit=1000"])
def test_page_sizes_are_the_offered_ones(client, path):  # noqa: F811
    response = client.get(path, headers={"X-API-Key": KEYS["viewer"]})
    assert (response.status_code, response.json()["detail"]) == (422, "inventory_unknown_limit")


def test_the_routes_page_any_role_and_say_when_uploads_are_off(client):  # noqa: F811
    headers = {"X-API-Key": KEYS["viewer"]}
    body = client.get("/v1/inventory/objects?limit=25&q=x", headers=headers).json()
    assert body == {"objects": [], "total": 0, "offset": 0, "page": 25,
                    "statuses": {"discovered": 0, "partly_read": 0, "failed": 0}}
    system = client.get("/v1/inventory/sources/share?limit=10", headers=headers).json()
    assert system["page"] == 10 and system["system"]["family"] == "file_storage"
    off = client.get("/v1/inventory/uploads", headers=headers)  # no data directory here
    assert (off.status_code, off.json()["detail"]) == (503, "upload_scans_not_configured")
    assert client.get("/v1/inventory/objects").status_code == 401


# --- web W115: discovery status, per-type counts and the Data Objects tab's findings ---------

def test_objects_carry_a_discovery_status_counted_and_filtered(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.pdf"), [labelled("d1"), labelled("d2")]),
                       (record("b.csv", "failed:read_error"), []),
                       (record("c.txt", "partial:too_large"), []),
                       (record("d.txt", "sampled:5/10"), [])])
    hr = store.ensure_source("hr", "sql")
    run(store, hr, [(record("people", "metadata_only", {"kind": "table"}), [])])
    view = inv.system_objects(store, "share", inv.Filters())
    assert view["statuses"] == {"discovered": 2, "partly_read": 1, "failed": 1}
    only = inv.system_objects(store, "share", inv.Filters(), status="failed")
    assert [o["name"] for o in only["objects"]] == ["b.csv"] and only["total"] == 1
    assert only["statuses"] == view["statuses"]  # the counts ignore the status chosen

    every = inv.all_objects(store)
    assert every["statuses"] == {"discovered": 2, "partly_read": 2, "failed": 1}  # column names only: partly read
    assert [o["name"] for o in inv.all_objects(store, status="partly_read")["objects"]] == ["people", "c.txt"]
    assert [o["name"] for o in inv.all_objects(store, system="hr")["objects"]] == ["people"]
    assert inv.all_objects(store, object_type="table")["total"] == 1
    assert inv.all_objects(store, system="nowhere")["total"] == 0


def test_the_objects_tab_carries_a_page_of_findings_with_counts_per_type(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.pdf"), [labelled("d1"), labelled("d2")]), (record("b.txt"), [])])
    pdf, txt = inv.all_objects(store)["objects"]
    assert pdf["needs_action"] == 2 and pdf["risk"] in ("RESTRICTED", "CONFIDENTIAL")
    assert [(t["category"], t["count"]) for t in pdf["types"]] == [(pdf["types"][0]["category"], 2)]
    assert (txt["needs_action"], txt["risk"], txt["types"]) == (0, "none_found", [])
    [opened] = [o for o in inv.system_objects(store, "share", inv.Filters())["objects"] if o["name"] == "a.pdf"]
    assert opened["types"][0]["count"] == 2  # the same count on the system's page


@pytest.mark.parametrize("path", ["/v1/inventory/objects?status=done", "/v1/inventory/sources/share?status=x",
                                  "/v1/inventory/objects?object_type=row"])
def test_statuses_and_object_types_are_the_known_ones(client, path):  # noqa: F811
    response = client.get(path, headers={"X-API-Key": KEYS["viewer"]})
    assert response.status_code == 422


def test_the_objects_route_filters_and_counts(client):  # noqa: F811
    body = client.get("/v1/inventory/objects?status=failed&system=share&object_type=file",
                      headers={"X-API-Key": KEYS["viewer"]}).json()
    assert body == {"objects": [], "total": 0, "offset": 0, "page": 10,
                    "statuses": {"discovered": 0, "partly_read": 0, "failed": 0}}


# --- web W130 (08, the user's choice 1A): a source's data elements are its tables' columns --------

def test_a_source_carries_its_tables_columns_listed_and_read(store):  # noqa: F811
    db = store.ensure_source("core", "sql")
    run(store, db, [(record("people", metadata={"kind": "table", "column_names": ["id", "email", "photo"],
                                                "binary_columns_skipped": ["photo"]}), []),
                    (record("cards", "metadata_only", {"kind": "table", "column_names": ["pan", "cvv"]}), [])])
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.csv"), [])])
    rows = systems(store)
    assert rows["core"]["elements"] == {"tables": 2, "listed": 5, "read": 2}
    assert rows["share"]["elements"] is None  # a folder holds no table: no elements, never 0 of 0


# --- web W131 (08c): each object names the run of its newest read (Last Job) --------------------

def test_an_object_names_the_run_that_last_read_it(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.pdf"), []), (record("b.txt"), [])])
    first = store.latest_finished_runs()[share]
    run(store, share, [(record("a.pdf"), [])])
    second = store.latest_finished_runs()[share]
    by_name = {o["name"]: o for o in inv.all_objects(store)["objects"]}
    assert first != second and by_name["a.pdf"]["last_run"] == second
    page = {o["name"]: o for o in inv.system_objects(store, "share", inv.Filters())["objects"]}
    assert page["a.pdf"]["last_run"] == second


# --- web W132 (08b): a source's objects by findings found, category and extension; a table's
# columns; an uploaded file's items by data type ---------------------------------------------

def test_a_source_filters_by_found_category_and_extension_and_counts_them(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.pdf"), [labelled("d1"), labelled("d2")]),
                       (record("b.PDF"), [labelled("d3", entity="IBAN")]),
                       (record("c.txt"), []), (record("notes"), []),
                       (record("d.txt", "failed:read_error"), [])])
    view = inv.system_objects(store, "share", inv.Filters())
    assert view["found_counts"] == {"yes": 2, "no": 3}
    assert inv.system_objects(store, "share", inv.Filters(), found="no")["system"]["found"] == {"yes": 2, "no": 3}
    assert view["extensions"] == [{"extension": ".pdf", "count": 2}, {"extension": ".txt", "count": 2}]
    names = lambda **kw: [o["name"] for o in inv.system_objects(store, "share", inv.Filters(), **kw)["objects"]]  # noqa: E731
    assert sorted(names(found="no")) == ["c.txt", "d.txt", "notes"]
    assert sorted(names(extension=".pdf")) == ["a.pdf", "b.PDF"]  # the extension in lower case
    assert names(category=category_of("IBAN")) == ["b.PDF"]
    failed = inv.system_objects(store, "share", inv.Filters(), status="failed")
    assert failed["found_counts"] == {"yes": 0, "no": 1}  # under the status chosen
    only_found = inv.system_objects(store, "share", inv.Filters(), found="yes")
    assert only_found["statuses"] == {"discovered": 2, "partly_read": 0, "failed": 0}  # under found
    assert inv.extension_of({"object_type": "table", "name": "x.csv"}) is None
    assert inv.extension_of({"object_type": "file", "name": "dir.v2/README"}) is None


def test_a_table_carries_its_columns_listed_and_read(store):  # noqa: F811
    db = store.ensure_source("core", "sql")
    run(store, db, [(record("people", metadata={"kind": "table", "column_names": ["id", "email", "photo"],
                                                "binary_columns_skipped": ["photo"]}), []),
                    (record("cards", "metadata_only", {"kind": "table", "column_names": ["pan", "cvv"]}), [])])
    by_name = {o["name"]: o for o in inv.system_objects(store, "core", inv.Filters())["objects"]}
    assert by_name["people"]["elements"] == {"listed": 3, "read": 2}
    assert by_name["cards"]["elements"] == {"listed": 2, "read": 0}  # column names only: none read


def test_an_uploaded_file_carries_its_items_by_type_and_filters_by_found(env):  # noqa: F811
    db, storage = env
    make_scan(db, storage, [EMAIL_TEXT, b"nothing sensitive here\n"])
    assert make_worker(db, storage).run_once() is True
    view = inv.upload_files(db)
    assert view["found_counts"] == {"yes": 1, "no": 1} and view["searched"] == 2
    first, second = view["files"]
    assert [(t["entity"], t["count"]) for t in first["types"]] == [("EMAIL", 1)] and second["types"] == []
    assert [f["name"] for f in inv.upload_files(db, found="no")["files"]] == ["file-1.txt"]


@pytest.mark.parametrize("path", ["/v1/inventory/sources/share?category=nope", "/v1/inventory/sources/share?ext=pdf",
                                  "/v1/inventory/sources/share?found=maybe"])  # uploads are off on this client
def test_the_new_filters_are_checked(client, path):  # noqa: F811
    assert client.get(path, headers={"X-API-Key": KEYS["viewer"]}).status_code == 422
