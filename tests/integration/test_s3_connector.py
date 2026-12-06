"""S3 connector (gap T11) against moto's in-process S3. Synthetic data only."""

import json
import secrets

import pytest

pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

import boto3  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

from pii_app.audit.keys import load_keyring  # noqa: E402
from pii_app.connectors.base import AssetReadError, SourceError  # noqa: E402
from pii_app.connectors.s3 import S3Connector  # noqa: E402
from pii_app.extract.core import MAX_BYTES  # noqa: E402
from pii_app.jobs.jobs import Job, RunnerConfig, run_job  # noqa: E402
from pii_app.pipeline import Pipeline  # noqa: E402
from pii_app.settings import Settings  # noqa: E402
from pii_app.store import store as store_mod  # noqa: E402
from pii_app.store.store import Store  # noqa: E402

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


@pytest.fixture
def s3(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="hr-docs")
        client.put_object(Bucket="hr-docs", Key="exports/staff.csv",
                          Body=b"name,email\nAsha,asha@example.com\n")
        client.put_object(Bucket="hr-docs", Key="exports/tool.exe", Body=b"MZ")
        client.put_object(Bucket="hr-docs", Key="exports/sub/", Body=b"")
        client.put_object(Bucket="hr-docs", Key="other/note.txt", Body=b"hello")
        yield client


@pytest.fixture
def env(tmp_path, s3):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    yield {"store": store, "keyring": load_keyring(str(ring)), "tmp": tmp_path, "s3": s3}
    store.close()


def job(**source):
    return Job.model_validate({"version": 1, "name": "hr", "full_rescan_every": 1000,
                               "source": {"kind": "s3", "bucket": "hr-docs", **source}})


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def test_lists_supported_objects_under_the_prefix(s3):
    connector = S3Connector("hr-docs", "exports/")
    refs = list(connector.list_assets())
    assert [r.locator for r in refs] == ["staff.csv"]
    assert connector.stats["skipped_unsupported"] == 1
    assert b"asha@example.com" in connector.read(refs[0])


def test_run_scans_objects_and_skips_unchanged_ones_by_etag(env):
    j = job(prefix="exports/")
    first = run(env, j)
    assert first.status == "completed" and first.summary["new_findings"] >= 1
    second = run(env, j)
    assert second.summary["assets"] == {"skipped_unchanged": 1}
    env["s3"].put_object(Bucket="hr-docs", Key="exports/staff.csv",
                         Body=b"name,email\nRavi,ravi@example.com\n")
    third = run(env, j)
    assert third.summary["assets"] == {"scanned": 1}


def test_missing_bucket_fails_the_run(env):
    outcome = run(env, Job.model_validate({"version": 1, "name": "x",
                                           "source": {"kind": "s3", "bucket": "nope-bucket"}}))
    assert (outcome.status, outcome.summary["error"]) == ("failed", "s3_bucket_missing")


def test_oversize_object_fails_without_download(s3):
    connector = S3Connector("hr-docs")
    ref = next(r for r in connector.list_assets() if r.locator == "other/note.txt")
    big = ref.__class__(ref.locator, ref.filename, ref.digest,
                        {**ref.metadata, "size_bytes": MAX_BYTES + 1})
    with pytest.raises(AssetReadError) as error:
        connector.read(big)
    assert error.value.code == "file_size_limit"


class DenyingClient:
    """Answers 403 for one object, as a bucket policy would."""

    def __init__(self, real):
        self.real = real

    def get_paginator(self, name):
        return self.real.get_paginator(name)

    def get_object(self, **kwargs):
        if kwargs["Key"].endswith("staff.csv"):
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
        return self.real.get_object(**kwargs)


def test_one_denied_object_makes_a_partial_run_not_zero_findings(env):
    connector = S3Connector("hr-docs", client=DenyingClient(env["s3"]))
    outcome = run_job(job(), store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                      settings=SETTINGS, config=CONFIG, connector=connector)
    assert outcome.status == "partial"
    assert outcome.summary["failures"] == {"permission_denied": 1}


def test_bad_credentials_file_is_a_fixed_code(env):
    secret = env["tmp"] / "creds.json"
    secret.write_text("not json")
    with pytest.raises(SourceError) as error:
        list(S3Connector("hr-docs", credentials_secret=str(secret)).list_assets())
    assert error.value.code == "s3_credentials_invalid"


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


def test_object_key_is_not_stored_in_asset_metadata(env):
    env["s3"].put_object(Bucket="hr-docs", Key="exports/asha@example.com.txt",
                         Body=b"hello asha@example.com")
    run(env, job(prefix="exports/"))
    source_id = env["store"].ensure_source("hr", "s3")
    stored = json.dumps([dict(a._mapping) for a in env["store"].assets_for_source(source_id)],
                        default=str)
    assert "asha@example.com" not in stored  # neither in the locator nor in metadata


def test_a_prefix_names_a_folder_so_keys_never_collide(s3):
    # Before: "data" + lstrip("/") turned "datareport.txt" and "data/report.txt"
    # into the same locator. A prefix is now a folder, with or without its slash,
    # and locators keep the shape they had ("report.txt").
    s3.put_object(Bucket="hr-docs", Key="datareport.txt", Body=b"a")
    s3.put_object(Bucket="hr-docs", Key="data/report.txt", Body=b"b")
    for prefix in ("data", "data/"):
        connector = S3Connector("hr-docs", prefix)
        refs = {r.locator: r for r in connector.list_assets()}
        assert set(refs) == {"report.txt"}
        assert connector.read(refs["report.txt"]) == b"b"


def test_missing_extra_is_a_source_failure_not_a_crash(monkeypatch):
    import builtins

    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.startswith(("boto3", "botocore")):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    with pytest.raises(SourceError) as error:
        list(S3Connector("hr-docs").list_assets())
    assert error.value.code == "s3_extra_missing"


# --- gap T116: objects past one read's limit, streamed through the encrypted spool ------------


def test_an_object_past_the_limit_is_streamed_through_the_spool_and_read_in_parts(
        env, tmp_path, monkeypatch):
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    env["s3"].put_object(Bucket="hr-docs", Key="exports/big.csv", Body=(
        "name,email\n" + "".join(f"Person {n},person{n}@example.com\n" for n in range(400))
    ).encode())
    outcome = run(env, job(prefix="exports/"))
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    source_id = env["store"].ensure_source("hr", "s3")
    asset = next(a for a in env["store"].assets_for_source(source_id)
                 if a.locator.endswith("big.csv"))
    meta = asset.asset_metadata
    assert asset.coverage == "full" and meta["read_streamed"] and meta["snapshot"] is True
    assert meta["read_in_parts"] > 3
    emails = {f.value_digest for f in env["store"].findings_for_source(source_id)
              if f.asset_id == asset.id and f.entity == "EMAIL"}
    assert len(emails) == 400 and list(spools.iterdir()) == []  # the spool is gone


def test_a_stream_reads_only_the_version_listed(s3):
    connector = S3Connector("hr-docs", "exports/")
    ref = next(r for r in connector.list_assets() if r.locator == "staff.csv")
    assert b"".join(connector.stream(ref)) == b"name,email\nAsha,asha@example.com\n"
    s3.put_object(Bucket="hr-docs", Key="exports/staff.csv",
                  Body=b"name,email\nRavi,ravi@example.com\n")
    with pytest.raises(AssetReadError) as error:  # replaced since listing: never mixed
        b"".join(connector.stream(ref))
    assert error.value.code == "asset_changed"
    s3.delete_object(Bucket="hr-docs", Key="exports/staff.csv")
    with pytest.raises(AssetReadError) as error:
        b"".join(connector.stream(ref))
    assert error.value.code in ("asset_vanished", "asset_changed")


def test_a_read_takes_only_the_version_listed(s3):  # gap T120: versioned_object
    connector = S3Connector("hr-docs", "exports/")
    ref = next(r for r in connector.list_assets() if r.locator == "staff.csv")
    assert connector.read(ref) == b"name,email\nAsha,asha@example.com\n"
    s3.put_object(Bucket="hr-docs", Key="exports/staff.csv",
                  Body=b"name,email\nRavi,ravi@example.com\n")
    with pytest.raises(AssetReadError) as error:  # replaced since listing: read next run
        connector.read(ref)
    assert error.value.code == "asset_changed"


def test_an_object_read_in_parts_keeps_the_date_it_records(env, tmp_path, monkeypatch):
    """gap T137 (infra T5): the doc_created clock of an object streamed through the spool: the
    creation date an XLSX records, read from the spooled copy before its text."""
    import io
    import tempfile
    from datetime import UTC, datetime

    import openpyxl

    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    book = openpyxl.Workbook()
    for n in range(400):
        book.active.append([f"Person {n}", f"person{n}@example.com"])
    book.properties.created = datetime(2010, 1, 1)
    body = io.BytesIO()
    book.save(body)
    env["s3"].put_object(Bucket="hr-docs", Key="exports/old.xlsx", Body=body.getvalue())
    rules = tmp_path / "doc-rules.yaml"
    rules.write_text("version: 1\nrules:\n  - name: docs-1y\n    keep_days: 365\n"
                     "    clock: doc_created\n")
    dated = Job.model_validate({"version": 1, "name": "hr", "full_rescan_every": 1000,
                                "retention_rules_ref": str(rules),
                                "source": {"kind": "s3", "bucket": "hr-docs", "prefix": "exports/"}})
    assert run(env, dated).status == "completed"
    source_id = env["store"].ensure_source("hr", "s3")
    asset = next(a for a in env["store"].assets_for_source(source_id)
                 if a.locator.endswith("old.xlsx"))
    meta = asset.asset_metadata
    assert meta["read_streamed"] and meta["read_in_parts"] > 1
    assert meta["created_ms"] == int(datetime(2010, 1, 1, tzinfo=UTC).timestamp() * 1000)
    assert {r["rule"]: r for r in meta["retention"]}["docs-1y"]["status"] == "exceeds"
    assert list(spools.iterdir()) == []
