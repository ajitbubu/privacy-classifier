"""HMAC key ring, finding identity and named API keys (Wave 0, gap T4).

Keys here are random test keys generated per test, never real secrets.
"""

import hashlib
import json
import logging
import secrets

import pytest

from pii_app.audit.keys import (
    IDENTITY_COLUMNS,
    KeyConfigError,
    api_key_actor,
    finding_identity,
    load_api_keys,
    load_keyring,
)


def write_ring(tmp_path, active="k2", ids=("k1", "k2"), size=32):
    keys = {key_id: secrets.token_hex(size) for key_id in ids}
    path = tmp_path / "keyring.json"
    path.write_text(json.dumps({"active": active, "keys": keys}))
    return str(path), keys


# --- key ring loading ----------------------------------------------------------


@pytest.mark.parametrize(
    "content,code",
    [
        ("not json", "key_file_unreadable"),
        (json.dumps([]), "hmac_keyring_invalid"),
        (json.dumps({"active": "k1", "keys": {"k1": "zz"}}), "hmac_key_invalid"),
        (json.dumps({"active": "k1", "keys": {"k1": "ab" * 16}}), "hmac_key_too_short"),
        (json.dumps({"active": "k9", "keys": {"k1": "ab" * 32}}), "hmac_active_key_missing"),
        (json.dumps({"active": "bad id", "keys": {"bad id": "ab" * 32}}), "hmac_key_id_invalid"),
    ],
)
def test_invalid_keyring_fails_explicitly(tmp_path, content, code):
    path = tmp_path / "keyring.json"
    path.write_text(content)
    with pytest.raises(KeyConfigError) as error:
        load_keyring(str(path))
    assert error.value.code == code


@pytest.mark.parametrize("path", [None, "", "/nonexistent/keyring.json"])
def test_missing_keyring_fails_explicitly(path):
    with pytest.raises(KeyConfigError) as error:
        load_keyring(path)
    assert error.value.code == "hmac_key_unavailable"


def test_key_material_never_appears_in_repr_errors_or_logs(tmp_path, caplog):
    path, keys = write_ring(tmp_path)
    caplog.set_level(logging.DEBUG)
    ring = load_keyring(path)
    rendered = repr(ring) + caplog.text
    for secret_hex in keys.values():
        assert secret_hex not in rendered

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"active": "k1", "keys": {"k1": keys["k1"][:30]}}))
    with pytest.raises(KeyConfigError) as error:
        load_keyring(str(bad))
    assert keys["k1"][:30] not in str(error.value)


# --- fingerprints ----------------------------------------------------------------


def test_fingerprint_is_stable_and_normalized(tmp_path):
    ring = load_keyring(write_ring(tmp_path)[0])
    spaced = ring.fingerprint("IN_AADHAAR", "1234 5678 9012")
    compact = ring.fingerprint("IN_AADHAAR", "123456789012")
    assert spaced.digest == compact.digest
    assert spaced.key_id == "k2"
    assert "123456789012" not in spaced.model_dump_json()


def test_fingerprint_differs_by_entity_and_value(tmp_path):
    ring = load_keyring(write_ring(tmp_path)[0])
    a = ring.fingerprint("IN_AADHAAR", "123456789012").digest
    assert a != ring.fingerprint("IN_AADHAAR", "123456789013").digest
    assert a != ring.fingerprint("PHONE", "123456789012").digest


def test_retired_keys_produce_digests_matching_their_active_era(tmp_path):
    path, keys = write_ring(tmp_path, active="k1")
    old = load_keyring(path).fingerprint("EMAIL", "alex@example.com")

    # Rotate: k2 becomes active, k1 retired.
    path_obj = tmp_path / "keyring.json"
    path_obj.write_text(json.dumps({"active": "k2", "keys": keys}))
    new = load_keyring(str(path_obj)).fingerprint("EMAIL", "alex@example.com")

    assert new.key_id == "k2"
    assert new.digest != old.digest
    assert new.retired == {"k1": old.digest}


def test_identity_excludes_key_id_and_detector(tmp_path):
    ring = load_keyring(write_ring(tmp_path)[0])
    fp = ring.fingerprint("EMAIL", "alex@example.com")
    identity = finding_identity("asset-1", "csv/email", "EMAIL", fp)
    assert len(identity) == len(IDENTITY_COLUMNS)
    assert "key_id" not in IDENTITY_COLUMNS and "detector" not in IDENTITY_COLUMNS
    assert identity == ("asset-1", "csv/email", "EMAIL", fp.normalization_version, fp.digest, "")


def test_record_identity_is_typed_stable_and_rotates_without_exposing_values(tmp_path):
    path, keys = write_ring(tmp_path, active="k1")
    old_ring = load_keyring(path)
    old = old_ring.record_identity("sap:s4:business-partner", [
        ("BusinessPartner", "00001234"), ("Client", 100)])
    assert old.digest != old_ring.record_identity("sap:s4:business-partner", [
        ("BusinessPartner", 1234), ("Client", 100)]).digest
    assert old.digest != old_ring.record_identity("sap:s4:business-partner", [
        ("BusinessPartner", "00001234"), ("Client", 101)]).digest
    assert "00001234" not in old.model_dump_json()

    path_obj = tmp_path / "keyring.json"
    path_obj.write_text(json.dumps({"active": "k2", "keys": keys}))
    new = load_keyring(str(path_obj)).record_identity("sap:s4:business-partner", [
        ("BusinessPartner", "00001234"), ("Client", 100)])
    assert new.key_id == "k2" and new.digest != old.digest
    assert new.retired == {"k1": old.digest}


# --- named API keys ------------------------------------------------------------


def write_api_keys(tmp_path, mapping):
    path = tmp_path / "api_keys.json"
    path.write_text(json.dumps(
        {hashlib.sha256(key.encode()).hexdigest(): actor for key, actor in mapping.items()}
    ))
    return str(path)


def test_api_key_maps_to_its_actor(tmp_path):
    keys = load_api_keys(write_api_keys(tmp_path, {"a" * 40: "alex", "b" * 40: "sam"}))
    assert api_key_actor(keys, "a" * 40) == "alex"
    assert api_key_actor(keys, "b" * 40) == "sam"
    assert api_key_actor(keys, "c" * 40) is None
    assert api_key_actor(keys, None) is None


@pytest.mark.parametrize(
    "content",
    [json.dumps({}), json.dumps({"not-a-hash": "alex"}), json.dumps({"a" * 64: " "}), "nope"],
)
def test_invalid_api_keys_file_fails_explicitly(tmp_path, content):
    path = tmp_path / "api_keys.json"
    path.write_text(content)
    with pytest.raises(KeyConfigError):
        load_api_keys(str(path))


def _client(monkeypatch, tmp_path, keys_file):
    from fastapi.testclient import TestClient

    import pii_app.api.routes as api

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_API_KEY", "s" * 32)
    if keys_file:
        monkeypatch.setenv("PII_API_KEYS_FILE", keys_file)
    else:
        monkeypatch.delenv("PII_API_KEYS_FILE", raising=False)
    return TestClient(api.app)


def _scan(client, key):
    return client.post(
        "/v1/scans",
        headers={"X-API-Key": key},
        files={"file": ("example.txt", b"Email alex@example.com.", "text/plain")},
    )


def test_api_accepts_named_key_and_rejects_unknown(monkeypatch, tmp_path):
    keys_file = write_api_keys(tmp_path, {"a" * 40: "alex"})
    with _client(monkeypatch, tmp_path, keys_file) as client:
        assert _scan(client, "a" * 40).status_code == 200
        assert _scan(client, "z" * 40).status_code == 401
        # With named keys configured, the shared key no longer authenticates.
        assert _scan(client, "s" * 32).status_code == 401


def test_api_shared_key_still_works_without_named_keys(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, None) as client:
        assert _scan(client, "s" * 32).status_code == 200


def test_api_refuses_to_start_with_invalid_keys_file(monkeypatch, tmp_path):
    bad = tmp_path / "api_keys.json"
    bad.write_text("{}")
    with pytest.raises(KeyConfigError):
        with _client(monkeypatch, tmp_path, str(bad)):
            pass
