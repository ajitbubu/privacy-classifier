"""A MongoDB collection too large for one read, read in _id ranges (gap T115; the scale plan's
S5b): parts of at most MAX_BYTES of JSON lines in _id order, each committed on its own, the
collection reading:k/n until the last part. A collection of mixed _id types, or with one document
past the limit, is refused as before. Runs against a disposable server named by
PII_TEST_MONGODB_URL (see test_mongodb_connector.py); each test uses a database of its own and
drops it. Invented values only."""

import json
import os
import secrets
import tracemalloc
import uuid

import pytest

pymongo = pytest.importorskip("pymongo")
from bson import ObjectId  # noqa: E402

import pii_app.connectors.mongodb as mongo_mod  # noqa: E402
from pii_app.audit.keys import load_keyring  # noqa: E402
from pii_app.jobs.diff import finding_status  # noqa: E402
from pii_app.jobs.jobs import Job, RunnerConfig, run_job  # noqa: E402
from pii_app.pipeline import Pipeline  # noqa: E402
from pii_app.settings import Settings  # noqa: E402
from pii_app.store import store as store_mod  # noqa: E402
from pii_app.store.store import Store  # noqa: E402

ADMIN_URL = os.getenv("PII_TEST_MONGODB_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="PII_TEST_MONGODB_URL not set")
SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


@pytest.fixture
def env(tmp_path):
    admin = pymongo.MongoClient(ADMIN_URL, serverSelectionTimeoutMS=5000)
    name = f"pii_{uuid.uuid4().hex[:8]}"
    secret = tmp_path / "mongo.url"
    secret.write_text(ADMIN_URL or "")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    yield {"db": admin[name], "name": name, "secret": str(secret), "store": store,
           "keyring": load_keyring(str(ring))}
    store.close()
    admin.drop_database(name)
    admin.close()


def people(db, count=300):
    db.people.insert_many([
        {"_id": ObjectId(), "name": f"Person {n}", "contact": {"email": f"person{n}@example.com"},
         "note": "SSN 123-45-6789" if n % 9 == 0 else "none"} for n in range(count)])


def job(env, name=None):
    return Job.model_validate({"version": 1, "name": name or f"m{uuid.uuid4().hex[:6]}", "source": {
        "kind": "mongodb", "url_secret": env["secret"], "databases": [env["name"]],
        "mode": "full"}})


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def held(env, j, collection="people"):
    source_id = env["store"].ensure_source(j.name, "mongodb")
    asset = next(a for a in env["store"].assets_for_source(source_id)
                 if a.locator.endswith(f".{collection}"))
    rows = [f for f in env["store"].findings_for_source(source_id) if f.asset_id == asset.id]
    return asset, rows


def test_a_collection_over_the_cap_is_read_in_parts_and_finds_what_one_read_finds(env, monkeypatch):
    people(env["db"])
    whole = job(env)
    assert run(env, whole).status == "completed"
    monkeypatch.setattr(mongo_mod, "MAX_BYTES", 4_000)  # about 40 documents a part
    parted = job(env)
    outcome = run(env, parted)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    one, found_once = held(env, whole)
    parts, found_in_parts = held(env, parted)
    key = lambda rows: {(f.structural_path, f.entity, f.value_digest) for f in rows}  # noqa: E731
    assert key(found_in_parts) == key(found_once) and found_once
    assert (parts.coverage, parts.tier) == (one.coverage, one.tier) == ("full", parts.tier)
    meta = parts.asset_metadata
    assert meta["documents_read"] == 300 and meta["snapshot"] is False
    assert meta["read_in_parts"] > 5
    assert outcome.summary["new_findings"] == len(key(found_in_parts))


def test_while_parts_remain_findings_are_unverified_and_the_last_retires(env, monkeypatch):
    people(env["db"])
    monkeypatch.setattr(mongo_mod, "MAX_BYTES", 4_000)
    j = job(env)
    run(env, j)
    seen = []
    real = Store.record_asset

    def watch(self, lease, asset, stored, *args, **kwargs):
        result = real(self, lease, asset, stored, *args, **kwargs)
        if asset.coverage.startswith("reading:"):
            current, rows = held(env, j)
            seen.append({finding_status(f, current, set()) for f in rows})
        return result

    monkeypatch.setattr(Store, "record_asset", watch)
    env["db"].people.update_many({"name": {"$in": [f"Person {n}" for n in range(50)]}},
                                 {"$set": {"contact.email": "none"}})
    run(env, j)
    assert seen and all(statuses == {"unverified"} for statuses in seen)
    asset, rows = held(env, j)
    emails = [finding_status(f, asset, set()) for f in rows if f.entity == "EMAIL"]
    assert emails.count("not_detected") == 50 and emails.count("current") == 250


def test_mixed_id_types_or_one_document_past_the_cap_are_refused(env, monkeypatch):
    env["db"].people.insert_many([{"_id": n, "email": f"p{n}@example.com"} for n in range(50)]
                                 + [{"_id": f"s{n}", "email": f"s{n}@example.com"}
                                    for n in range(50)])
    env["db"].big.insert_one({"_id": 1, "blob": "x" * 5_000})
    monkeypatch.setattr(mongo_mod, "MAX_BYTES", 2_000)
    outcome = run(env, job(env))
    assert outcome.summary["failures"] == {"collection_too_large": 2}


def test_numbers_of_several_types_are_one_range(env, monkeypatch):
    from bson import Decimal128, Int64

    env["db"].people.insert_many(
        [{"_id": n, "email": f"p{n}@example.com"} for n in range(0, 60, 3)]
        + [{"_id": Int64(n), "email": f"p{n}@example.com"} for n in range(1, 60, 3)]
        + [{"_id": n + 0.5, "email": f"p{n}@example.com"} for n in range(2, 60, 3)]
        + [{"_id": Decimal128("100.25"), "email": "dec@example.com"}])
    monkeypatch.setattr(mongo_mod, "MAX_BYTES", 300)
    j = job(env)
    outcome = run(env, j)
    assert outcome.summary["failures"] == {}
    asset, rows = held(env, j)
    assert asset.coverage == "full" and asset.asset_metadata["documents_read"] == 61
    assert len({f.value_digest for f in rows if f.entity == "EMAIL"}) == 61


def test_a_collection_past_ten_mib_is_read_in_bounded_memory(env):
    """The S5b proof with the real limits (about 90 s). Measured 2026-12-05: parts of 1 MiB peak at
    108 MB for 10,000 and for 20,000 documents; one 10 MiB part, 1,046 MB."""
    for start in range(0, 60_000, 10_000):  # about 12 MB of JSON lines: past one read's 10 MiB
        env["db"].people.insert_many([
            {"name": f"Person {n}", "contact": {"email": f"person{n}@example.com"},
             "address": {"street": f"{n} Long Example Road", "city": "Springfield"},
             "note": "x" * 60} for n in range(start, start + 10_000)])
    j = job(env)
    tracemalloc.start()
    try:
        outcome = run(env, j)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    asset, _ = held(env, j)
    assert asset.coverage == "full" and asset.asset_metadata["documents_read"] == 60_000
    assert asset.asset_metadata["read_in_parts"] >= 10  # 1 MiB parts
    assert peak < 250_000_000, peak  # a part at a time, never the whole collection
