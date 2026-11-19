"""Suppression HTTP API for scheduled-scan findings (gap T13; gap E5, A7, O6).
Invented values only. The store is seeded directly: no upload storage is
configured, so these routes work in a deployment that only runs jobs."""

import hashlib
import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_store import asset, finding, start

import pii_app.api.routes as api
from pii_app.store import store as store_mod

KEY = "k" * 40
AUTH = {"X-API-Key": KEY}


@contextmanager
def make_client(monkeypatch, tmp_path, named=True, store=True):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    keys_file = tmp_path / "api-keys.json"
    keys_file.write_text(json.dumps({hashlib.sha256(KEY.encode()).hexdigest(): "asha"}))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_HMAC_KEYRING", str(keyring))
    for name, value, wanted in (("PII_STORE_URL", url, store),
                                ("PII_API_KEYS_FILE", str(keys_file), named),
                                ("PII_API_KEY", KEY, not named)):
        if wanted:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("PII_DATA_DIR", raising=False)
    with TestClient(api.app) as test_client:
        yield test_client


@pytest.fixture
def client(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as test_client:
        yield test_client


def seed(key_id="k1"):
    """One finding in source "share"; returns its id."""
    store = api.app.state.store
    _, lease = start(store, store.ensure_source("share", "fs"))
    return store.record_asset(lease, asset(), [finding(key_id=key_id)])["new_finding_ids"][0]


def test_suppress_list_and_lift(client):
    finding_id = seed()
    path = f"/v1/findings/{finding_id}/suppression"
    response = client.put(path, json={"reason": "test data"}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert (body["finding_id"], body["reason"], body["suppressed_by"]) == (
        finding_id, "test data", "asha")
    assert client.put(path, json={"reason": "again"}, headers=AUTH).json() == body

    listed = client.get("/v1/sources/share/suppressions", headers=AUTH).json()
    assert listed == {"suppressions": [{
        **body, "entity": "EMAIL", "structural_path": "csv/email", "locator": "a.csv",
        "orphaned": False}]}

    assert client.delete(path, headers=AUTH).status_code == 204
    assert client.get("/v1/sources/share/suppressions", headers=AUTH).json() == {
        "suppressions": []}
    response = client.delete(path, headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (404, "suppression_not_found")


def test_suppression_with_a_lost_key_is_listed_as_orphaned(client):
    """gap O6: the key that fingerprinted the finding is gone from the ring."""
    finding_id = seed(key_id="k0")
    client.put(f"/v1/findings/{finding_id}/suppression", json={"reason": "r"}, headers=AUTH)
    [listed] = client.get("/v1/sources/share/suppressions", headers=AUTH).json()["suppressions"]
    assert listed["orphaned"] is True


def test_unknown_finding_source_and_empty_reason(client):
    response = client.put("/v1/findings/nope/suppression", json={"reason": "r"}, headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (404, "finding_not_found")
    response = client.get("/v1/sources/nope/suppressions", headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (404, "source_not_found")
    finding_id = seed()
    for body in ({"reason": ""}, {}, {"reason": "x" * 501}):
        assert client.put(f"/v1/findings/{finding_id}/suppression", json=body,
                          headers=AUTH).status_code == 422


def test_shared_key_cannot_suppress_or_lift(monkeypatch, tmp_path):
    """gap A7: an audited action needs a key that names a person."""
    with make_client(monkeypatch, tmp_path, named=False) as client:
        path = f"/v1/findings/{seed()}/suppression"
        for response in (client.put(path, json={"reason": "r"}, headers=AUTH),
                         client.delete(path, headers=AUTH)):
            assert (response.status_code, response.json()["detail"]) == (
                403, "named_actor_required")
        assert client.get("/v1/sources/share/suppressions", headers=AUTH).json() == {
            "suppressions": []}


def test_routes_refuse_without_a_store(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path, store=False) as client:
        for response in (
            client.put("/v1/findings/x/suppression", json={"reason": "r"}, headers=AUTH),
            client.delete("/v1/findings/x/suppression", headers=AUTH),
            client.get("/v1/sources/share/suppressions", headers=AUTH),
        ):
            assert (response.status_code, response.json()["detail"]) == (
                503, "store_not_configured")
