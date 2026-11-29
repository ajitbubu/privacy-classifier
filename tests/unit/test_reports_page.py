"""Reports made from the Reports page (web W21): four kinds as CSV or one static HTML page,
kept with who made them; uploads count items and sources values, never added (web K15);
no value in any report; every HTML report says it is not a compliance certification;
downloads are attachments that cannot run script. Invented values."""

import json

import pytest
from fastapi.testclient import TestClient
from test_decisions import PHONE_AND_EMAIL
from test_overview import redact_all, scanned, scheduled
from test_worker import EMAIL_TEXT, env  # noqa: F401  (fixture)

from pii_app.api.reports import NOTICE, ReportError, build_report

NOW = 1_795_000_000_000
VALUES = ("alex.morgan", "98765", "asha.rao", "hunter2")


def test_summary_lists_uploads_and_sources_apart(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    scheduled(store, tmp_path)
    title, content, rows = build_report(store, "summary", "csv", NOW, "alex", pack="GDPR")
    assert title == "Regulation Summary: GDPR"
    lines = content.splitlines()
    assert lines[0] == "section,name,kind,unit,found,redacted,need_action"
    upload = next(line for line in lines if line.startswith("upload,"))
    source = next(line for line in lines if line.startswith("source,"))
    assert upload.endswith(",items,2,0,2")
    assert ",values," in source and rows == 2


def test_inventory_and_examples(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [EMAIL_TEXT])
    scheduled(store, tmp_path)
    _, content, _ = build_report(store, "inventory", "csv", NOW, "alex", examples=True)
    assert "upload,Q3 records,upload,Email address,pi,items,1,0" in content
    assert "example,Email address," in content  # its example shape, every character masked


def test_record_follows_the_redaction(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    redact_all(store, storage, scan_id)
    title, content, _ = build_report(store, "record", "html", NOW, "alex", scan_id=scan_id)
    assert title == "Redaction Record: Q3 records"
    assert "Redaction approved by" in content and "<td>verified</td>" in content
    assert NOTICE.split(":")[0] in content and "not a compliance certification" in content


def test_risk_ranks_every_hotspot(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [EMAIL_TEXT])
    scheduled(store, tmp_path)
    _, content, rows = build_report(store, "risk", "csv", NOW, "alex")
    lines = content.splitlines()[1:]
    assert rows == 2 and lines[0].startswith("source,") and lines[0].endswith(",high")


def test_bad_requests(env):  # noqa: F811
    store, _ = env
    for kwargs, code in (({"kind": "summary"}, "pack_required"),
                         ({"kind": "summary", "pack": "PCI_DSS"}, "pack_not_found"),
                         ({"kind": "record"}, "scan_required"),
                         ({"kind": "record", "scan_id": "nope"}, "scan_not_found")):
        with pytest.raises(ReportError) as caught:
            build_report(store, fmt="csv", now_ms=NOW, actor="alex", **kwargs)
        assert caught.value.code == code


def test_no_value_and_names_are_escaped(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    scheduled(store, tmp_path, name="share")
    text = ""
    for kind in ("summary", "inventory", "risk"):
        for fmt in ("csv", "html"):
            text += build_report(store, kind, fmt, NOW, "<b>alex</b>", pack="GDPR", examples=True)[1]
    for value in VALUES:
        assert value not in text
    assert "<b>alex</b>" not in text and "&lt;b&gt;alex&lt;/b&gt;" in text


# web W60: the Reports page CSV uses the shared guard; a scan name chosen by a user can't run
def test_csv_neutralises_formula_names(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT])
    store.rename_scan(scan_id, "=cmd|1")
    for kind in ("summary", "inventory", "risk"):
        content = build_report(store, kind, "csv", NOW, "alex", pack="GDPR")[1]
        assert "'=cmd|1" in content, kind
        assert "\n=cmd|1" not in content and ",=cmd|1" not in content, kind


def test_routes_make_list_and_download(monkeypatch, tmp_path):
    from test_upload_api import AUTH, KEY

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
    with TestClient(api.app) as client:
        made = client.post("/v1/reports", json={"kind": "inventory", "format": "html"}, headers=AUTH)
        assert made.status_code == 201
        report = made.json()
        assert "content" not in report and report["title"] == "Records of Processing"
        assert report["params"] == {"kind": "inventory", "pack": None, "scan_id": None, "examples": False}
        [listed] = client.get("/v1/reports", headers=AUTH).json()["reports"]
        assert listed["id"] == report["id"] and listed["size_bytes"] > 0
        download = client.get(f"/v1/reports/{report['id']}/download", headers=AUTH)
        assert download.status_code == 200
        assert download.headers["content-disposition"].startswith("attachment;")
        assert "sandbox" in download.headers["content-security-policy"]
        assert client.post("/v1/reports", json={"kind": "summary"}, headers=AUTH).status_code == 422
        assert client.post("/v1/reports", json={"kind": "record", "scan_id": "x"},
                           headers=AUTH).status_code == 404
        assert client.get("/v1/reports/nope/download", headers=AUTH).status_code == 404
        # The API's own CSRF check (second layer behind the proxy): a browser write needs it.
        bare = {k: v for k, v in AUTH.items() if k.lower() != "x-pii-csrf"}
        refused = client.post("/v1/reports", json={"kind": "risk"}, headers=bare)
        assert refused.status_code == 403 and refused.json()["detail"] == "csrf_header_required"
