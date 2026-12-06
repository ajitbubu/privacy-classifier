"""Job runner, filesystem connector, CSV report and webhook delivery
(Wave 0: gap T5, T6, E1, E4, E5). Synthetic files and a local webhook only.
"""

import csv
import io
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import mask_locator
from pii_app.connectors.fs import FsConnector
from pii_app.jobs.jobs import (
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
from pii_app.jobs.report import write_csv, write_html
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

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
    path = env["root"] / "a.html"  # read whole (gap T116 streams a large .txt)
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


# gap T14: webhook sink and outbox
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

    page = tmp_path / "report.html"
    assert cli("report", "--job", str(job), "--format", "html", "--out", str(page))[0] == 0
    assert page.read_text().startswith("<!doctype html>") and "EMAIL" in page.read_text()
    assert "alex@example.com" not in page.read_text()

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


# --- diff and suppressions (gap T13; gap A3, A4, E5, O6) --------------------------------


def report_rows(env):
    out = io.StringIO()
    write_csv(env["store"], env["store"].ensure_source("share", "fs"), out)
    return list(csv.DictReader(io.StringIO(out.getvalue())))


def test_inserting_a_line_does_not_re_alert(env):
    path = env["root"] / "a.txt"
    path.write_text("Email alex@example.com.\n")
    run(env)
    path.write_text("A new first line.\nEmail alex@example.com.\n")
    second = run(env)
    assert second.summary["assets"] == {"scanned": 1}
    assert second.summary["new_findings"] == 0
    assert len(env["webhook"].events) == 1


def test_report_status_follows_the_latest_read(env):
    first, second = env["root"] / "a.txt", env["root"] / "b.txt"
    first.write_text("Email alex@example.com and sam@example.com.")
    second.write_text("Email kim@example.com.")
    run(env)
    assert [row["status"] for row in report_rows(env)] == ["current"] * 3

    first.write_text("Email alex@example.com is the only one left here.")
    second.unlink()
    run(env)
    rows = report_rows(env)
    assert sorted(row["status"] for row in rows if row["locator"] == "a.txt") == [
        "current", "not_detected"]
    assert [row["status"] for row in rows if row["locator"] == "b.txt"] == ["asset_not_listed"]


def test_failed_read_carries_findings_as_unverified(env):
    """gap A4: a failed asset's earlier findings stay, and are not called gone."""
    path = env["root"] / "a.html"  # read whole (gap T116 streams a large .txt)
    path.write_text("Email alex@example.com.")
    run(env)
    path.write_bytes(b"x" * (10 * 1024 * 1024 + 1))  # now over the size limit
    assert run(env).status == "partial"
    assert [row["status"] for row in report_rows(env)] == ["unverified"]


def test_unreachable_source_changes_no_status(env, tmp_path):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    run(env)
    job = env["job"].model_copy(update={"source": env["job"].source.model_copy(
        update={"root": str(tmp_path / "missing")})})
    assert run(env, job=job).status == "failed"
    assert [row["status"] for row in report_rows(env)] == ["current"]


def test_finding_suppressed_while_its_alert_waits_is_left_out(env):
    """Plan Section 4: suppress between compose and send. The alert is composed
    again immediately before it is sent."""
    (env["root"] / "a.txt").write_text("Email alex@example.com. SSN 123-45-6789.")
    env["webhook"].status = 500
    assert run(env).exit_code == EXIT_ALERTS_PENDING

    [ssn] = [row for row in report_rows(env) if row["entity"] == "US_SSN"]
    env["store"].suppress_finding(ssn["finding_id"], "sample data", "asha")
    env["webhook"].status = 200
    assert run(env).exit_code == EXIT_OK

    [event] = env["webhook"].events
    assert event["payload"]["new_findings"] == 1
    assert event["payload"]["by_entity"] == {"EMAIL": 1}
    assert {row["entity"]: row["suppressed_by"] for row in report_rows(env)} == {
        "EMAIL": "", "US_SSN": "asha"}
    assert "sample data" not in json.dumps(event)  # the reason stays in the store


def test_alert_with_every_finding_suppressed_is_not_sent(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    env["webhook"].status = 500
    run(env)
    [row] = report_rows(env)
    env["store"].suppress_finding(row["finding_id"], "sample data", "asha")
    env["webhook"].status = 200
    again = run(env)
    assert env["webhook"].events == []
    assert again.exit_code == EXIT_OK and again.summary["alerts"]["pending"] == 0


def test_suppression_survives_key_rotation(env):
    """gap O6: two values in one log, one suppressed. After the key is rotated
    and the log is read again, exactly that one is suppressed and nothing re-alerts."""
    path = env["root"] / "app.log"
    path.write_text("login alex@example.com\nlogin sam@example.com\n")
    run(env)
    first, _ = report_rows(env)
    env["store"].suppress_finding(first["finding_id"], "service account", "asha")

    ring_path = env["tmp"] / "keyring.json"
    ring = json.loads(ring_path.read_text())
    ring_path.write_text(json.dumps({"active": "k2", "keys": {
        **ring["keys"], "k2": secrets.token_hex(32)}}))
    path.write_text("login alex@example.com\nlogin sam@example.com\nlogout\n")
    second = run(env, keyring=load_keyring(str(ring_path)))

    assert second.summary["new_findings"] == 0
    assert len(env["webhook"].events) == 1
    rows = report_rows(env)
    assert len(rows) == 2
    assert [row["finding_id"] for row in rows if row["suppressed_by"]] == [first["finding_id"]]
    source_id = env["store"].ensure_source("share", "fs")
    assert {row.key_id for row in env["store"].findings_for_source(source_id)} == {"k2"}


# --- HTML inventory report (gap T15; gap E3, Section 11) --------------------------------


def html_report(env):
    out = io.StringIO()
    rows = write_html(env["store"], env["store"].ensure_source("share", "fs"), "share", out)
    return rows, out.getvalue()


def test_html_report_escapes_names_and_holds_no_values(env):
    (env["root"] / "a<script>alert(1)<&script>.txt").write_text(
        "Email alex@example.com. SSN 123-45-6789.")
    (env["root"] / "empty.txt").write_text("nothing personal here")
    run(env)
    rows, page = html_report(env)
    assert rows == 3  # two findings and one asset without any
    assert "<script" not in page and "a&lt;script&gt;alert(1)&lt;&amp;script&gt;.txt" in page
    assert "alex@example.com" not in page and "123-45-6789" not in page
    assert "<dt>Highest tier</dt><dd>RESTRICTED</dd>" in page
    assert "<dt>New in the latest finished run</dt><dd>2</dd>" in page
    assert "<td>EMAIL</td><td>1</td><td>1</td>" in page  # By data type
    assert "class=\"banner\"" not in page  # nothing to warn about
    assert "default-src 'none'" in page and "<script" not in page and "http" not in page.replace(
        "http-equiv", "")


def test_html_report_for_a_source_never_scanned(env):
    rows, page = html_report(env)
    assert rows == 0
    assert "This source has not been scanned yet." in page and "0 assets." in page
    assert "<dt>Latest run</dt><dd>never</dd>" in page


def test_html_report_leads_with_failed_runs_and_coverage_gaps(env, tmp_path):
    path = env["root"] / "a.html"  # read whole (gap T116 streams a large .txt)
    path.write_text("Email alex@example.com.")
    (env["root"] / "b.txt").write_text("Email sam@example.com.")
    run(env)
    path.write_bytes(b"x" * (10 * 1024 * 1024 + 1))  # now over the size limit
    run(env)
    _rows, page = html_report(env)
    assert "1 of 2 assets were not fully read." in page
    assert "<td>failed:file_size_limit</td>" in page and "<td>unverified</td>" in page

    job = env["job"].model_copy(update={"source": env["job"].source.model_copy(
        update={"root": str(tmp_path / "missing")})})
    run(env, job=job)
    _rows, page = html_report(env)
    assert "The latest run did not finish (failed" in page
    assert "What follows is from earlier runs." in page
    assert "<td>EMAIL</td><td>2</td><td>2</td>" in page  # the earlier inventory is still shown


def test_html_report_shows_suppressions(env):
    (env["root"] / "a.txt").write_text("Email alex@example.com.")
    run(env)
    [row] = report_rows(env)
    env["store"].suppress_finding(row["finding_id"], "sample <b>data</b>", "asha")
    _rows, page = html_report(env)
    assert "<dt>Suppressed by a reviewer</dt><dd>1</dd>" in page
    assert "<td>current</td><td>asha</td>" in page
    assert "sample" not in page  # the reviewer's reason is not in the report


# --- `runs` and `sources test` (gap T17) -------------------------------------------------


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys, webhook):
    """Runs privacy-scan against a job on a folder with one file; returns
    (run(*args) -> (exit code, parsed stdout, stderr), root, job path)."""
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
    job.write_text(f"version: 1\nname: share\nsource: {{kind: fs, root: '{root}'}}\n"
                   f"alerts: [{{kind: webhook, url_secret: '{hook}'}}]\n")
    for name, value in {"PII_STORE_URL": f"sqlite:///{tmp_path / 'store.db'}",
                        "PII_HMAC_KEYRING": str(ring), "PII_NER_PROVIDER": "none",
                        "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)

    def run_cli(*args):
        monkeypatch.setattr(sys, "argv", ["privacy-scan", *args])
        try:
            main()
            code = 0
        except SystemExit as exit_info:
            code = exit_info.code or 0
        captured = capsys.readouterr()
        return code, json.loads(captured.out) if captured.out.strip() else None, captured.err

    return run_cli, root, job


def test_cli_runs_lists_newest_first_without_paths_or_values(cli):
    run_cli, root, job = cli
    run_cli("migrate")
    assert run_cli("runs", "--job", str(job))[1] == {"job": "share", "runs": []}  # never run

    run_cli("run", "--job", str(job))
    (root / "b.txt").write_text("Email sam@example.com.")
    run_cli("run", "--job", str(job))
    code, listed, _err = run_cli("runs", "--job", str(job))
    assert code == 0
    newest, oldest = listed["runs"]
    assert (newest["status"], newest["summary"]["assets"]) == (
        "completed", {"scanned": 1, "skipped_unchanged": 1})
    assert oldest["summary"]["new_findings"] == 1 and newest["started"] >= oldest["started"]
    assert newest["started"].endswith("+00:00") and newest["error_code"] is None
    text = json.dumps(listed)
    assert "example.com" not in text and "a.txt" not in text and str(root) not in text

    assert len(run_cli("runs", "--job", str(job), "--limit", "1")[1]["runs"]) == 1
    assert newest["baseline"]["consistency"] == "best_effort"  # gap T120


def test_cli_sources_test_checks_the_source_and_scans_nothing(cli, tmp_path):
    run_cli, root, job = cli  # the store is not migrated: this command needs none
    code, result, _err = run_cli("sources", "test", "--job", str(job))
    assert code == 0
    assert (result["status"], result["assets"], result["first_asset_read"]) == ("ok", 1, "ok")
    assert result["alert_secrets_readable"] == 1
    assert "a.txt" not in json.dumps(result) and str(root) not in json.dumps(result)
    assert not (tmp_path / "store.db").exists()

    (root / "a.txt").chmod(0)
    code, result, _err = run_cli("sources", "test", "--job", str(job))
    (root / "a.txt").chmod(0o600)
    assert (code, result["status"], result["first_asset_read"]) == (
        EXIT_PARTIAL, "failed", "permission_denied")


def test_cli_sources_test_reports_an_unreachable_source_and_bad_alert_secret(cli, tmp_path):
    run_cli, root, job = cli
    missing = tmp_path / "missing.yaml"
    missing.write_text(f"version: 1\nname: share\nsource: {{kind: fs, root: '{root}-gone'}}\n")
    code, result, _err = run_cli("sources", "test", "--job", str(missing))
    assert (code, result["status"], result["error"]) == (
        EXIT_PARTIAL, "failed", "source_root_missing")

    bad = tmp_path / "bad.yaml"
    bad.write_text(f"version: 1\nname: share\nsource: {{kind: fs, root: '{root}'}}\n"
                   f"alerts: [{{kind: webhook, url_secret: '{tmp_path / 'no-such-file'}'}}]\n")
    code, _result, err = run_cli("sources", "test", "--job", str(bad))
    assert code == 2 and "webhook_secret_unreadable" in err


# Regression (2026-11-16 /review of PR #2): a source lost mid-run (an SFTP drop,
# an unmounted share) escaped run_job and left the run "running" until its lease
# went stale; now the run ends as failed at once.
def test_source_lost_mid_run_fails_the_run_instead_of_hanging(env):
    from pii_app.connectors.base import SourceError

    (env["root"] / "a.txt").write_text("contact asha@example.com")

    class Dropping(FsConnector):
        def read(self, ref):
            raise SourceError("sftp_connection_lost")

    outcome = run(env, connector=Dropping(str(env["root"])))
    assert (outcome.status, outcome.summary["error"]) == ("failed", "sftp_connection_lost")
    source_id = env["store"].ensure_source("share", "fs")
    assert env["store"].count_runs(source_id, ("running",)) == 0
    assert run(env).status == "completed"  # the lease was released


# --- baseline manifests (gap T120; infra R2, R23) ------------------------------------


def test_a_full_run_records_its_baseline_without_names(env):
    (env["root"] / "a.txt").write_text("Email sam@example.com.")
    env["store"].clock = lambda: 1_700_000_000_000
    outcome = run(env, job=env["job"].model_copy(update={"alerts": []}))
    [row] = env["store"].runs_for_source(env["store"].source_id("share"), 5)
    baseline = row.versions["baseline"]
    assert row.id == outcome.run_id
    assert baseline["consistency"] == "best_effort" and baseline["cutoff_ms"] == 1_700_000_000_000
    assert baseline["config"] == row.versions["scan_config_hash"]
    assert baseline["key_id"] == env["keyring"].active and len(baseline["scope"]) == 64
    assert str(env["root"]) not in json.dumps(baseline)


def test_the_scope_digest_follows_the_source_settings_only(env):
    from pii_app.jobs.jobs import baseline_manifest

    job = env["job"]
    same = baseline_manifest(job.model_copy(update={"alerts": []}), env["keyring"], "c", 1)
    assert same["scope"] == baseline_manifest(job, env["keyring"], "c", 2)["scope"]
    moved = job.model_copy(update={"source": job.source.model_copy(update={"root": "/elsewhere"})})
    assert baseline_manifest(moved, env["keyring"], "c", 1)["scope"] != same["scope"]


def test_consistency_methods_by_kind():
    from pii_app.jobs.jobs import consistency_of

    def job(source, **extra):
        return Job.model_validate({"version": 1, "name": "x", "source": source, **extra})

    assert consistency_of(job({"kind": "fs", "root": "/data"})) == "best_effort"
    assert consistency_of(job({"kind": "s3", "bucket": "hr-docs"})) == "versioned_object"
    assert consistency_of(job({"kind": "sql", "url_secret": "/run/secrets/db"})) == "best_effort"
