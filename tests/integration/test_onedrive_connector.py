"""OneDrive connector (gap T60) against the local fake of Graph that the SharePoint tests
use: a user's drive is found by the user, then read as a SharePoint library is.
Synthetic data only."""

import json
import secrets

import pytest
from test_sharepoint_connector import CONFIG, SETTINGS, graph  # noqa: F401  (fixture)

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import SourceError
from pii_app.connectors.onedrive import OneDriveConnector
from pii_app.jobs.jobs import Job, JobConfigError, load_job, run_job
from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod
from pii_app.store.store import Store


def source(graph, **kw):  # noqa: F811
    return {"tenant_id": "t1", "client_id": "c1", "client_secret_secret": graph.secret,
            "user": "alex@contoso.com", "graph_url": f"http://127.0.0.1:{graph.port}/v1.0",
            "authority": f"http://127.0.0.1:{graph.port}", **kw}


# gap T60: the user's drive, its folders, pages and throttling, as SharePoint's
def test_lists_a_users_onedrive(graph):  # noqa: F811
    waits = []
    c = OneDriveConnector(**source(graph), sleep=waits.append)
    refs = list(c.list_assets())
    assert sorted(r.locator for r in refs) == ["Payroll/secret.txt", "Payroll/staff.csv", "notes.txt"]
    assert "/v1.0/users/alex%40contoso.com/drive" in graph.calls
    assert not any(call.startswith("/v1.0/sites/") for call in graph.calls)
    ref = next(r for r in refs if r.locator == "Payroll/staff.csv")
    assert b"asha@example.com" in c.read(ref)
    assert graph.auth_seen_on_download == [None]  # the token stays on Graph


# gap T60: its own error codes
def test_an_unknown_user_or_a_bad_secret_has_its_own_code(graph):  # noqa: F811
    with pytest.raises(SourceError) as error:
        list(OneDriveConnector(**source(graph, user="nobody@contoso.com"), sleep=lambda s: None).list_assets())
    assert error.value.code == "onedrive_user_missing"
    graph.bad_secret = True
    with pytest.raises(SourceError) as error:
        list(OneDriveConnector(**source(graph), sleep=lambda s: None).list_assets())
    assert error.value.code == "onedrive_auth_failed"


# gap T60: a job runs it; a file it may not read makes the run partial; unchanged files skip
def test_a_job_runs_a_onedrive(graph, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", lambda s: None)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "alex-onedrive", "full_rescan_every": 1000,
                              "source": {"kind": "onedrive", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    first = run_job(job, **kwargs)
    assert first.status == "partial" and first.summary["failures"] == {"permission_denied": 1}
    assert run_job(job, **kwargs).summary["assets"]["skipped_unchanged"] == 2
    store.close()


def test_plain_http_endpoints_are_refused(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: o\nsource: {kind: onedrive, tenant_id: t, client_id: c, "
                    "client_secret_secret: x, user: a@b.c, graph_url: 'http://graph.example/v1.0'}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# web W43c: a OneDrive someone signed in to reads with their refresh token (delegated); a
# revoked one fails with the connector's auth code, never as zero findings.
def test_a_signed_in_onedrive_uses_its_refresh_token(graph, tmp_path):  # noqa: F811
    token = tmp_path / "refresh.token"
    token.write_text("rt-ok\n")
    c = OneDriveConnector(**source(graph, refresh_token_secret=str(token)), sleep=lambda s: None)
    assert list(c.list_assets())
    assert graph.grants == ["refresh_token"]
    token.write_text("rt-revoked")
    with pytest.raises(SourceError) as error:
        list(OneDriveConnector(**source(graph, refresh_token_secret=str(token)),
                               sleep=lambda s: None).list_assets())
    assert error.value.code == "onedrive_auth_failed"


# web W43d: the provider's new refresh token is written back to the in-memory secret (a saved
# source keeps it); a token from a file is never rewritten.
def test_a_rotated_refresh_token_is_written_back(graph, tmp_path):  # noqa: F811
    from pii_app.connectors.base import read_secret, secrets_in_memory

    graph.rotate_to = "rt-ok-next"
    with secrets_in_memory({"rt": "rt-ok"}) as refs:
        c = OneDriveConnector(**source(graph, refresh_token_secret=refs["rt"]), sleep=lambda s: None)
        assert list(c.list_assets())
        assert read_secret(refs["rt"], "x") == "rt-ok-next"
    token = tmp_path / "refresh.token"
    token.write_text("rt-ok")
    assert list(OneDriveConnector(**source(graph, refresh_token_secret=str(token)),
                                  sleep=lambda s: None).list_assets())
    assert token.read_text() == "rt-ok"


# gap T117 S9c: a OneDrive reads changes from its drive's delta feed as SharePoint does
def test_a_onedrive_changes_run_marks_a_deleted_file_gone(graph, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", lambda s: None)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "alex-onedrive", "changes": "delta",
                              "changes_every_minutes": 60,
                              "source": {"kind": "onedrive", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    run_job(job, **kwargs)
    graph.delta = {"t0": {"value": [{"id": "f2", "deleted": {}}], "next": "t1"}}
    changes = run_job(job, **kwargs, delta=True)
    assert changes.status == "changes" and changes.summary["changes"] == {"read": 0, "removed": 1}
    source_id = store.ensure_source("alex-onedrive", "onedrive")
    gone = store.unlisted_asset_ids(source_id)
    with store.engine.connect() as conn:
        rows = conn.execute(store_mod.assets.select().where(
            store_mod.assets.c.source_id == source_id)).all()
    assert {r.locator for r in rows if r.id in gone} == {"notes.txt"}
    store.close()
