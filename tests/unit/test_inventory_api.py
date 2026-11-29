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
