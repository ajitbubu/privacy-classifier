"""web W119: business context for sources. Applications are their own list (name, organization,
department, owner); a source belongs to at most one, with its hosting and data residency.
Hosting is derived only where the connector alone makes it certain, and marked so; an admin's
value replaces it; otherwise "Not set", never guessed. Admin writes, any role reads, unknown
filter values refused. Invented values only."""

import sqlalchemy as sa
from test_inventory import fresh_caches, labelled, record, run, store  # noqa: F401  (fixtures)
from test_inventory_api import KEYS, client  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.api import inventory as inv
from pii_app.store import store as store_mod
from pii_app.store.store import StoreError


def systems(db, **filters):
    return {r["name"]: r for r in inv.inventory(db, inv.Filters(**filters))["systems"]}


def test_the_migration_adds_both_tables(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    store_mod.migrate(url)
    assert {"applications", "source_context"} <= set(sa.inspect(sa.create_engine(url)).get_table_names())


def test_an_application_is_named_once_and_changes_are_events(store):  # noqa: F811
    app = store.save_application(None, " Core Banking ", "Acme Bank", "Retail", "Asha", "alex")
    assert app["name"] == "Core Banking" and app["set_by"] == "alex"
    for bad, code in ((("",), "application_invalid"), (("Core Banking",), "application_name_taken"),
                      (("x" * 201,), "application_invalid")):
        try:
            store.save_application(None, bad[0], None, None, None, "alex")
            raise AssertionError("refused")
        except StoreError as exc:
            assert exc.code == code
    changed = store.save_application(app["id"], "Core Banking", "Acme Bank", "Payments", None, "sam")
    assert changed["department"] == "Payments" and changed["owner"] is None
    try:
        store.save_application("nope", "X", None, None, None, "alex")
        raise AssertionError("refused")
    except StoreError as exc:
        assert exc.code == "application_not_found"
    actions = [(e["kind"], e["action"]) for e in store.source_events()]
    assert actions[:2] == [("application", "app_changed"), ("application", "app_created")]


def test_a_source_gets_an_application_hosting_and_residency(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.csv"), [labelled("d1")])])
    app = store.save_application(None, "HR system", "Acme", "People", None, "alex")
    store.set_source_context("share", app["id"], "on_prem", " India ", "alex")
    row = systems(store)["share"]
    assert row["application"] == {"id": app["id"], "name": "HR system", "organization": "Acme",
                                  "department": "People"}
    assert (row["hosting"], row["hosting_derived"], row["residency"]) == ("on_prem", False, "India")
    assert store.source_events("share")[0]["action"] == "context_set"
    for args, code in ((("nowhere", None, None, None), "source_not_found"),
                       (("share", "nope", None, None), "application_not_found"),
                       (("share", None, "moon", None), "hosting_invalid"),
                       (("share", None, None, "x" * 101), "residency_invalid")):
        try:
            store.set_source_context(*args, "alex")
            raise AssertionError("refused")
        except StoreError as exc:
            assert exc.code == code


def test_hosting_is_derived_only_when_certain_and_an_admins_value_wins(store):  # noqa: F811
    store.add_saved_source("crm", "salesforce", None, "admin", False, settings={})
    store.add_saved_source("onprem-sp", "spserver", None, "admin", False, settings={})
    store.ensure_source("db", "sql")
    rows = systems(store)
    assert (rows["crm"]["hosting"], rows["crm"]["hosting_derived"]) == ("cloud", True)  # before a run
    assert (rows["onprem-sp"]["hosting"], rows["onprem-sp"]["hosting_derived"]) == ("on_prem", True)
    assert (rows["db"]["hosting"], rows["db"]["hosting_derived"]) == (None, False)  # never guessed
    store.set_source_context("db", None, "cloud", None, "alex")
    assert (systems(store)["db"]["hosting"], systems(store)["db"]["hosting_derived"]) == ("cloud", False)


def test_deleting_an_application_leaves_its_sources_without_one(store):  # noqa: F811
    store.ensure_source("share", "fs")
    app = store.save_application(None, "HR system", None, None, None, "alex")
    store.set_source_context("share", app["id"], None, "EU", "alex")
    assert store.delete_application(app["id"], "alex") is True
    assert store.delete_application(app["id"], "alex") is False
    row = systems(store)["share"]
    assert row["application"] is None and row["residency"] == "EU"


def test_the_systems_filter_by_application_organization_department_and_hosting(store):  # noqa: F811
    for name in ("a", "b", "c"):
        store.ensure_source(name, "fs")
    hr = store.save_application(None, "HR", "Acme", "People", None, "alex")
    pay = store.save_application(None, "Payments", "Acme", "Finance", None, "alex")
    store.set_source_context("a", hr["id"], "cloud", None, "alex")
    store.set_source_context("b", pay["id"], None, None, "alex")
    assert set(systems(store, application=hr["id"])) == {"a"}
    assert set(systems(store, application="none")) == {"c"}
    assert set(systems(store, organization="Acme")) == {"a", "b"}
    assert set(systems(store, department="Finance")) == {"b"}
    assert set(systems(store, hosting="not_set")) == {"b", "c"}
    assert set(systems(store, hosting="cloud", organization="Acme")) == {"a"}


def test_admins_write_any_role_reads_and_unknown_filters_are_refused(client):  # noqa: F811
    admin, viewer = {"X-API-Key": KEYS["admin"]}, {"X-API-Key": KEYS["viewer"]}
    body = {"name": "Core Banking", "organization": "Acme Bank", "department": "Retail"}
    assert client.post("/v1/applications", json=body, headers=viewer).status_code == 403
    created = client.post("/v1/applications", json=body, headers=admin)
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    assert client.post("/v1/applications", json=body, headers=admin).status_code == 409
    put = client.put("/v1/sources/share/context", headers=admin,
                     json={"application_id": app_id, "hosting": "on_prem", "residency": "India"})
    assert put.status_code == 200 and put.json()["set_by"] == "admin-person"
    assert client.put("/v1/sources/share/context", headers=admin, json={"hosting": "moon"}).status_code == 422
    assert client.put("/v1/sources/nope/context", headers=admin, json={}).status_code == 404
    listed = client.get("/v1/applications", headers=viewer).json()["applications"]
    assert listed == [{"id": app_id, "name": "Core Banking", "organization": "Acme Bank",
                       "department": "Retail", "owner": None, "sources": 1}]
    rows = client.get(f"/v1/inventory?application={app_id}", headers=viewer).json()["systems"]
    assert [r["name"] for r in rows] == ["share"] and rows[0]["residency"] == "India"
    for bad in ("application=nope", "hosting=moon"):
        assert client.get(f"/v1/inventory?{bad}", headers=viewer).status_code == 422
    csv = client.get("/v1/inventory/export?format=csv", headers=viewer).text
    header = next(line for line in csv.splitlines() if not line.startswith("#"))
    assert "application,organization,department,hosting,residency" in header
    assert "Core Banking,Acme Bank,Retail,On-premises,India" in csv
    assert client.delete(f"/v1/applications/{app_id}", headers=viewer).status_code == 403
    assert client.delete(f"/v1/applications/{app_id}", headers=admin).status_code == 204
    assert api.app.state.store.source_contexts()["share"]["application_id"] is None
