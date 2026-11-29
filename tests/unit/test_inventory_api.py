"""Data Inventory routes (web W61, W62). The owner of a scheduled source: admin only, the UI's
CSRF header for a browser session, a named key (the shared key is refused), 422 for blank or too
long text, 404 for an unknown or upload source. Invented values only."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

import pii_app.api.routes as api
from pii_app.store import store as store_mod

KEYS = {"viewer": "v" * 40, "reviewer": "r" * 40, "admin": "a" * 40}
SHARED = "s" * 40


def _client(monkeypatch, tmp_path, *, shared: bool = False) -> TestClient:
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_STORE_URL", url)
    for name in ("PII_DATA_DIR", "PII_HMAC_KEYRING", "PII_API_KEY", "PII_API_KEYS_FILE"):
        monkeypatch.delenv(name, raising=False)
    if shared:
        monkeypatch.setenv("PII_API_KEY", SHARED)
    else:
        keys = tmp_path / "api-keys.json"
        keys.write_text(json.dumps({hashlib.sha256(key.encode()).hexdigest():
                                    {"actor": f"{role}-person", "role": role}
                                    for role, key in KEYS.items()}))
        monkeypatch.setenv("PII_API_KEYS_FILE", str(keys))
    return TestClient(api.app)


@pytest.fixture
def client(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as test_client:
        api.app.state.store.ensure_source("share", "fs")
        yield test_client


def put_owner(client, name, owner, role="admin", key=None):
    return client.put(f"/v1/sources/{name}/owner", json={"owner": owner},
                      headers={"X-API-Key": key or KEYS[role]})


def test_an_admin_sets_the_owner_with_who_and_when(client):
    response = put_owner(client, "share", "HR Ops team")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "share" and body["owner"] == "HR Ops team"
    assert body["set_by"] == "admin-person" and body["set_ms"] > 0
    assert api.app.state.store.source_owners()["share"]["owner"] == "HR Ops team"


@pytest.mark.parametrize("role", ["viewer", "reviewer"])
def test_viewers_and_reviewers_cannot_set_it(client, role):
    response = put_owner(client, "share", "HR Ops team", role=role)
    assert response.status_code == 403 and response.json()["detail"] == "role_required"
    assert api.app.state.store.source_owners() == {}


@pytest.mark.parametrize("owner, status", [("", 422), ("   ", 422), ("x" * 201, 422)])
def test_blank_or_too_long_is_refused(client, owner, status):
    assert put_owner(client, "share", owner).status_code == status


def test_unknown_and_upload_sources_are_not_found(client):
    store = api.app.state.store
    scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
    for name in ("nobody", f"upload:{scan_id}"):
        response = put_owner(client, name, "Team")
        assert response.status_code == 404 and response.json()["detail"] == "source_not_found"


def test_the_shared_key_is_refused(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, shared=True) as client:
        api.app.state.store.ensure_source("share", "fs")
        response = put_owner(client, "share", "HR Ops team", key=SHARED)
        assert response.status_code == 403 and response.json()["detail"] == "named_actor_required"


# web W62: the inventory reads, open to every signed-in role; unknown filter values are 422
def test_any_role_reads_the_inventory_and_a_system(client):
    for role in KEYS:
        body = client.get("/v1/inventory", headers={"X-API-Key": KEYS[role]}).json()
        assert [s["name"] for s in body["systems"]] == ["share"], role
        system = client.get("/v1/inventory/sources/share", headers={"X-API-Key": KEYS[role]})
        assert system.status_code == 200 and system.json()["system"]["name"] == "share"


@pytest.mark.parametrize("query, code", [
    ("type=NOT_A_TYPE", "inventory_unknown_type"), ("kind=ftp", "inventory_unknown_kind"),
    ("shape=round", "inventory_unknown_shape"), ("object_type=blob", "inventory_unknown_object_type"),
    ("regulation=Made%20Up", "inventory_unknown_regulation"), ("group=colour", "inventory_unknown_group"),
])
def test_unknown_filter_values_are_refused(client, query, code):
    response = client.get(f"/v1/inventory?{query}", headers={"X-API-Key": KEYS["viewer"]})
    assert response.status_code == 422 and response.json()["detail"] == code


def test_a_system_cannot_group_by_kind_and_unknown_names_are_not_found(client):
    headers = {"X-API-Key": KEYS["viewer"]}
    response = client.get("/v1/inventory/sources/share?group=kind", headers=headers)
    assert response.status_code == 422 and response.json()["detail"] == "inventory_unknown_group"
    missing = client.get("/v1/inventory/sources/nobody", headers=headers)
    assert missing.status_code == 404 and missing.json()["detail"] == "source_not_found"


def test_the_inventory_needs_a_key(client):
    assert client.get("/v1/inventory").status_code == 401


# --- the export (web W62) ----------------------------------------------------------------

import csv  # noqa: E402
import io  # noqa: E402

from openpyxl import load_workbook  # noqa: E402
from test_store import finding  # noqa: E402

from pii_app.store.store import AssetRecord  # noqa: E402

VIEWER = {"X-API-Key": KEYS["viewer"]}


def seed_estate():
    """hr (a RESTRICTED table) and share (two files, one with a formula-like name), both with
    an owner whose text starts like a formula."""
    store = api.app.state.store
    for name, kind, assets in (
        ("hr", "sql", [("people", {"kind": "table"}, "RESTRICTED", "US_SSN")]),
        ("share", "fs", [("=cmd.csv", {}, "CONFIDENTIAL", "EMAIL"), ("notes.txt", {}, None, None)]),
    ):
        source = store.ensure_source(name, kind)
        _, lease = store.start_run(source, {"job": "t"}, {"policy": "p"}, 60_000)
        for i, (locator, metadata, label, entity) in enumerate(assets):
            found = [] if label is None else [finding(f"{name}{i}").model_copy(
                update={"internal_label": label, "entity": entity})]
            store.record_asset(lease, AssetRecord(locator=locator, asset_digest="sz:1",
                                                  scan_config_hash="c", coverage="full",
                                                  tier="CONFIDENTIAL", metadata=metadata), found)
        store.finish_run(lease, "completed", {})
        store.set_source_owner(name, "=HYPERLINK(1)", "admin-person")


def test_csv_carries_its_caveats_and_the_guard(client):
    seed_estate()
    response = client.get("/v1/inventory/export?format=csv&level=systems", headers=VIEWER)
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    notes = [line for line in response.text.splitlines() if line.startswith("#")]
    assert any("not legal advice" in n for n in notes) and any("None found" in n for n in notes)
    rows = list(csv.reader(line for line in response.text.splitlines() if not line.startswith("#")))
    assert rows[0][:3] == ["system", "kind", "state"]
    by_name = {r[0]: r for r in rows[1:]}
    assert by_name["hr"][5] == "High" and by_name["share"][10] == "'=HYPERLINK(1)"
    objects = client.get("/v1/inventory/export?format=csv&level=objects", headers=VIEWER).text
    assert "'=cmd.csv" in objects and ",=cmd.csv" not in objects


def test_xlsx_has_three_sheets_and_no_formula(client):
    seed_estate()
    response = client.get("/v1/inventory/export?format=xlsx&type=EMAIL&type=US_SSN", headers=VIEWER)
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == ["Systems", "Objects", "About"]
    cells = [c for ws in book for row in ws.iter_rows() for c in row]
    assert not any(c.data_type == "f" for c in cells)
    assert "=HYPERLINK(1)" in {c.value for c in cells}  # plain text, no apostrophe
    about = {r[0].value: r[1].value for r in book["About"].iter_rows() if r[0].value != "Note"}
    assert " or " in about["Filters"]
    filtered = [[c.value for c in r] for r in book["Objects"].iter_rows(min_row=2)]
    assert [o[1] for o in filtered] == ["people", "=cmd.csv"]  # the filter narrows objects too
    whole = load_workbook(io.BytesIO(client.get("/v1/inventory/export?format=xlsx",
                                                headers=VIEWER).content))
    objects = [[c.value for c in r] for r in whole["Objects"].iter_rows(min_row=2)]
    assert [o[0] for o in objects] == ["hr", "share", "share"]  # by system, systems list's order
    assert [o[1] for o in objects[1:]] == ["=cmd.csv", "notes.txt"]  # worst first within it


def test_one_systems_export_and_unknown_systems(client):
    seed_estate()
    text = client.get("/v1/inventory/export?system=share", headers=VIEWER).text
    rows = [r for r in csv.reader(line for line in text.splitlines() if not line.startswith("#"))]
    assert rows[0][0] == "system" and {r[0] for r in rows[1:]} == {"share"}
    missing = client.get("/v1/inventory/export?system=nobody", headers=VIEWER)
    assert missing.status_code == 404
