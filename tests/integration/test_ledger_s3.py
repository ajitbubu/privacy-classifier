"""Reference comparison for S3, the other kind `ledger: true` is offered for (gap T134; infra T12,
R29, R30): a ledger run of a bucket, read by two workers, finds exactly what one plain run_job
finds on the same objects: objects, coverage, tiers and keyed values; an object past MAX_BYTES read
in parts; unsupported objects counted alike; the same baseline (versioned_object); unchanged
objects skipped by ETag on the next run and a changed one read again. moto's in-process S3 and
PostgreSQL (PII_TEST_POSTGRES_URL). Invented values only."""

import tempfile

import pytest
import sqlalchemy as sa
from test_ledger_runs import (  # noqa: F401
    CONFIG,
    KEYRING,
    SETTINGS,
    URL,
    drain,
    run_row,
    start,
    store,
    worker,
)

pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

import boto3  # noqa: E402

from pii_app.jobs.jobs import Job, run_job  # noqa: E402
from pii_app.pipeline import Pipeline  # noqa: E402
from pii_app.store import store as store_mod  # noqa: E402

pytestmark = pytest.mark.skipif(not URL, reason="PII_TEST_POSTGRES_URL not set")


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)  # big.csv is past it: read in parts
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="hr-docs")
        objects = {
            "exports/staff.csv": b"name,email\nAsha Rao,asha@example.com\n",
            "exports/notes.txt": b"Call Ravi on +1 415 555 0134 about SSN 123-45-6789\n",
            "exports/team/people.json": b'{"people": [{"email": "lena@example.org"}]}',
            "exports/empty.txt": b"nothing personal here\n",
            "exports/tool.exe": b"MZ",
            "exports/big.csv": ("name,email\n" + "".join(
                f"Person {n},person{n}@example.com\n" for n in range(400))).encode(),
        }
        for key, body in objects.items():
            client.put_object(Bucket="hr-docs", Key=key, Body=body)
        yield client
    assert list(spools.iterdir()) == []  # no spool left behind by either mode


def job(name):
    return Job.model_validate({"version": 1, "name": name, "full_rescan_every": 1000,
                               "source": {"kind": "s3", "bucket": "hr-docs",
                                          "prefix": "exports/"}})


def found(store, name):  # noqa: F811
    source_id = store.ensure_source(name, "s3")
    with store.engine.connect() as conn:
        objects = {(r.locator, r.coverage, r.tier, r.asset_digest) for r in conn.execute(
            sa.select(store_mod.assets).where(store_mod.assets.c.source_id == source_id))}
        values = {(r.locator, r.structural_path, r.entity, r.value_digest) for r in conn.execute(
            sa.select(store_mod.assets.c.locator, store_mod.findings.c.structural_path,
                      store_mod.findings.c.entity, store_mod.findings.c.value_digest)
            .join(store_mod.findings, store_mod.findings.c.asset_id == store_mod.assets.c.id)
            .where(store_mod.assets.c.source_id == source_id))}
    return objects, values


def plain(store, name="direct"):  # noqa: F811
    return run_job(job(name), store=store, pipeline=Pipeline(), keyring=KEYRING,
                   settings=SETTINGS, config=CONFIG)


def ledger_run(store, name="queued"):  # noqa: F811
    queued = start(store, job(name))
    drain(worker(store, "w1"), worker(store, "w2"))
    return run_row(store, queued.run_id)


def test_an_s3_ledger_run_finds_exactly_what_a_run_finds(store, bucket):  # noqa: F811
    direct = plain(store)
    run = ledger_run(store)
    assert run.status == direct.status == "completed"
    assert run.summary["assets"] == direct.summary["assets"]
    assert run.summary["failures"] == direct.summary["failures"] == {}
    # the listing's counters, kept by the run as run_job keeps them (tool.exe is not read)
    assert run.summary["connector"] == direct.summary["connector"] == {"skipped_unsupported": 1}
    objects, values = found(store, "queued")
    assert (objects, values) == found(store, "direct") and values
    assert any(locator.endswith("big.csv") for locator, *_ in objects)
    source_id = store.ensure_source("queued", "s3")
    big = next(a for a in store.assets_for_source(source_id) if a.locator.endswith("big.csv"))
    assert big.coverage == "full" and big.asset_metadata["read_in_parts"] > 3
    direct_row = run_row(store, direct.run_id)
    assert run.versions["baseline"]["consistency"] == "versioned_object"
    assert direct_row.versions["baseline"]["consistency"] == "versioned_object"
    assert run.versions["baseline"]["scope"] == direct_row.versions["baseline"]["scope"]


def test_the_next_runs_skip_unchanged_objects_alike_and_read_a_changed_one(
        store, bucket):  # noqa: F811
    plain(store)
    ledger_run(store)
    store.clock.now += 60_000
    bucket.put_object(Bucket="hr-docs", Key="exports/staff.csv",
                      Body=b"name,email\nAsha Rao,asha.rao@example.net\n")  # a new ETag
    direct = plain(store)
    run = ledger_run(store)
    assert run.summary["assets"] == direct.summary["assets"]
    assert direct.summary["assets"].get("scanned") == 1  # only the changed object read
    assert found(store, "queued") == found(store, "direct")
