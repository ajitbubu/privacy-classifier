"""The report's coverage with named denominators (gap T140; infra R24, T10): files and other
objects apart from tables, a table's columns as its data elements (a skipped binary column not
read), rows read of a total with estimated totals labeled, and whether the latest full listing
finished apart from what was read. Counts only, never a name. Invented values only."""

import io
import json
import secrets

import pytest
import sqlalchemy as sa

import pii_app.connectors.sql as sql_mod
from pii_app.audit.keys import load_keyring
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.jobs.report import coverage, summary, write_html
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
SETTINGS = Settings(provider="none", ocr=False)


@pytest.fixture
def env(tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    yield {"tmp": tmp_path, "store": store, "keyring": load_keyring(str(ring))}
    store.close()


def run(env, job):
    return run_job(job, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def crm(env):
    """customers: 40 rows, an email, a phone and a photo (binary, never read); notes: 3 rows."""
    db = env["tmp"] / "crm.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, "
                             "phone TEXT, photo BLOB)"))
        for n in range(40):
            conn.execute(sa.text("INSERT INTO customers VALUES (:n, :e, '555-123-4567', x'89')"),
                         {"n": n, "e": f"person{n}@example.com"})
        conn.execute(sa.text("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)"))
        for n in range(3):
            conn.execute(sa.text("INSERT INTO notes VALUES (:n, 'plain')"), {"n": n})
    engine.dispose()
    secret = env["tmp"] / "url"
    secret.write_text(f"sqlite:///{db}")
    return Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "sql", "url_secret": str(secret), "mode": "sampled", "sample_rows": 10}})


# gap T140: tables' columns are data elements, rows read of a total, an estimate labeled.
def test_tables_count_columns_as_elements_and_rows_read_of_their_total(env, monkeypatch):
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 20)
    real = sql_mod._estimate
    monkeypatch.setattr(sql_mod, "_estimate",  # customers: a catalogue estimate past the limit
                        lambda conn, table: (500, False) if table.name == "customers"
                        else real(conn, table))
    job = crm(env)
    assert run(env, job).status == "completed"
    source_id = env["store"].source_id("crm")
    found = coverage(env["store"], source_id)
    assert found["tables"] == {"listed": 2, "complete": 1, "sampled": 1, "partial": 0,
                               "metadata_only": 0, "failed": 0}  # customers sampled, notes whole
    assert found["objects"]["listed"] == 0  # tables are never objects
    assert found["data_elements"] == {"listed": 6, "read": 5}  # the photo column not read
    assert found["records"] == {"read": 13, "total": 503, "totals_estimated": 1,
                                "totals_unknown": 0}
    assert found["listing"]["latest_full_run"] == "completed" and found["listing"]["finished"]
    assert found["listing"]["connector"]["tables"] == 2
    assert summary(env["store"], "crm", source_id)["coverage"] == found
    out = io.StringIO()
    write_html(env["store"], source_id, "crm", out)
    page = out.getvalue()
    assert "Tables read fully</dt><dd>1 of 2" in page
    assert "Data elements (columns) read</dt><dd>5 of 6" in page
    assert "Records (rows) read</dt><dd>13 of 503; 1 of the tables&#x27; totals are estimates" in page


# gap T140: a listing that did not finish says so, apart from what earlier reads covered.
def test_a_listing_that_did_not_finish_is_apart_from_what_was_read(env):
    root = env["tmp"] / "share"
    root.mkdir()
    (root / "a.txt").write_text("hello\n")
    (root / "b.txt").write_text("asha.rao@example.org\n")
    job = Job.model_validate({"version": 1, "name": "share",
                              "source": {"kind": "fs", "root": str(root)}})
    assert run(env, job).status == "completed"
    source_id = env["store"].source_id("share")
    before = coverage(env["store"], source_id)
    assert before["objects"]["listed"] == before["objects"]["complete"] == 2
    assert before["tables"]["listed"] == 0 and before["data_elements"] == {"listed": 0, "read": 0}
    (root / "a.txt").unlink()
    root.rename(env["tmp"] / "moved")  # the share is gone: the next listing fails
    assert run(env, job).status == "failed"
    after = coverage(env["store"], source_id)
    assert after["listing"] == {"latest_full_run": "failed", "finished": False, "connector": {}}
    assert after["objects"] == before["objects"]  # what the earlier read covered, still shown
    out = io.StringIO()
    write_html(env["store"], source_id, "share", out)
    assert "Listing</dt><dd>did not finish (failed)" in out.getvalue()
    assert "Objects read fully</dt><dd>2 of 2" in out.getvalue()


# gap T140: a source never scanned has no listing and nothing read.
def test_a_source_never_scanned_has_no_listing(env):
    source_id = env["store"].ensure_source("new", "fs")
    found = coverage(env["store"], source_id)
    assert found["listing"] == {"latest_full_run": None, "finished": False, "connector": {}}
    assert found["objects"]["listed"] == found["tables"]["listed"] == 0
