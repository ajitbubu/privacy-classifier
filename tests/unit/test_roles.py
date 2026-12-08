"""Roles on named API keys (viewer < reviewer < admin). A keys file without any
roles, and the shared key, keep what they could do before roles existed; a file
that uses roles gives one to every key. Invented values only."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from test_policies import POLICY
from test_store import asset, finding, start

import pii_app.api.routes as api
from pii_app.audit.keys import KeyConfigError, load_api_keys, load_api_roles
from pii_app.store import store as store_mod

KEYS = {"viewer": "v" * 40, "reviewer": "r" * 40, "admin": "a" * 40, None: "n" * 40}
CSRF = {"X-PII-CSRF": "1"}


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def write(tmp_path, content) -> str:
    path = tmp_path / "api-keys.json"
    path.write_text(json.dumps(content))
    return str(path)


def as_(role) -> dict:
    return {**CSRF, "X-API-Key": KEYS[role]}


def _client(monkeypatch, tmp_path, content):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    keys_file = write(tmp_path, content)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setenv("PII_API_KEYS_FILE", keys_file)
    for name in ("PII_DATA_DIR", "PII_HMAC_KEYRING", "PII_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return TestClient(api.app)


@pytest.fixture
def client(monkeypatch, tmp_path):
    """Every key has a role (a file that uses roles must give one to each)."""
    content = {digest(key): {"actor": f"{role}-person", "role": role}
               for role, key in KEYS.items() if role}
    with _client(monkeypatch, tmp_path, content) as test_client:
        yield test_client


@pytest.fixture
def unassigned(monkeypatch, tmp_path):
    """A keys file from before roles: plain names, no role anywhere."""
    with _client(monkeypatch, tmp_path, {digest(KEYS[None]): "unassigned-person"}) as test_client:
        yield test_client


def seed() -> str:
    store = api.app.state.store
    _, lease = start(store, store.ensure_source("share", "fs"))
    return store.record_asset(lease, asset(), [finding()])["new_finding_ids"][0]


# --- the keys file ------------------------------------------------------------------

def test_a_key_entry_is_a_name_or_a_name_with_a_role(tmp_path):
    path = write(tmp_path, {"b" * 64: {"actor": "ravi", "role": "viewer"},
                            "c" * 64: {"actor": "ravi", "role": "viewer"}})
    assert load_api_keys(path) == {"b" * 64: "ravi", "c" * 64: "ravi"}
    assert load_api_roles(path) == {"ravi": "viewer"}
    plain = write(tmp_path, {"a" * 64: "asha"})  # no roles at all: unrestricted, as before
    assert (load_api_keys(plain), load_api_roles(plain)) == ({"a" * 64: "asha"}, {})


# Regression (2026-11-16 /review of PR #2): one entry without a role, in a file that
# used roles, got admin rights (lookup, custom patterns) without anyone deciding so.
def test_a_file_that_uses_roles_gives_one_to_every_key(tmp_path):
    path = write(tmp_path, {"a" * 64: "asha", "b" * 64: {"actor": "ravi", "role": "viewer"}})
    with pytest.raises(KeyConfigError) as error:
        load_api_keys(path)
    assert error.value.code == "api_keys_role_missing"


@pytest.mark.parametrize("content", [
    {"a" * 64: {"actor": "asha", "role": "owner"}},            # not a role
    {"a" * 64: {"actor": "asha"}},                             # role missing
    {"a" * 64: {"actor": " ", "role": "viewer"}},
    {"a" * 64: {"actor": "asha", "role": "viewer", "x": 1}},   # nothing else is accepted
    {"a" * 64: ["asha", "viewer"]},
])
def test_an_invalid_role_entry_fails_startup_explicitly(tmp_path, content):
    path = write(tmp_path, content)
    with pytest.raises(KeyConfigError):
        load_api_keys(path)


@pytest.mark.parametrize("other", ["asha", {"actor": "asha", "role": "admin"}])
def test_one_person_cannot_have_two_roles(tmp_path, other):
    path = write(tmp_path, {"a" * 64: {"actor": "asha", "role": "viewer"}, "b" * 64: other})
    with pytest.raises(KeyConfigError):
        load_api_roles(path)


# --- the role table -----------------------------------------------------------------

def routes() -> set[tuple[str, str]]:
    return {(method, route.path) for route in api.app.routes if route.path.startswith("/v1/")
            for method in route.methods - {"HEAD", "OPTIONS"}}


def test_the_role_table_names_only_routes_that_exist():
    assert api.REVIEWER_WRITES <= routes()
    assert {("GET", path) for path in api.ADMIN_READS} <= routes()


def test_every_write_a_reviewer_cannot_make_is_one_of_these():
    """A new write route lands here (admin only) until someone lists it."""
    admin_only = {(m, p) for m, p in routes() if api.required_role(m, p) == "admin"}
    assert admin_only == {
        ("GET", "/v1/lookups"), ("POST", "/v1/lookup"), ("POST", "/v1/lookup/person"),
        ("POST", "/v1/policies"), ("DELETE", "/v1/policies/{policy_id}"),
        ("POST", "/v1/custom-types"), ("DELETE", "/v1/custom-types/{custom_type_id}"),
        # web W50, W51: editing both in place, and trying a pattern before saving it
        ("PUT", "/v1/policies/{policy_id}"), ("PUT", "/v1/custom-types/{custom_type_id}"),
        ("POST", "/v1/custom-types/try"),
        ("POST", "/v1/vault/erase"),  # gap T26c
        # gap T59: the scanning machine's folders, and folder sources read in place
        ("GET", "/v1/folders"), ("GET", "/v1/folder-sources"), ("POST", "/v1/folder-sources"),
        ("POST", "/v1/folder-sources/{name}/scan"), ("DELETE", "/v1/folder-sources/{name}"),
        # web W24: sources saved with credentials, their forms, tests and events
        ("GET", "/v1/source-forms"), ("POST", "/v1/source-tests"),
        ("GET", "/v1/saved-sources"), ("POST", "/v1/saved-sources"),
        ("PUT", "/v1/saved-sources/{name}"), ("POST", "/v1/saved-sources/{name}/test"),
        ("POST", "/v1/saved-sources/{name}/scan"), ("DELETE", "/v1/saved-sources/{name}"),
        ("PUT", "/v1/saved-sources/{name}/schedule"), ("POST", "/v1/sources/{name}/scan"),  # web W23
        ("PUT", "/v1/saved-sources/{name}/scan-schedule"),  # web W93
        ("PUT", "/v1/saved-sources/{name}/data-class"),  # gap T112
        ("GET", "/v1/saved-sources/{name}/events"),
        ("POST", "/v1/sources/{name}/revoke"),  # sap R18: revoking a source, an admin's
        # web W43c: signing in to a source in the browser
        ("POST", "/v1/oauth/sign-ins"), ("POST", "/v1/oauth/sign-ins/{state}/finish"),
        ("GET", "/v1/oauth/sign-ins/{state}"),
        ("PUT", "/v1/sources/{name}/owner"),  # web W61: a source's owner, an admin's
        # web W119: applications and a source's business context, an admin's
        ("POST", "/v1/applications"), ("PUT", "/v1/applications/{application_id}"),
        ("DELETE", "/v1/applications/{application_id}"), ("PUT", "/v1/sources/{name}/context"),
    }


def test_every_read_but_lookup_history_is_open_to_a_viewer():
    reads = {p for m, p in routes() if m == "GET"}
    assert {p for p in reads if api.required_role("GET", p) != "viewer"} == {
        "/v1/lookups", "/v1/folders", "/v1/folder-sources",  # gap T59: the machine's folders
        "/v1/source-forms", "/v1/saved-sources", "/v1/saved-sources/{name}/events",  # web W24
        "/v1/oauth/sign-ins/{state}"}  # web W43c


# --- what each role may do ----------------------------------------------------------

# PRD S8
def test_a_viewer_reads_but_does_not_write(client):
    path = f"/v1/findings/{seed()}/suppression"
    assert client.get("/v1/policies", headers=as_("viewer")).status_code == 200
    assert client.get("/v1/sources/share/suppressions", headers=as_("viewer")).status_code == 200
    for response in (client.put(path, json={"reason": "r"}, headers=as_("viewer")),
                     client.post("/v1/upload-scans", json={}, headers=as_("viewer")),
                     client.post("/v1/policies", json=POLICY, headers=as_("viewer")),
                     client.get("/v1/lookups", headers=as_("viewer"))):
        assert (response.status_code, response.json()["detail"]) == (403, "role_required")
    assert client.get("/v1/sources/share/suppressions", headers=as_("admin")).json()[
        "suppressions"] == []  # the refused write changed nothing


def test_a_reviewer_reviews_but_does_not_administer(client):
    path = f"/v1/findings/{seed()}/suppression"
    assert client.put(path, json={"reason": "r"}, headers=as_("reviewer")).status_code == 200
    assert client.delete(path, headers=as_("reviewer")).status_code == 204
    for response in (client.post("/v1/policies", json=POLICY, headers=as_("reviewer")),
                     client.post("/v1/lookup", json={}, headers=as_("reviewer"))):
        assert (response.status_code, response.json()["detail"]) == (403, "role_required")
    assert client.get("/v1/policies", headers=as_("admin")).json()["policies"] == []


def _may_do_everything(client, role):
    path = f"/v1/findings/{seed()}/suppression"
    assert client.put(path, json={"reason": "r"}, headers=as_(role)).status_code == 200
    created = client.post("/v1/policies", json=POLICY, headers=as_(role))
    assert created.status_code == 201, created.text
    policy_id = created.json()["id"]
    assert client.delete(f"/v1/policies/{policy_id}", headers=as_(role)).status_code == 204
    assert client.get("/v1/lookups", headers=as_(role)).status_code != 403


def test_an_admin_may_do_everything(client):
    _may_do_everything(client, "admin")


def test_a_key_in_a_file_without_roles_may_do_everything(unassigned):
    _may_do_everything(unassigned, None)


def test_the_role_is_checked_before_the_request_is_looked_at(client):
    """A refused caller learns nothing about what exists or what is valid."""
    response = client.put("/v1/findings/nope/suppression", json={}, headers=as_("viewer"))
    assert (response.status_code, response.json()["detail"]) == (403, "role_required")


def test_a_reviewer_discards_a_draft_but_only_an_admin_deletes_a_scans_files(
        client, monkeypatch, tmp_path):
    """Cancelling an upload must work for the person who made it."""
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    for name, value in {"PII_DATA_DIR": str(tmp_path / "data"), "PII_STORAGE_KEY_FILE": str(key_file),
                        "PII_HMAC_KEYRING": str(keyring), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    with TestClient(api.app) as uploads:
        def draft() -> str:
            scan_id = uploads.post("/v1/upload-scans", json={"name": "Q3"},
                                   headers=as_("reviewer")).json()["id"]
            sent = uploads.put(f"/v1/upload-scans/{scan_id}/files", content=b"Contact alex@example.com.\n",
                               headers={**as_("reviewer"), "X-File-Name": "notes.txt"})
            assert sent.status_code == 201, sent.text
            return scan_id

        refused = uploads.delete(f"/v1/upload-scans/{draft()}/files", headers=as_("viewer"))
        assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
        cancelled = uploads.delete(f"/v1/upload-scans/{draft()}/files", headers=as_("reviewer"))
        assert cancelled.status_code == 200 and cancelled.json()["files_state"] == "deleted"

        started = draft()
        assert uploads.post(f"/v1/upload-scans/{started}/start", json={"pack": "GDPR"},
                            headers=as_("reviewer")).status_code == 200
        uploads.post(f"/v1/upload-scans/{started}/control", json={"action": "stop"},
                     headers=as_("reviewer"))
        refused = uploads.delete(f"/v1/upload-scans/{started}/files", headers=as_("reviewer"))
        assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
        assert uploads.get(f"/v1/upload-scans/{started}",
                           headers=as_("viewer")).json()["files_state"] == "present"
        assert uploads.delete(f"/v1/upload-scans/{started}/files",
                              headers=as_("admin")).status_code == 200


# web W11 (PRD S8; web K18): a reviewer pauses, resumes or stops only the scans they started; an
# admin any. Nothing changes when the reviewer is refused.
def test_a_reviewer_controls_only_their_own_scans(client, monkeypatch, tmp_path):
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    for name, value in {"PII_DATA_DIR": str(tmp_path / "data"), "PII_STORAGE_KEY_FILE": str(key_file),
                        "PII_HMAC_KEYRING": str(keyring), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    with TestClient(api.app) as uploads:
        def started(by: str) -> str:
            scan_id = uploads.post("/v1/upload-scans", json={"name": "Q3"}, headers=as_(by)).json()["id"]
            uploads.put(f"/v1/upload-scans/{scan_id}/files", content=b"Contact alex@example.com.\n",
                        headers={**as_(by), "X-File-Name": "notes.txt"})
            assert uploads.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},
                                headers=as_(by)).status_code == 200
            return scan_id

        theirs = started("admin")
        refused = uploads.post(f"/v1/upload-scans/{theirs}/control", json={"action": "stop"},
                               headers=as_("reviewer"))
        assert (refused.status_code, refused.json()["detail"]) == (403, "owner_required")
        assert uploads.get(f"/v1/upload-scans/{theirs}", headers=as_("viewer")).json()["state"] == "queued"
        assert uploads.post("/v1/upload-scans/missing/control", json={"action": "stop"},
                            headers=as_("reviewer")).status_code == 404
        own = started("reviewer")
        mine = uploads.post(f"/v1/upload-scans/{own}/control", json={"action": "stop"},
                            headers=as_("reviewer"))
        assert mine.status_code == 200 and mine.json()["state"] == "stopped"
        admin = uploads.post(f"/v1/upload-scans/{theirs}/control", json={"action": "stop"},
                             headers=as_("admin"))
        assert admin.status_code == 200 and admin.json()["state"] == "stopped"


# --- sessions -----------------------------------------------------------------------

def test_a_session_carries_the_persons_role_and_every_role_can_sign_in_and_out(client):
    signed_in = client.post("/v1/session", json={"api_key": KEYS["viewer"]}, headers=CSRF)
    assert signed_in.status_code == 200
    assert signed_in.json()["role"] == "viewer"
    writes = {**CSRF, "X-PII-Session-CSRF": signed_in.json()["csrf"]}
    assert client.get("/v1/session").json()["role"] == "viewer"
    assert client.get("/v1/policies").status_code == 200
    refused = client.post("/v1/policies", json=POLICY, headers=writes)
    assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
    assert client.delete("/v1/session", headers=writes).status_code == 204


def test_a_key_with_no_role_reports_none(unassigned):
    assert unassigned.get("/v1/session", headers=as_(None)).json()["role"] is None
