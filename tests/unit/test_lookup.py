"""Data-subject lookup (gap T18; gap E2): a value is matched by its normalized
fingerprint under the active and retired keys. Invented values only."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from test_store import asset, start
from test_worker import make_scan

import pii_app.api.routes as api
from pii_app.audit.keys import KeyRing
from pii_app.pipeline import Pipeline
from pii_app.schema import Anchor, StoredFinding
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.retention import delete_scan_files
from pii_app.store.storage import EncryptedStorage
from pii_app.worker import ScanWorker

KEY = "k" * 40
AUTH = {"X-API-Key": KEY}
AADHAAR = "2345 6789 0124"


@pytest.fixture
def client(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    ring = tmp_path / "keyring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k0": "cd" * 32, "k1": "ab" * 32}}))
    keys_file = tmp_path / "api-keys.json"
    keys_file.write_text(json.dumps({hashlib.sha256(KEY.encode()).hexdigest(): "asha"}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_STORE_URL": url,
                        "PII_HMAC_KEYRING": str(ring), "PII_API_KEYS_FILE": str(keys_file)}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PII_DATA_DIR", raising=False)
    with TestClient(api.app) as test_client:
        yield test_client


def seed(value, entity="IN_AADHAAR", locator="hr/staff.csv", source="share", kind="fs",
         retired_key=None, normalization_version=None):
    """Store one finding of `value`, fingerprinted by the API's own key ring. With
    retired_key, as it was stored before that key was retired."""
    store = api.app.state.store
    fingerprint = api.app.state.keyring.fingerprint(entity, value)
    if retired_key:
        fingerprint = fingerprint.model_copy(update={
            "key_id": retired_key, "digest": fingerprint.retired[retired_key], "retired": {}})
    if normalization_version:  # as stored before the rules last changed
        fingerprint = fingerprint.model_copy(update={"normalization_version": normalization_version})
    _, lease = start(store, store.ensure_source(source, kind))
    item = StoredFinding(
        segment_id="s1", start=0, end=5, entity=entity, detector="rules", id="x",
        anchor=Anchor(path="csv/row/2"), internal_label="RESTRICTED", mappings=[],
        structural_path="csv/aadhaar", fingerprint=fingerprint)
    record = asset(locator)
    finding_id = store.record_asset(lease, record, [item])["new_finding_ids"][0]
    store.finish_run(lease, "completed", {})
    return finding_id


def find(client, value, entity="IN_AADHAAR"):
    return client.post("/v1/lookup", json={"entity": entity, "value": value}, headers=AUTH)


def test_two_spellings_of_one_identifier_find_the_same_finding(client):
    finding_id = seed(AADHAAR)
    seed("9999 8888 7776", locator="hr/other.csv", source="archive")
    spaced, unspaced = find(client, AADHAAR), find(client, AADHAAR.replace(" ", ""))
    assert spaced.status_code == 200 and spaced.json() == unspaced.json()
    assert spaced.json() == {"entity": "IN_AADHAAR", "matches": [{
        "source": "share", "locator": "hr/staff.csv", "coverage": "full",
        "structural_path": "csv/aadhaar", "finding_id": finding_id, "status": "current",
        "suppressed": False}], "awaiting_rescan": [], "uploads": [], "uploads_awaiting_rescan": []}
    assert AADHAAR not in spaced.text and AADHAAR.replace(" ", "") not in spaced.text


def test_a_finding_stored_under_a_retired_key_is_found(client):
    finding_id = seed(AADHAAR, retired_key="k0")
    [match] = find(client, AADHAAR).json()["matches"]
    assert match["finding_id"] == finding_id


def test_no_match_other_type_and_upload_findings(client):
    seed(AADHAAR)
    seed("alex@example.com", entity="EMAIL", source="upload:1", kind="upload")
    assert find(client, "1111 2222 3334").json()["matches"] == []
    assert find(client, AADHAAR, entity="PHONE").json()["matches"] == []  # same digits, other type
    # an upload source's findings never count as a scheduled source's; with no upload scan
    # file holding them, they are not an upload match either
    assert find(client, "alex@example.com", entity="EMAIL").json()["matches"] == []
    assert find(client, "alex@example.com", entity="EMAIL").json()["uploads"] == []


def test_a_suppressed_finding_says_so(client):
    finding_id = seed(AADHAAR)
    store = api.app.state.store
    store.suppress_finding(finding_id, "test record", "asha")
    [match] = find(client, AADHAAR).json()["matches"]
    assert (match["suppressed"], match["status"]) == (True, "current")
    assert "test record" not in json.dumps(match)


def test_lookup_refusals(client, monkeypatch):
    response = find(client, AADHAAR, entity="NOT_A_TYPE")
    assert (response.status_code, response.json()["detail"]) == (422, "unknown_data_type")
    assert find(client, "").status_code == 422 and find(client, "x" * 501).status_code == 422

    monkeypatch.setattr(api.app.state, "keyring", None)
    response = find(client, AADHAAR)
    assert (response.status_code, response.json()["detail"]) == (503, "hmac_key_unavailable")


def test_lookup_needs_a_named_key(client, monkeypatch):
    monkeypatch.setattr(api.app.state, "api_keys", None)  # the shared PII_API_KEY mode
    monkeypatch.setenv("PII_API_KEY", KEY)
    response = find(client, AADHAAR)
    assert (response.status_code, response.json()["detail"]) == (403, "named_actor_required")


def test_every_lookup_is_recorded_without_the_value(client):
    """TODOS.md, 2026-11-15: lookups needed a named key but left no trail."""
    seed(AADHAAR)
    find(client, AADHAAR)
    find(client, "1111 2222 3334")
    find(client, AADHAAR, entity="NOT_A_TYPE")  # refused: nothing was looked up
    listed = client.get("/v1/lookups", headers=AUTH).json()["lookups"]
    assert [(row["actor"], row["entity"], row["matches"]) for row in listed] == [
        ("asha", "IN_AADHAAR", 0), ("asha", "IN_AADHAAR", 1)]  # newest first
    assert all(row["looked_up_ms"] > 0 for row in listed)

    with api.app.state.store.engine.connect() as conn:  # nothing about the value is stored
        stored = str(conn.exec_driver_sql("SELECT * FROM lookup_events").all())
    digest = api.app.state.keyring.fingerprint("IN_AADHAAR", AADHAAR).digest
    assert AADHAAR not in stored and AADHAAR.replace(" ", "") not in stored
    assert digest not in stored

    newest = client.get("/v1/lookups?limit=1", headers=AUTH).json()["lookups"]
    assert len(newest) == 1


# Decided 2026-11-17: a normalization change is handled by rescanning (the version is in
# scan_config_hash), not by keeping old rules. Until a source's next run, its findings
# under the old version cannot match, and the answer names that source.
def test_findings_under_older_normalization_rules_are_named_until_rescanned(client):
    seed(AADHAAR, source="old-share", normalization_version="0")
    seed(AADHAAR, source="new-share")
    body = find(client, AADHAAR).json()
    assert [m["source"] for m in body["matches"]] == ["new-share"]
    assert body["awaiting_rescan"] == ["old-share"]
    assert find(client, AADHAAR, entity="EMAIL").json()["awaiting_rescan"] == []

    seed(AADHAAR, source="old-share")  # its next run rescans the asset under the current rules
    body = find(client, AADHAAR).json()
    assert sorted(m["source"] for m in body["matches"]) == ["new-share", "old-share"]
    assert body["awaiting_rescan"] == []


def test_a_normalization_change_makes_the_next_run_rescan():
    from pii_app.jobs import jobs
    from pii_app.pipeline import Pipeline
    from pii_app.settings import Settings

    settings = Settings(provider="none", ocr=False)
    before = jobs.scan_config_hash(Pipeline(), settings)
    original = jobs.NORMALIZATION_VERSION
    try:
        jobs.NORMALIZATION_VERSION = original + "-next"
        assert jobs.scan_config_hash(Pipeline(), settings) != before
    finally:
        jobs.NORMALIZATION_VERSION = original


# web W31 (review of PR #9): what extraction reads is part of the scan configuration, so a
# scheduled source rescans unchanged files when it changes (PDF form values were skipped)
def test_the_extraction_version_is_part_of_the_scan_configuration(monkeypatch):
    from pii_app.jobs import jobs as jobs_mod
    from pii_app.pipeline import Pipeline
    from pii_app.settings import Settings

    settings = Settings(provider="none")
    before = jobs_mod.scan_config_hash(Pipeline(), settings)
    monkeypatch.setattr(jobs_mod, "EXTRACTION_VERSION", jobs_mod.EXTRACTION_VERSION + 1)
    assert jobs_mod.scan_config_hash(Pipeline(), settings) != before


# --- upload scans still holding their files (TODOS.md, redesign R6; web W56) ----------------

EMAIL = "alex.morgan@example.com"


def uploaded(tmp_path, contents, keyring=None):
    """An upload scan of `contents`, scanned by the worker with the API's key ring (or
    `keyring`), as the upload product does."""
    store = api.app.state.store
    storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
    scan_id = make_scan(store, storage, contents)
    ScanWorker(store, storage, Pipeline(), keyring or api.app.state.keyring,
               Settings(provider="none", ocr=False), poll_seconds=0.1).run_once()
    return scan_id, storage


def test_an_upload_still_holding_its_files_is_found_apart_from_sources(client, tmp_path):
    seed(EMAIL, entity="EMAIL", source="crm")
    scan_id, _ = uploaded(tmp_path, [f"Mail {EMAIL} or {EMAIL.upper()}.\n".encode(),
                                     b"nothing here\n", f"cc {EMAIL}\n".encode()])
    files = api.app.state.store.list_scan_files(scan_id)
    response = find(client, EMAIL, entity="EMAIL")
    body = response.json()
    # the trail counts source findings plus upload files
    assert client.get("/v1/lookups?limit=1", headers=AUTH).json()["lookups"][0]["matches"] == 3
    assert [m["source"] for m in body["matches"]] == ["crm"]  # web K15: never added together
    assert body["uploads"] == [
        {"scan_id": scan_id, "scan": "Q3 records", "file_id": files[0]["id"], "file": "file-0.txt",
         "places": 2},
        {"scan_id": scan_id, "scan": "Q3 records", "file_id": files[2]["id"], "file": "file-2.txt",
         "places": 1}]
    assert body["uploads_awaiting_rescan"] == []
    assert EMAIL not in response.text and EMAIL.upper() not in response.text
    assert find(client, "someone.else@example.com", entity="EMAIL").json()["uploads"] == []


def test_a_deleted_upload_is_not_found(client, tmp_path):
    scan_id, storage = uploaded(tmp_path, [f"Mail {EMAIL}\n".encode()])
    assert len(find(client, EMAIL, entity="EMAIL").json()["uploads"]) == 1
    delete_scan_files(api.app.state.store, storage, scan_id, "user")
    body = find(client, EMAIL, entity="EMAIL").json()
    assert body["uploads"] == [] and body["uploads_awaiting_rescan"] == []


def test_a_rescanned_upload_counts_its_current_results_once(client, tmp_path):
    scan_id, storage = uploaded(tmp_path, [f"Mail {EMAIL}\n".encode()])
    store = api.app.state.store
    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    ScanWorker(store, storage, Pipeline(), api.app.state.keyring,
               Settings(provider="none", ocr=False), poll_seconds=0.1).run_once()
    [match] = find(client, EMAIL, entity="EMAIL").json()["uploads"]
    assert match["places"] == 1  # the earlier run's occurrence is not counted again


def test_an_upload_fingerprinted_under_a_retired_key_is_found(client, tmp_path):
    uploaded(tmp_path, [f"Mail {EMAIL}\n".encode()], keyring=KeyRing("k0", {"k0": bytes.fromhex("cd" * 32)}))
    assert len(find(client, EMAIL, entity="EMAIL").json()["uploads"]) == 1


def test_an_upload_under_older_normalization_rules_is_named_not_matched(client, tmp_path):
    scan_id, _ = uploaded(tmp_path, [f"Mail {EMAIL}\n".encode()])
    with api.app.state.store.engine.begin() as conn:  # as stored before the rules last changed
        conn.execute(store_mod.findings.update().values(normalization_version="0"))
    body = find(client, EMAIL, entity="EMAIL").json()
    assert body["uploads"] == []
    assert body["uploads_awaiting_rescan"] == [{"scan_id": scan_id, "scan": "Q3 records"}]
