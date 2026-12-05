"""The Overview's figures (web W26, PRD V4): uploads count items and scheduled sources count
values, and the two are never added together (web K15); hotspot risk follows the tier
(web K16); suppressed values and assets the latest listing dropped are left out. Only counts
and names come back, never a value. Invented values."""

import json
import secrets
import time

import pytest
from fastapi.testclient import TestClient
from test_decisions import PHONE_AND_EMAIL
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.api.overview import WEEK_MS, overview
from pii_app.audit.keys import load_keyring
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.pipeline import Pipeline
from pii_app.policy.catalog import PACK_LABELS
from pii_app.settings import Settings
from pii_app.transform.redaction_service import RedactionService

NOW = int(time.time() * 1000)
SHARE = "Mail asha.rao@example.org\nPassword: hunter2-Secret!\n"


def scanned(store, storage, contents):
    scan_id = make_scan(store, storage, contents)
    make_worker(store, storage).run_once()
    return scan_id


def redact_all(store, storage, scan_id):
    svc = RedactionService(store, storage, Pipeline())
    svc.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"), {})
    svc.run_once()


def scheduled(store, tmp_path, text=SHARE, name="share"):
    root = tmp_path / name
    root.mkdir()
    (root / "a.txt").write_text(text)
    ring = tmp_path / f"{name}-ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    job = Job.model_validate({"version": 1, "name": name, "source": {"kind": "fs", "root": str(root)}})
    run_job(job, store=store, keyring=load_keyring(str(ring)),
            settings=Settings(provider="none", ocr=False), pipeline=Pipeline(),
            config=RunnerConfig(60, 120, 300))
    return store.ensure_source(name, "fs")


def test_an_empty_store_has_no_figures_and_lists_only_built_packs(env):  # noqa: F811
    store, _ = env
    view = overview(store, NOW, 8)
    assert view["uploads"] == {"found": 0, "redacted": 0, "not_redacted": 0, "awaiting": 0, "files": 0}
    assert view["sources"] == {"connected": 0, "failing": 0, "assets_scanned": 0, "values": 0,
                               "applications": 0,  # web W129
                               "hosting": {"on_prem": 0, "cloud": 0, "this_computer": 0, "not_set": 0},
                               "new_by_week": [0] * 8}
    assert view["attention"] == [] and view["hotspots"] == []
    assert len(view["weeks"]) == 8 and all(w["found"] == w["redacted"] == 0 for w in view["weeks"])
    assert view["weeks"][0]["start_ms"] == NOW - 8 * WEEK_MS
    # web K12: only packs that exist; gap T72: PCI DSS and GLBA now among them, with their region
    assert [r["id"] for r in view["regulations"]] == [fw for fw in PACK_LABELS if fw in
                                                       {r["id"] for r in view["regulations"]}]
    assert {"PCI_DSS", "GLBA"} <= {r["id"] for r in view["regulations"]}
    # No custom data type found: no custom row.
    assert [c["id"] for c in view["categories"]] == ["pi", "phi", "pfi", "sens", "oid", "cred"]


def test_upload_items_awaiting_then_redacted(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    view = overview(store, int(time.time() * 1000), 8)
    assert view["uploads"] == {"found": 3, "redacted": 0, "not_redacted": 0, "awaiting": 3, "files": 2}
    assert view["weeks"][-1]["found"] == 3 and view["weeks"][-1]["redacted"] == 0
    assert view["attention"] == [{"kind": "awaiting_review", "tone": "warning", "count": 3,
                                  "scans": 1, "scan_id": scan_id, "scan_name": "Q3 records"}]
    [hotspot] = view["hotspots"]
    assert hotspot | {"risk": None} == {"kind": "upload", "id": scan_id, "name": "Q3 records",
                                        "source_kind": "upload", "unit": "items", "unredacted": 3,
                                        "top_category": "pi", "risk": None}
    assert hotspot["risk"] == "medium"  # web K16: e-mail and phone are CONFIDENTIAL

    redact_all(store, storage, scan_id)
    view = overview(store, int(time.time() * 1000), 8)
    assert view["uploads"]["redacted"] == 3 and view["uploads"]["awaiting"] == 0
    assert view["weeks"][-1]["redacted"] == 3
    assert view["hotspots"] == [] and view["attention"] == []
    pi = next(c for c in view["categories"] if c["id"] == "pi")
    assert pi == {"id": "pi", "found": 3, "redacted": 3, "source_values": 0}
    gdpr = next(r for r in view["regulations"] if r["id"] == "GDPR")
    assert gdpr["found"] == gdpr["redacted"] == 3 and gdpr["upload_scans"] == 1
    assert gdpr["region"] == "European Union and EEA"  # web W83: the canvas's region line


def test_source_values_are_counted_apart_from_upload_items(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [EMAIL_TEXT])
    source_id = scheduled(store, tmp_path)
    view = overview(store, int(time.time() * 1000), 8)
    # web K15: one upload item, and the source's values on their own line.
    assert view["uploads"]["found"] == 1
    assert view["sources"]["connected"] == 1 and view["sources"]["values"] >= 2
    assert view["sources"]["assets_scanned"] == 1
    source = next(h for h in view["hotspots"] if h["kind"] == "source")
    assert source["id"] == source_id and source["unit"] == "values"
    assert source["risk"] == "high"  # web K16: a secret is RESTRICTED
    assert view["hotspots"][0] == source  # high risk ranks first
    assert {"kind": "secrets", "tone": "warning", "items": 0,
            "values": 1} in view["attention"]
    cred = next(c for c in view["categories"] if c["id"] == "cred")
    assert cred["found"] == 0 and cred["source_values"] == 1


def test_suppressed_values_are_left_out(env, tmp_path):  # noqa: F811
    store, _ = env
    source_id = scheduled(store, tmp_path)
    before = overview(store, NOW, 8)["sources"]["values"]
    finding = next(f for f in store.findings_for_source(source_id) if f.entity == "SECRET")
    store.suppress_finding(finding.id, "test credential", "alex")
    view = overview(store, NOW, 8)
    assert view["sources"]["values"] == before - 1
    assert not any(a["kind"] == "secrets" for a in view["attention"])


def test_a_source_whose_latest_run_failed_needs_attention(env, tmp_path):  # noqa: F811
    store, _ = env
    source_id = scheduled(store, tmp_path)
    run_id, lease = store.start_run(source_id, {}, {}, 60_000)
    store.finish_run(lease, "failed", {"error": "source_unreachable"},
                     error_code="source_unreachable")
    view = overview(store, NOW, 8)
    assert view["sources"]["failing"] == 1
    assert {"kind": "source_failed", "tone": "destructive", "source_id": source_id,
            "source_name": "share", "error_code": "source_unreachable"} in view["attention"]


# web W117 (08a): a source nobody answers for needs attention, as the Data Ecosystem counts it
def test_sources_without_an_owner_need_attention_until_one_is_set(env, tmp_path):  # noqa: F811
    store, _ = env
    scheduled(store, tmp_path, name="share")
    scheduled(store, tmp_path, name="archive")
    view = overview(store, NOW, 8)
    assert {"kind": "no_owner", "tone": "warning", "count": 2, "source_name": "archive"} in view["attention"]
    store.set_source_owner("archive", "Records team", "alex")
    store.set_source_owner("share", "People team", "alex")
    assert not any(a["kind"] == "no_owner" for a in overview(store, NOW, 8)["attention"])


def test_the_last_scan_is_the_newest_finished_scan_or_source_read(env, tmp_path):  # noqa: F811
    store, storage = env
    assert overview(store, NOW, 8)["last_scan_ms"] is None
    scanned(store, storage, [EMAIL_TEXT])
    upload_done = overview(store, NOW, 8)["last_scan_ms"]
    assert upload_done is not None
    scheduled(store, tmp_path)
    assert overview(store, NOW, 8)["last_scan_ms"] >= upload_done


def test_active_scans_and_failed_scans(env):  # noqa: F811
    store, storage = env
    queued = make_scan(store, storage, [EMAIL_TEXT])
    view = overview(store, NOW, 8)
    assert view["active_scans"] == {"count": 1, "scans": [
        {"kind": "upload", "id": queued, "name": "Q3 records", "state": "queued", "files_finished": 0,
         "files_total": 1, "percent": 0}]}


# web W100 (canvas 00a): a connected source's run going on, and one waiting, are active scans
def test_a_sources_run_is_an_active_scan(env, tmp_path):  # noqa: F811
    store, _ = env
    source_id = scheduled(store, tmp_path)
    run_id, lease = store.start_run(source_id, {}, {}, 60_000)
    view = overview(store, NOW, 8)
    [row] = [s for s in view["active_scans"]["scans"] if s["kind"] == "source"]
    assert (row["id"], row["name"], row["state"], row["percent"]) == (run_id, "share", "running", 0)
    assert view["active_scans"]["count"] == 1
    store.finish_run(lease, "completed", {})
    assert overview(store, NOW, 8)["active_scans"] == {"count": 0, "scans": []}


def test_no_value_is_in_the_overview(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    scheduled(store, tmp_path)
    text = json.dumps(overview(store, NOW, 8))
    for value in ("alex.morgan", "98765", "asha.rao", "hunter2"):
        assert value not in text


def route_client(monkeypatch, tmp_path):
    from test_upload_api import KEY

    import pii_app.api.routes as api
    from pii_app.store import store as store_mod

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_API_KEY": KEY, "PII_STORE_URL": url,
                        "PII_DATA_DIR": str(tmp_path / "data"),
                        "PII_STORAGE_KEY_FILE": str(key_file), "PII_HMAC_KEYRING": str(keyring),
                        "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PII_API_KEYS_FILE", raising=False)
    return TestClient(api.app)


@pytest.mark.parametrize("weeks, status", [(0, 422), (27, 422), (4, 200)])
def test_the_route_bounds_the_period(monkeypatch, tmp_path, weeks, status):
    from test_upload_api import AUTH

    with route_client(monkeypatch, tmp_path) as client:
        response = client.get(f"/v1/overview?weeks={weeks}", headers=AUTH)
    assert response.status_code == status
    if status == 200:
        assert len(response.json()["weeks"]) == 4


# --- web W120: the Overview by organization and department, and by application -------------

def test_applications_are_compared_and_an_organization_narrows_the_sources(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [EMAIL_TEXT])
    scheduled(store, tmp_path, name="payroll-db")
    scheduled(store, tmp_path, text="Mail ravi.k@example.org\n", name="claims")
    scheduled(store, tmp_path, text="nothing here\n", name="loose")
    payroll = store.save_application(None, "Payroll", "Acme India", "HR", None, "admin")
    claims = store.save_application(None, "Claims", "Acme UK", "Finance", None, "admin")
    store.save_application(None, "Empty", "Acme India", "Legal", None, "admin")
    store.set_source_context("payroll-db", payroll["id"], None, None, "admin")
    store.set_source_context("claims", claims["id"], None, None, "admin")

    view = overview(store, int(time.time() * 1000), 8)
    assert view["scope"] is None and view["uploads"]["found"] == 1
    rows = {r["name"]: r for r in view["by_application"]}
    assert [r["name"] for r in view["by_application"]] == ["Payroll", "Claims", None]  # most values, none last
    assert rows["Payroll"]["risk"] == "high" and rows["Payroll"]["sources"] == 1
    assert rows["Payroll"]["values"] == sum(c["count"] for c in rows["Payroll"]["categories"])
    assert rows["Claims"]["organization"] == "Acme UK" and rows["Claims"]["top_category"] == "pi"
    assert (rows[None]["id"], rows[None]["sources"], rows[None]["values"], rows[None]["risk"]) == (None, 1, 0, None)
    assert "Empty" not in rows  # an application with no connected source

    india = overview(store, int(time.time() * 1000), 8, organization="Acme India")
    assert india["scope"] == {"organization": "Acme India", "department": None, "applications": 2, "sources": 1}
    assert india["sources"]["connected"] == 1 and india["sources"]["values"] == rows["Payroll"]["values"]
    assert india["uploads"]["found"] == 0 and india["uploads"]["files"] == 0  # uploads belong to no application
    assert all(h["kind"] == "source" for h in india["hotspots"]) and len(india["hotspots"]) == 1
    assert [r["name"] for r in india["by_application"]] == ["Payroll"]
    assert india["objects"]["upload_files"] == 0
    assert {"kind": "no_owner", "tone": "warning", "count": 1, "source_name": "payroll-db"} in india["attention"]
    finance = overview(store, int(time.time() * 1000), 8, department="Finance")
    assert [r["name"] for r in finance["by_application"]] == ["Claims"]
    nobody = overview(store, int(time.time() * 1000), 8, organization="Acme India", department="Finance")
    assert nobody["sources"]["connected"] == 0 and nobody["scope"]["applications"] == 0
    assert nobody["by_application"] == [] and nobody["hotspots"] == []


def test_the_route_narrows_by_organization_and_department(monkeypatch, tmp_path):
    from test_upload_api import AUTH

    with route_client(monkeypatch, tmp_path) as client:
        body = client.get("/v1/overview?organization=Acme%20India&department=HR", headers=AUTH).json()
        assert body["scope"] == {"organization": "Acme India", "department": "HR", "applications": 0, "sources": 0}
        assert client.get("/v1/overview?organization=", headers=AUTH).json()["scope"] is None
        assert client.get(f"/v1/overview?department={'x' * 201}", headers=AUTH).status_code == 422


# --- web W129: 08a's key numbers: hosting, applications, new values by week; untagged elements --

def test_connected_sources_are_split_by_hosting_and_counted_by_application(env, tmp_path):  # noqa: F811
    store, _ = env
    scheduled(store, tmp_path, name="branch-share")
    scheduled(store, tmp_path, name="core-share")
    scheduled(store, tmp_path, name="loose")
    core = store.save_application(None, "Core Banking", "Acme", None, None, "admin")
    store.save_application(None, "Empty", "Acme", None, None, "admin")
    store.set_source_context("core-share", core["id"], "on_prem", None, "admin")
    store.set_source_context("branch-share", core["id"], None, None, "admin")
    sources = overview(store, int(time.time() * 1000), 8)["sources"]
    # a folder's hosting is never derived: not set until an admin says (web W119)
    assert sources["hosting"] == {"on_prem": 1, "cloud": 0, "this_computer": 0, "not_set": 2}
    assert sources["applications"] == 1  # an application with no connected source isn't counted


def test_standing_source_values_are_counted_by_the_week_first_found(env, tmp_path):  # noqa: F811
    store, _ = env
    scheduled(store, tmp_path)
    view = overview(store, int(time.time() * 1000) + 1000, 8)
    assert view["sources"]["values"] > 0
    assert view["sources"]["new_by_week"] == [0] * 7 + [view["sources"]["values"]]
    # found before the window: standing, but not new in it
    later = overview(store, int(time.time() * 1000) + 9 * WEEK_MS, 8)
    assert later["sources"]["new_by_week"] == [0] * 8 and later["sources"]["values"] == view["sources"]["values"]


def test_a_value_marked_not_sensitive_is_not_counted_as_new(env, tmp_path):  # noqa: F811
    store, _ = env
    scheduled(store, tmp_path)
    before = sum(overview(store, int(time.time() * 1000) + 1000, 8)["sources"]["new_by_week"])
    finding = store.source_findings()[0]
    store.suppress_finding(finding["id"], "test value", "alex")
    after = overview(store, int(time.time() * 1000) + 1000, 8)["sources"]
    assert sum(after["new_by_week"]) == before - 1 == after["values"]


def test_no_policy_file_means_no_element_is_tagged(env, tmp_path):  # noqa: F811
    store, _ = env
    assert not [a for a in overview(store, NOW, 8)["attention"] if a["kind"] == "policy_not_set"]  # nothing found
    scheduled(store, tmp_path)
    kinds = {a["kind"]: a for a in overview(store, NOW, 8)["attention"]}
    assert kinds["policy_not_set"] == {"kind": "policy_not_set", "tone": "warning", "status": "not_set"}
    missing = overview(store, NOW, 8, policy_path=str(tmp_path / "missing.yaml"))["attention"]
    assert {"kind": "policy_not_set", "tone": "warning", "status": "error",
            "code": "policy_file_unreadable"} in missing
    good = overview(store, NOW, 8, policy_path="config/policy.example.yaml")["attention"]
    assert not [a for a in good if a["kind"] == "policy_not_set"]
