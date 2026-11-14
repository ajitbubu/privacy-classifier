"""Job runner, filesystem connector, CSV report and webhook delivery
(Wave 0: T5, T6, E1, E4, E5). Synthetic files and a local webhook only.
"""

import io
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pii_app import store as store_mod
from pii_app.connectors.base import mask_locator
from pii_app.connectors.fs import FsConnector
from pii_app.jobs import (
    EXIT_ALERTS_PENDING,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_SUPERSEDED,
    Job,
    JobConfigError,
    RunnerConfig,
    load_job,
    run_job,
)
from pii_app.keys import load_keyring
from pii_app.pipeline import Pipeline
from pii_app.report import write_csv
from pii_app.settings import Settings
from pii_app.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


class Webhook:
    """Local receiver that records events and can be told to fail."""

    def __init__(self):
        self.events, self.status = [], 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if outer.status == 200:
                    outer.events.append(json.loads(body))
                self.send_response(outer.status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def webhook():
    hook = Webhook()
    yield hook
    hook.close()


@pytest.fixture
def env(tmp_path, webhook):
    root = tmp_path / "share"
    root.mkdir()
    ring_path = tmp_path / "keyring.json"
    ring_path.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    hook_secret = tmp_path / "hook.url"
    hook_secret.write_text(webhook.url)
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({
        "version": 1, "name": "share", "full_rescan_every": 1000,
        "source": {"kind": "fs", "root": str(root)},
        "alerts": [{"kind": "webhook", "url_secret": str(hook_secret)}],
    })
    yield {"root": root, "store": store, "job": job, "keyring": load_keyring(str(ring_path)),
           "tmp": tmp_path, "webhook": webhook}
    store.close()


def run(env, **overrides):
    kwargs = dict(store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                  settings=SETTINGS, config=CONFIG)
    kwargs.update(overrides)
    return run_job(overrides.pop("job", env["job"]), **{k: v for k, v in kwargs.items()
                                                        if k != "job"})


# --- job file ----------------------------------------------------------------------


def test_unknown_job_key_is_rejected_with_field_name_only(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: x\nsource: {kind: fs, root: /data, secret: hunter2}\n")
    with pytest.raises(JobConfigError) as error:
        load_job(str(path))
    assert error.value.code == "job_invalid"
    assert error.value.fields == ["source.fs.secret"] or "source" in " ".join(error.value.fields)
    assert "hunter2" not in str(error.value) + " ".join(error.value.fields)


def test_non_yaml_job_file_rejected(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: [1\n")
    with pytest.raises(JobConfigError) as error:
        load_job(str(path))
    assert error.value.code == "job_file_not_yaml"


def test_stale_timeout_must_cover_two_heartbeats(monkeypatch):
    monkeypatch.setenv("PII_HEARTBEAT_SECONDS", "60")
    monkeypatch.setenv("PII_LEASE_STALE_SECONDS", "90")
    with pytest.raises(JobConfigError):
        RunnerConfig.from_env()


# --- filesystem connector ------------------------------------------------------------


def test_fs_connector_lists_supported_files_and_counts_the_rest(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.csv").write_text("x")
    (tmp_path / "c.exe").write_text("x")
    connector = FsConnector(str(tmp_path))
    assert sorted(ref.locator for ref in connector.list_assets()) == ["a.txt", "sub/b.csv"]
    assert connector.stats["skipped_unsupported"] == 1


def test_fs_connector_never_follows_symlinks_out_of_root(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("Email secret@example.com")
    root = tmp_path / "root"
    root.mkdir()
    os.symlink(outside, root / "link.txt")
    connector = FsConnector(str(root))
    assert list(connector.list_assets()) == []
    assert connector.stats["skipped_symlink"] == 1


def test_fs_connector_include_and_exclude(tmp_path):
    for name in ("keep.txt", "skip.txt"):
        (tmp_path / name).write_text("x")
    connector = FsConnector(str(tmp_path), include=["*.txt"], exclude=["skip.*"])
    assert [ref.locator for ref in connector.list_assets()] == ["keep.txt"]


def test_locator_masks_personal_data(env):
    masked = mask_locator("HR/alex@example.com/offer.txt", env["keyring"].fingerprint)
    assert "alex@example.com" not in masked and "[EMAIL#" in masked
    assert masked == mask_locator("HR/alex@example.com/offer.txt", env["keyring"].fingerprint)


# --- runs --------------------------------------------------------------------------


def test_g0_cycle_folder_to_store_to_report_to_alert(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com. SSN 123-45-6789.")
    (env["root"] / "b.csv").write_text("name,email\nSam,sam@example.com\n")

    outcome = run(env)
    assert (outcome.status, outcome.exit_code) == ("completed", EXIT_OK)
    assert outcome.summary["new_findings"] == 3
    assert outcome.summary["alerts"] == {"sent": 1, "failed": 0, "pending": 0}

    [event] = env["webhook"].events
    assert event["kind"] == "new_findings" and event["source"] == "share"
    assert event["payload"]["by_entity"] == {"EMAIL": 2, "US_SSN": 1}
    body = json.dumps(event)
    assert "alex@example.com" not in body and "123-45-6789" not in body
    assert "locators" not in event["payload"]  # include_paths is off by default

    out = io.StringIO()
    source_id = env["store"].ensure_source("share", "fs")
    assert write_csv(env["store"], source_id, out) == 3
    report = out.getvalue()
    assert "alex@example.com" not in report and "sam@example.com" not in report
    assert "b.csv,full,CONFIDENTIAL,EMAIL,csv/email" in report


def test_unchanged_files_are_skipped_and_do_not_re_alert(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    run(env)
    second = run(env)
    assert second.summary["assets"] == {"skipped_unchanged": 1}
    assert second.summary["new_findings"] == 0
    assert len(env["webhook"].events) == 1


def test_changed_file_alerts_only_on_the_new_value(env):
    path = env["root"] / "a.txt"
    path.write_text("Email alex@example.com.")
    run(env)
    path.write_text("Email alex@example.com and sam@example.com, now longer.")
    second = run(env)
    assert second.summary["new_findings"] == 1
    assert env["webhook"].events[-1]["payload"]["by_entity"] == {"EMAIL": 1}


def test_failed_asset_keeps_old_findings_and_marks_run_partial(env):
    path = env["root"] / "a.txt"
    path.write_text("Email alex@example.com.")
    run(env)
    path.write_bytes(b"x" * (10 * 1024 * 1024 + 1))  # now over the size limit
    outcome = run(env)
    assert (outcome.status, outcome.exit_code) == ("partial", EXIT_PARTIAL)
    assert outcome.summary["failures"] == {"file_size_limit": 1}
    source_id = env["store"].ensure_source("share", "fs")
    assert len(env["store"].findings_for_source(source_id)) == 1  # carried forward
    assert env["webhook"].events[-1]["kind"] == "run_partial"


def test_missing_root_fails_the_run_explicitly(env, tmp_path):
    job = env["job"].model_copy(update={"source": env["job"].source.model_copy(
        update={"root": str(tmp_path / "missing")})})
    outcome = run(env, job=job)
    assert (outcome.status, outcome.exit_code) == ("failed", EXIT_PARTIAL)
    assert env["webhook"].events[-1]["kind"] == "run_failed"


def test_webhook_outage_keeps_alerts_pending_until_next_run(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    env["webhook"].status = 500
    outcome = run(env)
    assert outcome.exit_code == EXIT_ALERTS_PENDING
    assert outcome.summary["alerts"]["pending"] == 1

    env["webhook"].status = 200
    again = run(env)
    assert again.exit_code == EXIT_OK
    assert [event["kind"] for event in env["webhook"].events] == ["new_findings"]


def test_locked_source_is_skipped(env):
    source_id = env["store"].ensure_source("share", "fs")
    env["store"].start_run(source_id, {}, {}, stale_after_ms=120_000)
    outcome = run(env)
    assert (outcome.status, outcome.exit_code) == ("skipped_locked", EXIT_OK)


def test_run_that_loses_its_lease_stops_as_superseded(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    (env["root"] / "b.txt").write_text("Email sam@example.com.")
    store = env["store"]
    real_read = FsConnector.read

    class Takeover(FsConnector):
        def read(self, ref):
            # Simulate a stall: the lease goes stale and another run takes it.
            store.clock = lambda: 10**15
            source_id = store.ensure_source("share", "fs")
            store.start_run(source_id, {}, {}, stale_after_ms=1)
            return real_read(self, ref)

    outcome = run(env, connector=Takeover(str(env["root"])))
    assert (outcome.status, outcome.exit_code) == ("superseded", EXIT_SUPERSEDED)
    assert store.run(outcome.run_id).status == "superseded"
    assert env["webhook"].events == []


def test_asset_with_child_age_is_reread_even_when_unchanged(env):
    (env["root"] / "a.txt").write_text("Student DOB: 2015-01-02")
    first = run(env)
    source_id = env["store"].ensure_source("share", "fs")
    entities = {row.entity for row in env["store"].findings_for_source(source_id)}
    assert "CHILD_AGE" in entities, first.summary
    second = run(env)
    assert second.summary["assets"] == {"scanned": 1}


def test_full_rescan_every_n_runs(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    job = env["job"].model_copy(update={"full_rescan_every": 2})
    run(env, job=job)  # completed_before=0 -> normal
    second = run(env, job=job)  # completed_before=1 -> full rescan
    assert second.summary["full_rescan"] is True
    assert second.summary["assets"] == {"scanned": 1}


def test_report_neutralizes_formula_filenames(env):
    (env["root"] / "=cmd.txt").write_text("Email alex@example.com.")
    run(env)
    out = io.StringIO()
    write_csv(env["store"], env["store"].ensure_source("share", "fs"), out)
    assert "\n'=cmd.txt," in out.getvalue()


# --- CLI ---------------------------------------------------------------------------


def test_cli_migrate_run_and_report(tmp_path, monkeypatch, capsys, webhook):
    import sys

    from pii_app.cli import main

    root = tmp_path / "share"
    root.mkdir()
    (root / "a.txt").write_text("Email alex@example.com.")
    ring = tmp_path / "keyring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    hook = tmp_path / "hook.url"
    hook.write_text(webhook.url)
    job = tmp_path / "job.yaml"
    job.write_text(
        f"version: 1\nname: share\nsource: {{kind: fs, root: '{root}'}}\n"
        f"alerts: [{{kind: webhook, url_secret: '{hook}'}}]\n"
    )
    for name, value in {
        "PII_STORE_URL": f"sqlite:///{tmp_path / 'store.db'}",
        "PII_HMAC_KEYRING": str(ring), "PII_NER_PROVIDER": "none", "PII_OCR": "off",
    }.items():
        monkeypatch.setenv(name, value)

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["privacy-scan", *args])
        try:
            main()
            code = 0
        except SystemExit as exit_info:
            code = exit_info.code
        return code, capsys.readouterr()

    assert cli("migrate")[0] == 0
    code, out = cli("run", "--job", str(job))
    assert code == 0 and json.loads(out.out)["status"] == "completed"
    assert "alex@example.com" not in out.out + out.err

    report = tmp_path / "report.csv"
    assert cli("report", "--job", str(job), "--out", str(report))[0] == 0
    assert "EMAIL" in report.read_text() and "alex@example.com" not in report.read_text()

    monkeypatch.setenv("PII_HMAC_KEYRING", str(tmp_path / "missing.json"))
    code, out = cli("run", "--job", str(job))
    assert code == 2 and "hmac_key_unavailable" in out.err


def test_cli_run_against_unmigrated_store_fails_with_code(tmp_path, monkeypatch, capsys):
    import sys

    from pii_app.cli import main

    job = tmp_path / "job.yaml"
    job.write_text(f"version: 1\nname: s\nsource: {{kind: fs, root: '{tmp_path}'}}\n")
    monkeypatch.setenv("PII_STORE_URL", f"sqlite:///{tmp_path / 'fresh.db'}")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "run", "--job", str(job)])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 3
    assert "store_not_migrated" in capsys.readouterr().err
