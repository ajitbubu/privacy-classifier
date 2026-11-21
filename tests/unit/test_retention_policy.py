"""Retention rules for scheduled sources (gap T12: A5, gap O3). Synthetic data only."""

import csv
import io
import json
import os
import secrets
import time

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, run_job
from pii_app.jobs.report import write_csv, write_html
from pii_app.pipeline import Pipeline
from pii_app.policy.retention_policy import RetentionConfigError, load_rules
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

DAY_MS = 86_400_000
SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)

RULES = """
version: 1
rules:
  - name: mail-1y
    keep_days: 365
    clock: mtime
    entities: [EMAIL]
  - name: pan-7y
    keep_days: 2555
    clock: mtime
    entities: [IN_PAN]
  - name: rows-30d
    keep_days: 30
    clock: column:created_at
"""


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    rules = tmp_path / "rules.yaml"
    rules.write_text(RULES)
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    now = [int(time.time() * 1000)]
    store = Store(url, clock=lambda: now[0])
    yield {"root": root, "store": store, "now": now, "rules": str(rules), "tmp": tmp_path,
           "keyring": load_keyring(str(ring))}
    store.close()


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def fs_job(env, rules=None):
    return Job.model_validate({"version": 1, "name": "share", "full_rescan_every": 1000,
                               "retention_rules_ref": rules or env["rules"],
                               "source": {"kind": "fs", "root": str(env["root"])}})


def asset_retention(env, name, locator):
    source_id = env["store"].ensure_source(name, env["kind"] if "kind" in env else "fs")
    asset = next(a for a in env["store"].assets_for_source(source_id) if a.locator == locator)
    return {item["rule"]: item for item in asset.asset_metadata.get("retention", [])}


# --- rules file ----------------------------------------------------------------------


@pytest.mark.parametrize("body,code", [
    ("version: [1", "retention_rules_not_yaml"),
    ("version: 1\nrules: []\n", "retention_rules_invalid"),
    ("version: 1\nrules:\n  - {name: a, keep_days: 1, clock: created}\n", "retention_rules_invalid"),
    ("version: 1\nrules:\n  - {name: a, keep_days: 1, clock: mtime, delete: true}\n",
     "retention_rules_invalid"),
    ("version: 1\nrules:\n  - {name: a, keep_days: 1, clock: mtime}\n  - {name: a, keep_days: 2, clock: mtime}\n",
     "retention_rules_invalid"),
])
def test_invalid_rules_fail_explicitly(tmp_path, body, code):
    path = tmp_path / "rules.yaml"
    path.write_text(body)
    with pytest.raises(RetentionConfigError) as error:
        load_rules(str(path))
    assert error.value.code == code


def test_unreadable_rules_stop_the_run_before_it_starts(env):
    with pytest.raises(JobConfigError) as error:
        run(env, fs_job(env, rules=str(env["tmp"] / "missing.yaml")))
    assert error.value.code == "retention_rules_unreadable"
    assert env["store"].count_runs(env["store"].ensure_source("share", "fs"), ("completed",)) == 0


# --- file clock, re-dated every run (gap O3) --------------------------------------------------


def test_unchanged_file_crosses_its_limit_by_date_alone(env):
    path = env["root"] / "mail.txt"
    path.write_text("contact asha@example.com")
    old = time.time() - 300 * 86_400
    os.utime(path, (old, old))
    j = fs_job(env)

    first = run(env, j)
    assert first.summary["retention"] == {"assets_exceeding": 0}
    rules = asset_retention(env, "share", "mail.txt")
    assert rules["mail-1y"]["status"] == "within"
    assert "pan-7y" not in rules  # the file holds no PAN: the rule does not apply

    env["now"][0] += 100 * DAY_MS  # no change to the file
    second = run(env, j)
    assert second.summary["assets"] == {"skipped_unchanged": 1}
    assert second.summary["retention"] == {"assets_exceeding": 1}
    assert asset_retention(env, "share", "mail.txt")["mail-1y"]["status"] == "exceeds"

    out = io.StringIO()
    write_csv(env["store"], env["store"].ensure_source("share", "fs"), out)
    rows = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert {row["retention_exceeded"] for row in rows} == {"mail-1y"}
    page = io.StringIO()
    write_html(env["store"], env["store"].ensure_source("share", "fs"), "share", page)
    assert "older than a retention rule allows" in page.getvalue()


def test_column_rule_on_a_file_is_reported_unavailable_not_within(env):
    (env["root"] / "a.txt").write_text("contact asha@example.com")
    run(env, fs_job(env))
    assert asset_retention(env, "share", "a.txt")["rows-30d"]["status"] == "clock_unavailable"


# --- column clock on a table ---------------------------------------------------------------


def test_table_rows_older_than_the_rule_are_counted(env):
    db = env["tmp"] / "source.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    now = env["now"][0] / 1000
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE leads (id INTEGER PRIMARY KEY, email TEXT, created_at DATETIME)"))
        conn.execute(sa.text("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)"))
        for i, days in enumerate([1, 10, 45, 90]):
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - days * 86_400))
            conn.execute(sa.text("INSERT INTO leads VALUES (:i, :e, :c)"),
                         {"i": i, "e": f"u{i}@example.com", "c": stamp})
        conn.execute(sa.text("INSERT INTO notes VALUES (1, 'hello')"))
    engine.dispose()
    secret = env["tmp"] / "db.url"
    secret.write_text(f"sqlite:///{db}")
    j = Job.model_validate({"version": 1, "name": "crm", "retention_rules_ref": env["rules"],
                            "source": {"kind": "sql", "url_secret": str(secret)}})
    outcome = run(env, j)
    assert outcome.summary["retention"] == {"assets_exceeding": 1}
    env["kind"] = "sql"
    leads = asset_retention(env, "crm", "leads")["rows-30d"]
    assert (leads["status"], leads["rows_over"], leads["rows_dated"]) == ("exceeds", 2, 4)
    assert asset_retention(env, "crm", "notes")["rows-30d"]["status"] == "clock_unavailable"


# Regression (2026-11-16 /review of PR #2): an unchanged file was checked against
# every entity it had ever held, so a value removed by an edit came back.
def test_removed_value_does_not_come_back_on_an_unchanged_run(env):
    path = env["root"] / "mail.txt"
    path.write_text("contact asha@example.com")
    old = time.time() - 400 * 86_400
    os.utime(path, (old, old))
    j = fs_job(env)
    run(env, j)
    assert "mail-1y" in asset_retention(env, "share", "mail.txt")
    path.write_text("nothing personal here")
    os.utime(path, (old, old + 1))
    run(env, j)  # full read: EMAIL gone, so the EMAIL rule no longer applies
    assert "mail-1y" not in asset_retention(env, "share", "mail.txt")
    run(env, j)  # unchanged: must not resurrect it
    assert "mail-1y" not in asset_retention(env, "share", "mail.txt")


def test_bad_rules_file_is_refused_when_the_job_is_loaded(tmp_path):
    from pii_app.jobs.jobs import load_job

    rules = tmp_path / "rules.yaml"
    rules.write_text("version: 1\nrules: []\n")
    job_file = tmp_path / "job.yaml"
    job_file.write_text(f"version: 1\nname: x\nretention_rules_ref: {rules}\n"
                        "source: {kind: fs, root: /data}\n")
    with pytest.raises(JobConfigError) as error:
        load_job(str(job_file))
    assert error.value.code == "retention_rules_invalid"


# --- sampled tables (TODOS "Sampled tables: retention sees only the latest sample";
# decided 2026-11-17: a sample proves no absence, for retention as for the tier) -------


def test_a_column_rule_on_a_sample_with_no_old_rows_is_not_verified():
    from pii_app.policy.retention_policy import Rule, evaluate

    rule = [Rule(name="rows-30d", keep_days=30, clock="column:created_at")]
    sample = {"retention_rows": {"rows-30d": {"rows_over": 0, "rows_dated": 5}}}
    assert evaluate(rule, sample, set(), 0, complete=False)[0]["status"] == "not_verified"
    assert evaluate(rule, sample, set(), 0, complete=True)[0]["status"] == "within"
    old = {"retention_rows": {"rows-30d": {"rows_over": 1, "rows_dated": 5}}}
    assert evaluate(rule, old, set(), 0, complete=False)[0]["status"] == "exceeds"


def test_a_value_a_sample_missed_keeps_its_rule_until_a_full_read(env):
    rules = env["tmp"] / "mail-rules.yaml"
    rules.write_text("version: 1\nrules:\n  - name: mail-rows-30d\n    keep_days: 30\n"
                     "    clock: column:created_at\n    entities: [EMAIL]\n")
    db = env["tmp"] / "source.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(env["now"][0] / 1000 - 86_400))
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE contacts (id INTEGER PRIMARY KEY, note TEXT, created_at DATETIME)"))
        for i in range(3):
            conn.execute(sa.text("INSERT INTO contacts VALUES (:i, :n, :c)"),
                         {"i": i, "n": f"write to u{i}@example.com", "c": stamp})
    secret = env["tmp"] / "db.url"
    secret.write_text(f"sqlite:///{db}")

    def job(mode):
        return Job.model_validate({"version": 1, "name": "crm", "retention_rules_ref": str(rules),
                                   "source": {"kind": "sql", "url_secret": str(secret),
                                              "mode": mode, "sample_rows": 2}})

    env["kind"] = "sql"
    source_id = env["store"].ensure_source("crm", "sql")

    def tier():
        return next(a for a in env["store"].assets_for_source(source_id)
                    if a.locator == "contacts").tier

    run(env, job("sampled"))
    first = asset_retention(env, "crm", "contacts")["mail-rows-30d"]
    assert first["status"] == "not_verified"  # 2 of 3 rows read, none old
    held_tier = tier()

    with engine.begin() as conn:  # the next sample sees no email at all
        conn.execute(sa.text("UPDATE contacts SET note = 'nothing personal'"))
    run(env, job("sampled"))
    assert "mail-rows-30d" in asset_retention(env, "crm", "contacts")  # as the tier:
    assert tier() == held_tier                                          # still held

    run(env, job("full"))  # a complete read shows the emails are gone
    assert "mail-rows-30d" not in asset_retention(env, "crm", "contacts")
    engine.dispose()


# --- doc_created: the date a file records (TODOS: doc_created retention clock) -----------------


def _docx(path, created):
    import docx

    document = docx.Document()
    document.add_paragraph("contact asha@example.com")
    document.core_properties.created = created
    document.save(path)


DOC_RULES = """
version: 1
rules:
  - name: docs-1y
    keep_days: 365
    clock: doc_created
"""


def test_a_files_own_creation_date_is_its_clock(env, monkeypatch):
    from datetime import UTC, datetime

    from pii_app.jobs import jobs

    rules = env["tmp"] / "doc-rules.yaml"
    rules.write_text(DOC_RULES)
    _docx(env["root"] / "old.docx", datetime(2010, 1, 1, tzinfo=UTC))
    _docx(env["root"] / "new.docx", datetime.now(UTC))
    _docx(env["root"] / "future.docx", datetime(2999, 1, 1, tzinfo=UTC))  # untrusted: no clock
    (env["root"] / "plain.txt").write_text("contact asha@example.com")
    # A file read before this clock existed has no recorded date.
    monkeypatch.setattr(jobs, "_records_created", lambda name: False)
    j = fs_job(env, rules=str(rules))
    run(env, j)
    assert asset_retention(env, "share", "old.docx")["docs-1y"]["status"] == "clock_unavailable"

    monkeypatch.undo()
    env["now"][0] += DAY_MS
    second = run(env, j)
    assert second.summary["assets"] == {"skipped_unchanged": 4}  # read for the date only
    status = {name: asset_retention(env, "share", name)["docs-1y"]["status"]
              for name in ("old.docx", "new.docx", "future.docx", "plain.txt")}
    assert status == {"old.docx": "exceeds", "new.docx": "within",
                      "future.docx": "clock_unavailable", "plain.txt": "clock_unavailable"}

    env["now"][0] += 400 * DAY_MS  # the recorded date is kept; the file is not read again
    monkeypatch.setattr(jobs, "created_ms", lambda data, name: pytest.fail("read again"))
    run(env, j)
    assert asset_retention(env, "share", "new.docx")["docs-1y"]["status"] == "exceeds"


def test_a_changed_file_records_its_date_when_scanned(env):
    from datetime import UTC, datetime

    rules = env["tmp"] / "doc-rules.yaml"
    rules.write_text(DOC_RULES)
    _docx(env["root"] / "a.docx", datetime(2010, 1, 1, tzinfo=UTC))
    run(env, fs_job(env, rules=str(rules)))
    retention = asset_retention(env, "share", "a.docx")["docs-1y"]
    assert retention["status"] == "exceeds" and retention["age_days"] > 365
