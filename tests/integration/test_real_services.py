"""Real-service tests (gap T58): each cloud connector against a real account, skipped unless that
service's PII_TEST_<SERVICE>_* variables are set. Test accounts only, never one holding customer
data (gap T58): every connector only reads, but a run reads whatever the location holds.

Each test builds the source through the job schema (as a saved source is), then:
  1. Test Connection (jobs.probe_source): the location lists and its first asset reads;
  2. a run into a throwaway store completes with no failed asset and at least one scanned;
  3. a second run skips every unchanged file (records are read again: gap O1);
  4. with PII_TEST_<SERVICE>_PLANTED_EMAIL (an invented address put in a test file or record),
     the value is found by its fingerprint (the data-subject lookup) and stored nowhere.
Nothing about a value is printed: assertions report counts and fixed codes only.

Secrets are given as values in the environment and held in memory for the test
(connectors.base.secrets_in_memory), never written to a file. A sign-in refresh token is read
from PII_TEST_<SERVICE>_REFRESH_TOKEN_FILE; when the provider rotates it (Salesforce revokes the
old one), the new one is written back to that file. docs/runbooks/real-service-tests.md lists
every variable.
"""

import json
import os
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.audit.lookup import lookup
from pii_app.connectors.base import memory_secret, secrets_in_memory
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store


def _env(service: str, required: list[str], optional: list[str] = ()) -> dict[str, str]:
    """The service's variables (without the prefix), or skip naming the missing ones."""
    prefix = f"PII_TEST_{service}_"
    missing = [prefix + name for name in required if not os.environ.get(prefix + name)]
    if missing:
        pytest.skip(f"set {', '.join(missing)} to run against a real {service.lower()} test account")
    return {name: os.environ[prefix + name] for name in [*required, *optional]
            if os.environ.get(prefix + name)}


def _list(value: str | None) -> list[str] | None:
    return [part.strip() for part in value.split(",") if part.strip()] if value else None


@contextmanager
def _secrets(values: dict[str, str], token_file: str | None) -> Iterator[dict[str, str]]:
    """In-memory references for the secrets (and the refresh token from its file); a rotated
    refresh token is written back to its file afterwards."""
    held = dict(values)
    if token_file:
        held["refresh_token_secret"] = Path(token_file).read_text(encoding="utf-8").strip()
    with secrets_in_memory(held) as refs:
        try:
            yield refs
        finally:
            if token_file:
                now = memory_secret(refs["refresh_token_secret"])
                if now and now != held["refresh_token_secret"]:
                    path = Path(token_file)
                    path.write_text(now + "\n", encoding="utf-8")
                    path.chmod(0o600)


def _check(name: str, source: dict[str, Any], tmp_path: Path, planted: str | None,
           *, record_assets: bool = False, rereads: Callable[[str], bool] | None = None) -> None:
    """Steps 1-4 of the module docstring for one source. Records (record_assets: every asset
    but Files/) or what rereads names (Slack's open month, gap T99) are read on every run."""
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    job = Job.model_validate({"version": 1, "name": name, "source": source})

    probe = probe_source(build_connector(job, keyring), limit=100)
    assert probe.get("error") is None, f"listing failed: {probe.get('error')}"
    assert probe["assets"] >= 1, "the test location lists no supported asset: add a test file"
    assert probe["first_asset_read"] == "ok", f"first asset unreadable: {probe['first_asset_read']}"

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=Settings(provider="none", ocr=False),
                          config=RunnerConfig(60, 120, 300))
    try:
        first = run()
        assert first.status == "completed", first.summary.get("error")
        counts = first.summary["assets"]
        assert counts.get("failed", 0) == 0 and counts.get("scanned", 0) >= 1, counts

        source_id = store.ensure_source(name, source["kind"])
        reread = rereads or (lambda locator: record_assets and not locator.startswith("Files/"))
        files = sum(1 for asset in store.assets_for_source(source_id) if not reread(asset.locator))
        second = run()
        assert second.status == "completed", second.summary.get("error")
        again = second.summary["assets"]
        assert again.get("skipped_unchanged", 0) == files, again  # unchanged files not read again
        if not record_assets and rereads is None:
            assert again.get("scanned", 0) == 0, again

        if planted:
            assert lookup(store, keyring, "EMAIL", planted), "the planted address was not found"
            with store.engine.connect() as conn:  # and it is stored nowhere, in any table
                for table in store_mod.metadata.sorted_tables:
                    rows = conn.execute(sa.select(table)).all()
                    assert planted.lower() not in repr(rows).lower(), f"value stored in {table.name}"
    finally:
        store.close()


# --- the services -----------------------------------------------------------------------------

def test_salesforce(tmp_path):
    env = _env("SALESFORCE", ["LOGIN_URL", "CLIENT_ID", "CLIENT_SECRET"],
               ["REFRESH_TOKEN_FILE", "INCLUDE", "FILES", "PLANTED_EMAIL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, env.get("REFRESH_TOKEN_FILE")) as refs:
        _check("real-salesforce", {
            "kind": "salesforce", "login_url": env["LOGIN_URL"], "client_id": env["CLIENT_ID"], **refs,
            "include": _list(env.get("INCLUDE")) or ["Contact"], "mode": "sampled", "sample_rows": 50,
            "files": env.get("FILES") == "1"}, tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_hubspot(tmp_path):  # gap T97
    env = _env("HUBSPOT", ["ACCESS_TOKEN"], ["INCLUDE", "PLANTED_EMAIL", "API_URL"])
    with _secrets({"access_token_secret": env["ACCESS_TOKEN"]}, None) as refs:
        _check("real-hubspot", {
            "kind": "hubspot", **refs, "include": _list(env.get("INCLUDE")) or ["contacts"],
            "mode": "sampled", "sample_rows": 50,
            **({"api_url": env["API_URL"]} if env.get("API_URL") else {})},
            tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_outreach(tmp_path):  # gap T98: signed in; the token file is updated as it rotates
    env = _env("OUTREACH", ["CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN_FILE", "REDIRECT_URI"],
               ["INCLUDE", "PLANTED_EMAIL", "API_URL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, env["REFRESH_TOKEN_FILE"]) as refs:
        _check("real-outreach", {
            "kind": "outreach", "client_id": env["CLIENT_ID"], "redirect_uri": env["REDIRECT_URI"],
            **refs, "include": _list(env.get("INCLUDE")) or ["prospects"], "mode": "sampled",
            "sample_rows": 50, **({"api_url": env["API_URL"]} if env.get("API_URL") else {})},
            tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_slack(tmp_path):  # gap T99: the open month is read on every run
    env = _env("SLACK", ["BOT_TOKEN"], ["INCLUDE", "MONTHS", "FILES", "PLANTED_EMAIL", "API_URL",
                                         "FILES_URL"])
    now = datetime.now(UTC).strftime("%Y-%m")
    with _secrets({"bot_token_secret": env["BOT_TOKEN"]}, None) as refs:
        _check("real-slack", {
            "kind": "slack", **refs, "include": _list(env.get("INCLUDE")) or ["*"],
            "months": int(env.get("MONTHS") or 1), "files": env.get("FILES", "1") == "1",
            **{k.lower(): env[k] for k in ("API_URL", "FILES_URL") if env.get(k)}},
            tmp_path, env.get("PLANTED_EMAIL"), rereads=lambda locator: locator.endswith(f"/{now}.jsonl"))


def test_highspot(tmp_path):  # gap T100
    env = _env("HIGHSPOT", ["API_URL", "CLIENT_KEY", "CLIENT_SECRET"], ["INCLUDE", "PLANTED_EMAIL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, None) as refs:
        _check("real-highspot", {
            "kind": "highspot", "api_url": env["API_URL"], "client_key": env["CLIENT_KEY"], **refs,
            "include": _list(env.get("INCLUDE")) or ["*"]}, tmp_path, env.get("PLANTED_EMAIL"))


def test_firebase(tmp_path):  # gap T101
    env = _env("FIREBASE", ["PROJECT_ID", "CREDENTIALS_FILE"],
               ["PARTS", "DATABASE_URL", "STORAGE_BUCKET", "PLANTED_EMAIL"])
    parts = _list(env.get("PARTS")) or ["firestore", "users", "storage", "realtime_database"]
    with _secrets({"credentials_secret": Path(env["CREDENTIALS_FILE"]).read_text()}, None) as refs:
        _check("real-firebase", {
            "kind": "firebase", "project_id": env["PROJECT_ID"], **refs,
            **{part: part in parts for part in ("firestore", "users", "storage", "realtime_database")},
            "database_url": env.get("DATABASE_URL"), "storage_bucket": env.get("STORAGE_BUCKET")},
            tmp_path, env.get("PLANTED_EMAIL"))


def test_s4hana(tmp_path):  # gap T102: Basic, or OAuth 2.0 client credentials with TOKEN_URL
    env = _env("S4HANA", ["BASE_URL"], ["SERVICES", "SAP_CLIENT", "USERNAME", "PASSWORD", "TOKEN_URL",
                                         "CLIENT_ID", "CLIENT_SECRET", "INCLUDE", "PLANTED_EMAIL",
                                         "ODATA_VERSION"])
    odata_version = env.get("ODATA_VERSION", "v2").lower()
    services = _list(env.get("SERVICES"))
    if odata_version == "v4" and not services:
        pytest.skip("set PII_TEST_S4HANA_SERVICES to an exact released OData V4 service path")
    if odata_version not in {"v2", "v4"}:
        pytest.fail("PII_TEST_S4HANA_ODATA_VERSION must be v2 or v4")
    if env.get("TOKEN_URL"):
        sign_in = {"token_url": env["TOKEN_URL"], "client_id": env.get("CLIENT_ID")}
        held = {"client_secret_secret": env.get("CLIENT_SECRET", "")}
    else:
        sign_in, held = {"username": env.get("USERNAME")}, {"password_secret": env.get("PASSWORD", "")}
    with _secrets(held, None) as refs:
        _check("real-s4hana", {
            "kind": "s4hana", "base_url": env["BASE_URL"], **sign_in, **refs,
            "services": services or ["/sap/opu/odata/sap/API_BUSINESS_PARTNER"],
            "odata_version": odata_version,
            "sap_client": env.get("SAP_CLIENT"), "include": _list(env.get("INCLUDE")) or ["*"],
            "mode": "sampled", "sample_rows": 50}, tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_successfactors(tmp_path):  # gap T103: SAML bearer, or Basic with USERNAME
    env = _env("SUCCESSFACTORS", ["API_URL", "COMPANY_ID"],
               ["CLIENT_ID", "USER_ID", "PRIVATE_KEY_FILE", "USERNAME", "PASSWORD", "ENTITIES",
                "PLANTED_EMAIL"])
    if env.get("USERNAME"):
        sign_in, held = {"username": env["USERNAME"]}, {"password_secret": env.get("PASSWORD", "")}
    else:
        sign_in = {"client_id": env.get("CLIENT_ID"), "user_id": env.get("USER_ID")}
        held = {"private_key_secret": Path(env["PRIVATE_KEY_FILE"]).read_text()
                if env.get("PRIVATE_KEY_FILE") else ""}
    with _secrets(held, None) as refs:
        _check("real-successfactors", {
            "kind": "successfactors", "api_url": env["API_URL"], "company_id": env["COMPANY_ID"],
            **sign_in, **refs, "entities": _list(env.get("ENTITIES")) or ["User", "PerEmail"],
            "mode": "sampled", "sample_rows": 50}, tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_sap_rfc(tmp_path):  # gap T105
    env = _env("SAP_RFC", ["BASE_URL", "CLIENT", "USER", "PASSWORD"], ["TABLES", "PLANTED_EMAIL"])
    with _secrets({"password_secret": env["PASSWORD"]}, None) as refs:
        _check("real-sap-rfc", {
            "kind": "sap_rfc", "base_url": env["BASE_URL"], "sap_client": env["CLIENT"],
            "user": env["USER"], **refs, "tables": _list(env.get("TABLES")) or ["KNA1"],
            "mode": "sampled", "sample_rows": 50},
            tmp_path, env.get("PLANTED_EMAIL"), record_assets=True)


def test_sharepoint_online(tmp_path):
    env = _env("SHAREPOINT", ["TENANT_ID", "CLIENT_ID", "CLIENT_SECRET", "SITE_HOSTNAME"],
               ["SITE_PATH", "DRIVE", "FOLDER", "REFRESH_TOKEN_FILE", "PLANTED_EMAIL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, env.get("REFRESH_TOKEN_FILE")) as refs:
        _check("real-sharepoint", {
            "kind": "sharepoint", "tenant_id": env["TENANT_ID"], "client_id": env["CLIENT_ID"], **refs,
            "site_hostname": env["SITE_HOSTNAME"], "site_path": env.get("SITE_PATH", ""),
            "drive": env.get("DRIVE", "Documents"), "folder": env.get("FOLDER", "")},
            tmp_path, env.get("PLANTED_EMAIL"))


def test_onedrive(tmp_path):
    env = _env("ONEDRIVE", ["TENANT_ID", "CLIENT_ID", "CLIENT_SECRET", "USER", "FOLDER"],
               ["REFRESH_TOKEN_FILE", "PLANTED_EMAIL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, env.get("REFRESH_TOKEN_FILE")) as refs:
        _check("real-onedrive", {
            "kind": "onedrive", "tenant_id": env["TENANT_ID"], "client_id": env["CLIENT_ID"], **refs,
            "user": env["USER"], "folder": env["FOLDER"]}, tmp_path, env.get("PLANTED_EMAIL"))


def test_m365_mail(tmp_path):
    env = _env("M365MAIL", ["TENANT_ID", "CLIENT_ID", "CLIENT_SECRET", "MAILBOX"],
               ["SINCE_DAYS", "REFRESH_TOKEN_FILE", "PLANTED_EMAIL"])
    with _secrets({"client_secret_secret": env["CLIENT_SECRET"]}, env.get("REFRESH_TOKEN_FILE")) as refs:
        _check("real-m365mail", {
            "kind": "m365mail", "tenant_id": env["TENANT_ID"], "client_id": env["CLIENT_ID"], **refs,
            "mailboxes": [env["MAILBOX"]], "since_days": int(env.get("SINCE_DAYS", "7"))},
            tmp_path, env.get("PLANTED_EMAIL"))


def test_google_drive(tmp_path):
    env = _env("GDRIVE", ["FOLDER_ID"], ["CREDENTIALS_FILE", "CLIENT_ID", "CLIENT_SECRET",
                                         "REFRESH_TOKEN_FILE", "DRIVE_ID", "SUBJECT", "PLANTED_EMAIL"])
    source: dict[str, Any] = {"kind": "gdrive", "folder_id": env["FOLDER_ID"],
                              "drive_id": env.get("DRIVE_ID"), "subject": env.get("SUBJECT")}
    if env.get("CREDENTIALS_FILE"):  # a service account's key
        values, token_file = {"credentials_secret": Path(env["CREDENTIALS_FILE"]).read_text()}, None
    elif {"CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN_FILE"} <= set(env):  # signed in (web W43c)
        values, token_file = {"client_secret_secret": env["CLIENT_SECRET"]}, env["REFRESH_TOKEN_FILE"]
        source["client_id"] = env["CLIENT_ID"]
    else:
        pytest.skip("set PII_TEST_GDRIVE_CREDENTIALS_FILE, or PII_TEST_GDRIVE_CLIENT_ID, "
                    "_CLIENT_SECRET and _REFRESH_TOKEN_FILE")
    with _secrets(values, token_file) as refs:
        _check("real-gdrive", {**source, **refs}, tmp_path, env.get("PLANTED_EMAIL"))


def test_s3(tmp_path):
    env = _env("S3", ["BUCKET"], ["PREFIX", "REGION", "ENDPOINT_URL", "ACCESS_KEY_ID",
                                  "SECRET_ACCESS_KEY", "PLANTED_EMAIL"])
    values = {}
    if env.get("ACCESS_KEY_ID") and env.get("SECRET_ACCESS_KEY"):  # else the default chain
        values["credentials_secret"] = json.dumps({"access_key_id": env["ACCESS_KEY_ID"],
                                                   "secret_access_key": env["SECRET_ACCESS_KEY"]})
    with _secrets(values, None) as refs:
        _check("real-s3", {"kind": "s3", "bucket": env["BUCKET"], "prefix": env.get("PREFIX", ""),
                           "region": env.get("REGION"), "endpoint_url": env.get("ENDPOINT_URL"), **refs},
               tmp_path, env.get("PLANTED_EMAIL"))


# --- the tests above, run against the fakes, so they cannot rot unnoticed ---------------------

def test_the_checks_against_the_fake_salesforce_org(tmp_path, monkeypatch):
    from test_salesforce_connector import Org

    org = Org()
    try:
        token = tmp_path / "refresh.token"
        token.write_text("rt-ok\n")
        org.rotate_to = "rt-ok-next"  # a rotated token is written back to its file
        for name, value in {"LOGIN_URL": f"http://127.0.0.1:{org.port}", "CLIENT_ID": "k",
                            "CLIENT_SECRET": "s3cret", "REFRESH_TOKEN_FILE": str(token),
                            "INCLUDE": "Lead", "FILES": "1", "PLANTED_EMAIL": "lead1@example.org"}.items():
            monkeypatch.setenv(f"PII_TEST_SALESFORCE_{name}", value)
        test_salesforce(tmp_path)
        assert token.read_text().strip() == "rt-ok-next"
        assert len(org.downloads) == 2  # each supported File once: the second run skipped them
    finally:
        org.close()


def test_the_checks_against_the_fake_hubspot_account(tmp_path, monkeypatch):  # gap T97
    from test_hubspot_connector import TOKEN, Portal

    portal = Portal()
    try:
        for name, value in {"ACCESS_TOKEN": TOKEN, "API_URL": f"http://127.0.0.1:{portal.port}",
                            "INCLUDE": "contacts,notes",
                            "PLANTED_EMAIL": "person2@example.com"}.items():
            monkeypatch.setenv(f"PII_TEST_HUBSPOT_{name}", value)
        test_hubspot(tmp_path)
    finally:
        portal.close()


def test_the_checks_against_the_fake_outreach_org(tmp_path, monkeypatch):  # gap T98
    from test_outreach_connector import CALLBACK, Org

    org = Org()
    try:
        token = tmp_path / "refresh.token"
        token.write_text("rt-1\n")
        for name, value in {"CLIENT_ID": "app-id", "CLIENT_SECRET": "s3cret",
                            "REFRESH_TOKEN_FILE": str(token), "REDIRECT_URI": CALLBACK,
                            "API_URL": f"http://127.0.0.1:{org.port}", "INCLUDE": "prospects",
                            "PLANTED_EMAIL": "person2@example.com"}.items():
            monkeypatch.setenv(f"PII_TEST_OUTREACH_{name}", value)
        test_outreach(tmp_path)
        assert token.read_text().strip() == org.refresh  # the rotated token was kept
    finally:
        org.close()


def test_the_checks_against_the_fake_slack_workspace(tmp_path, monkeypatch):  # gap T99
    from test_slack_connector import TOKEN, Workspace

    workspace = Workspace()
    try:
        base = f"http://127.0.0.1:{workspace.port}"
        for name, value in {"BOT_TOKEN": TOKEN, "API_URL": f"{base}/api", "FILES_URL": base,
                            "INCLUDE": "general", "MONTHS": "120",
                            "PLANTED_EMAIL": "jan.person@example.com"}.items():
            monkeypatch.setenv(f"PII_TEST_SLACK_{name}", value)
        test_slack(tmp_path)
    finally:
        workspace.close()


def test_the_checks_against_the_fake_highspot_instance(tmp_path, monkeypatch):  # gap T100
    from test_highspot_connector import KEY, SECRET, Instance

    instance = Instance()
    try:
        for name, value in {"API_URL": f"http://127.0.0.1:{instance.port}/v1.0", "CLIENT_KEY": KEY,
                            "CLIENT_SECRET": SECRET, "INCLUDE": "Sales*",
                            "PLANTED_EMAIL": "case.person@example.com"}.items():
            monkeypatch.setenv(f"PII_TEST_HIGHSPOT_{name}", value)
        test_highspot(tmp_path)
    finally:
        instance.close()


def test_the_checks_against_a_mocked_s3_bucket(tmp_path, monkeypatch):
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="pii-test")
        client.put_object(Bucket="pii-test", Key="t58/claim.txt", Body=b"Mail planted.person@example.com\n")
        client.put_object(Bucket="pii-test", Key="other/skip.txt", Body=b"outside the prefix\n")
        for name, value in {"BUCKET": "pii-test", "PREFIX": "t58/", "REGION": "us-east-1",
                            "ACCESS_KEY_ID": "testing", "SECRET_ACCESS_KEY": "testing",
                            "PLANTED_EMAIL": "planted.person@example.com"}.items():
            monkeypatch.setenv(f"PII_TEST_S3_{name}", value)
        test_s3(tmp_path)

        monkeypatch.setenv("PII_TEST_S3_PLANTED_EMAIL", "not.there@example.com")
        with pytest.raises(AssertionError, match="planted address was not found"):
            (tmp_path / "again").mkdir()
            test_s3(tmp_path / "again")
