"""Saved policies (PRD C1, C8): a named selection of data types and settings.
No personal data is involved."""

import pytest
from test_session import CSRF, KEY, make_client

AUTH = {**CSRF, "X-API-Key": KEY}
POLICY = {"name": "HR records", "pack": "GDPR", "data_types": ["EMAIL", "PHONE"],
          "mode": "strict", "style": "partial", "overrides": {"EMAIL": "label"},
          "style_options": {"partial_keep": 2, "partial_side": "start"}}


@pytest.fixture
def client(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as test_client:
        yield test_client


def test_save_list_and_delete_a_policy(client):
    saved = client.post("/v1/policies", json=POLICY, headers=AUTH)
    assert saved.status_code == 201
    body = saved.json()
    assert (body["name"], body["created_by"], body["data_types"], body["mode"], body["style"]) == (
        "HR records", "asha", ["EMAIL", "PHONE"], "strict", "partial")
    assert body["overrides"] == {"EMAIL": "label"}
    assert body["style_options"]["partial_keep"] == 2  # with the other options at their defaults
    assert body["style_options"]["asterisk_char"] == "*"

    client.post("/v1/policies", json={**POLICY, "name": "Customer support"}, headers=AUTH)
    listed = client.get("/v1/policies", headers=AUTH).json()["policies"]
    assert [p["name"] for p in listed] == ["Customer support", "HR records"]  # by name
    assert listed[1] == body

    assert client.delete(f"/v1/policies/{body['id']}", headers=AUTH).status_code == 204
    assert [p["name"] for p in client.get("/v1/policies", headers=AUTH).json()["policies"]] == [
        "Customer support"]
    gone = client.delete(f"/v1/policies/{body['id']}", headers=AUTH)
    assert (gone.status_code, gone.json()["detail"]) == (404, "policy_not_found")


def test_a_policy_name_is_used_once(client):
    assert client.post("/v1/policies", json=POLICY, headers=AUTH).status_code == 201
    again = client.post("/v1/policies", json={**POLICY, "name": "  HR records "}, headers=AUTH)
    assert (again.status_code, again.json()["detail"]) == (409, "policy_name_taken")


@pytest.mark.parametrize("change, code", [
    ({"pack": "NOT_A_PACK"}, "unknown_pack"),
    ({"data_types": ["EMAIL", "NOT_A_TYPE"]}, "unknown_data_type"),
    ({"style": "rot13"}, "unknown_style"),
    ({"overrides": {"EMAIL": "rot13"}}, "unknown_style"),
    ({"overrides": {"NOT_A_TYPE": "label"}}, "unknown_style"),
    ({"name": "   "}, "policy_name_required"),
])
def test_a_policy_is_checked_like_a_scan_configuration(client, change, code):
    response = client.post("/v1/policies", json={**POLICY, **change}, headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (422, code)


@pytest.mark.parametrize("change", [
    {"data_types": []}, {"name": ""}, {"name": "x" * 101}, {"mode": "broad"},
    {"style_options": {"asterisk_char": "?"}},
])
def test_malformed_policies_are_refused(client, change):
    assert client.post("/v1/policies", json={**POLICY, **change}, headers=AUTH).status_code == 422
    assert client.get("/v1/policies", headers=AUTH).json()["policies"] == []


def test_saving_from_a_browser_needs_the_csrf_header(client):
    response = client.post("/v1/policies", json=POLICY, headers={"X-API-Key": KEY})
    assert (response.status_code, response.json()["detail"]) == (403, "csrf_header_required")


# web W50: a policy is edited in place
def test_a_policy_is_updated_in_place(client):
    saved = client.post("/v1/policies", json=POLICY, headers=AUTH).json()
    assert (saved["updated_by"], saved["updated_ms"]) == (None, None)
    changed = {**POLICY, "name": "HR and payroll", "data_types": ["EMAIL"], "mode": "balanced",
               "overrides": {}}
    response = client.put(f"/v1/policies/{saved['id']}", json=changed, headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["name"], body["data_types"], body["mode"], body["overrides"]) == (
        saved["id"], "HR and payroll", ["EMAIL"], "balanced", {})
    assert (body["created_by"], body["created_ms"]) == (saved["created_by"], saved["created_ms"])
    assert body["updated_by"] == "asha" and body["updated_ms"] is not None
    assert client.get("/v1/policies", headers=AUTH).json()["policies"] == [body]  # not a copy


def test_an_update_is_checked_like_a_new_policy(client):
    first = client.post("/v1/policies", json=POLICY, headers=AUTH).json()
    client.post("/v1/policies", json={**POLICY, "name": "Support"}, headers=AUTH)
    path = f"/v1/policies/{first['id']}"
    for change, status, code in [({"name": "Support"}, 409, "policy_name_taken"),
                                 ({"data_types": ["NOT_A_TYPE"]}, 422, "unknown_data_type"),
                                 ({"name": "  "}, 422, "policy_name_required")]:
        response = client.put(path, json={**POLICY, **change}, headers=AUTH)
        assert (response.status_code, response.json()["detail"]) == (status, code)
    assert client.get("/v1/policies", headers=AUTH).json()["policies"][0] == first  # unchanged
    gone = client.put("/v1/policies/no-such-id", json=POLICY, headers=AUTH)
    assert (gone.status_code, gone.json()["detail"]) == (404, "policy_not_found")


def test_keeping_its_own_name_is_not_a_clash(client):
    saved = client.post("/v1/policies", json=POLICY, headers=AUTH).json()
    response = client.put(f"/v1/policies/{saved['id']}", json={**POLICY, "mode": "balanced"},
                          headers=AUTH)
    assert (response.status_code, response.json()["name"]) == (200, "HR records")
