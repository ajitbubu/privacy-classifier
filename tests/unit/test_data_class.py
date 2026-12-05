"""A source's data class (gap T112; the scale plan's S2): hot, warm (the default), cold or archive,
on job files and saved sources. Sources due at once are read hot first, then warm, then cold;
within a class, the higher risk tier earlier reads found first; then the most overdue. A Scan Now
comes before all of them, and an archive source is read only when someone asks. Invented names
only."""

import typing
import uuid

import pytest
from test_folder_sources import (  # noqa: F401  (fixtures and helpers)
    _client,
    as_,
    share,
)
from test_worker import env  # noqa: F401  (fixture)

from pii_app.jobs.jobs import TIER_ORDER, Job, JobConfigError, load_job
from pii_app.jobs.scheduler import Scheduler
from pii_app.store import store as store_mod
from pii_app.store.store import DATA_CLASSES, RISK_ORDER, Store, admission_key

MINUTE = 60_000


def job(name, data_class=None, root="/srv/share", interval=15):
    raw = {"version": 1, "name": name, "interval_minutes": interval,
           "source": {"kind": "fs", "root": root}}
    if data_class is not None:
        raw["data_class"] = data_class
    return Job.model_validate(raw)


def test_a_job_file_without_a_data_class_is_warm_and_loads_as_before():
    loaded = load_job("deploy/jobs/job.example.yaml")
    assert loaded.data_class == "warm"
    assert job("share").data_class == "warm"
    assert job("logs", "hot").data_class == "hot"


def test_an_unknown_data_class_is_refused_by_field(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("version: 1\nname: bad\ndata_class: lukewarm\n"
                    "source: {kind: fs, root: /srv/share}\n")
    with pytest.raises(JobConfigError) as error:
        load_job(str(path))
    assert (error.value.code, error.value.fields) == ("job_invalid", ["data_class"])


def test_the_classes_and_tiers_are_the_same_everywhere():
    assert typing.get_args(Job.model_fields["data_class"].annotation) == DATA_CLASSES
    assert RISK_ORDER == TIER_ORDER


def test_admission_order_is_class_then_tier_then_overdue():
    keys = {
        "cold-restricted": admission_key("cold", "RESTRICTED", 0, "a"),
        "warm-unread": admission_key(None, None, 0, "b"),
        "warm-confidential-late": admission_key("warm", "CONFIDENTIAL", 50, "c"),
        "warm-confidential-early": admission_key("warm", "CONFIDENTIAL", 10, "d"),
        "warm-restricted": admission_key("warm", "RESTRICTED", 90, "e"),
        "hot-undetermined": admission_key("hot", "UNDETERMINED", 99, "f"),
    }
    assert sorted(keys, key=keys.__getitem__) == [
        "hot-undetermined", "warm-restricted", "warm-confidential-early",
        "warm-confidential-late", "warm-unread", "cold-restricted"]


@pytest.fixture
def store(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    now = [1_000 * MINUTE]
    opened = Store(url, clock=lambda: now[0])
    opened.now = now
    yield opened
    opened.close()


def holds(store, name, tier, kind="fs"):
    """An object an earlier read of the source recorded, at this risk tier."""
    source_id = store.ensure_source(name, kind)
    with store.engine.begin() as conn:
        conn.execute(store_mod.assets.insert().values(
            id=str(uuid.uuid4()), source_id=source_id, locator=f"obj-{uuid.uuid4()}",
            coverage="full", tier=tier, asset_metadata={}, last_seen_run_id="r"))


def scheduler_for(store, jobs):
    calls = []

    def run_one(job, started_by=None):
        calls.append(job.name)

    return Scheduler(jobs, store, run_one), calls


def test_serve_reads_due_jobs_hot_first_then_by_tier_then_overdue(store):
    holds(store, "w-restricted", "RESTRICTED")
    holds(store, "w-restricted", "UNDETERMINED")
    holds(store, "w-confidential", "CONFIDENTIAL")
    holds(store, "c-restricted", "RESTRICTED")
    jobs = [job("c-restricted", "cold"), job("w-unread"), job("w-confidential"),
            job("w-restricted", "warm"), job("h-unread", "hot"), job("w-unread-older")]
    scheduler, calls = scheduler_for(store, jobs)
    scheduler.attempted_ms.update({  # the older attempt is the more overdue
        "w-unread": store.now[0] - 20 * MINUTE, "w-unread-older": store.now[0] - 60 * MINUTE})
    assert scheduler.run_pending() == 6
    assert calls == ["h-unread", "w-restricted", "w-confidential", "w-unread-older", "w-unread",
                     "c-restricted"]


def test_an_archive_job_runs_only_when_asked_and_a_scan_now_goes_first(store):
    scheduler, calls = scheduler_for(store, [job("vault", "archive"), job("logs", "hot")])
    assert scheduler.run_pending() == 1 and calls == ["logs"]
    store.now[0] += 365 * 24 * 60 * MINUTE
    calls.clear()
    assert scheduler.run_pending() == 1 and calls == ["logs"]  # a year on: still never due
    assert store.request_job_scan("vault", "alex")
    calls.clear()
    assert scheduler.run_pending() == 1 and calls == ["vault"]  # asked for: read, first
    store.now[0] += 15 * MINUTE
    store.request_job_scan("vault", "alex")
    calls.clear()
    assert scheduler.run_pending() == 2 and calls == ["vault", "logs"]  # before a hot due one


def add_saved(store, name, root, data_class=None):
    store.add_saved_source(name, "fs", 15, "alex", False, root=str(root))
    if data_class is not None:
        assert store.set_data_class(name, data_class, "alex")


def claims(store):
    names = []
    while (claimed := store.claim_folder_scan()) is not None:
        names.append(claimed["name"])
    return names


def test_the_worker_claims_due_saved_sources_in_the_same_order(env, share):  # noqa: F811
    store, _ = env
    for name, data_class in (("a-cold", "cold"), ("b-warm", None), ("c-hot", "hot"),
                             ("d-warm-restricted", "warm"), ("e-vault", "archive")):
        add_saved(store, name, share, data_class)
    holds(store, "d-warm-restricted", "RESTRICTED")
    holds(store, "a-cold", "RESTRICTED")
    later = store.clock() + 16 * MINUTE
    store.clock = lambda: later
    assert claims(store) == ["c-hot", "d-warm-restricted", "b-warm", "a-cold"]
    assert store.request_folder_scan("e-vault", "alex")
    assert claims(store) == ["e-vault"]  # an archive source only when asked


def test_a_saved_source_is_warm_until_set_and_a_change_is_recorded(env, share):  # noqa: F811
    store, _ = env
    add_saved(store, "share", share)
    assert store.saved_source("share")["data_class"] is None  # read as warm
    with pytest.raises(ValueError):
        store.set_data_class("share", "lukewarm", "alex")
    assert not store.set_data_class("nope", "cold", "alex")
    assert store.set_data_class("share", "cold", "alex")
    event = store.source_events("share")[0]
    assert (event["action"], event["outcome"], event["actor"]) == ("data_class_changed", "cold",
                                                                  "alex")


def test_the_api_sets_a_saved_sources_data_class(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        body = {"name": "share", "kind": "fs", "settings": {"root": str(share)},
                "interval_minutes": 60}
        assert client.post("/v1/saved-sources", json=body, headers=as_("admin")).status_code == 201
        listed = client.get("/v1/saved-sources", headers=as_("admin")).json()
        assert [s["data_class"] for s in listed["saved_sources"]] == ["warm"]
        url = "/v1/saved-sources/share/data-class"
        answer = client.put(url, json={"data_class": "archive"}, headers=as_("admin"))
        assert answer.status_code == 200
        assert answer.json() == {"data_class": "archive", "next_scan_ms": None}
        cold = client.put(url, json={"data_class": "cold"}, headers=as_("admin")).json()
        assert cold["data_class"] == "cold" and cold["next_scan_ms"] is not None
        assert client.put(url, json={"data_class": "lukewarm"},
                          headers=as_("admin")).status_code == 422
        assert client.put(url, json={"data_class": "hot"},
                          headers=as_("reviewer")).status_code == 403
        assert client.put("/v1/saved-sources/nope/data-class", json={"data_class": "hot"},
                          headers=as_("admin")).status_code == 404
