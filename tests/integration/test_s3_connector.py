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
