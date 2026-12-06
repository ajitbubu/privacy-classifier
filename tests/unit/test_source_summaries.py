"""gap T131 (infra T10, R22; the user's choice: recompute when a run ends): each scheduled source's
figures (objects read, values by data type and tier, values by when first found) are kept when a
run of it ends and when a reviewer's mark changes them; the Overview, Sources, Data Inventory and
Reports read that one row. A run in progress changes them only when it ends. Counts only, never a
value or a locator. Invented values."""

import json

import sqlalchemy as sa
from test_element_review import people_table, review, view
from test_inventory import record, run, store  # noqa: F401  (fixture)
from test_overview import scheduled
from test_worker import env  # noqa: F401  (fixture)

from pii_app.store import store as store_mod


def kept(db):
    with db.engine.connect() as conn:
        return {r.source_id: r for r in conn.execute(sa.select(store_mod.source_summaries))}


def figures(db, name):
    return next(s for s in db.scheduled_sources() if s["name"] == name)


def test_a_runs_figures_are_kept_when_it_ends(env, tmp_path):  # noqa: F811
    db, _ = env
    source_id = scheduled(db, tmp_path)
    row = kept(db)[source_id]
    counted = db._count_sources(db.engine.connect(), [source_id])[source_id]
    assert (row.assets_scanned, row.findings, row.first_seen) == (
        counted["assets_scanned"], counted["findings"], counted["first_seen"])
    assert row.assets_scanned == 1 and sum(f["count"] for f in row.findings) > 0
    shown = figures(db, "share")
    assert shown["findings"] == row.findings and shown["figures_ms"] == row.computed_ms


def test_only_counts_are_kept(env, tmp_path):  # noqa: F811
    db, _ = env
    scheduled(db, tmp_path)
    text = json.dumps([[r.findings, r.first_seen] for r in kept(db).values()])
    assert "asha" not in text and "example.org" not in text and "a.txt" not in text


def test_a_run_in_progress_changes_the_figures_only_when_it_ends(env, tmp_path, monkeypatch):  # noqa: F811
    db, _ = env
    scheduled(db, tmp_path)
    before = figures(db, "share")
    (tmp_path / "share" / "b.txt").write_text("Call ravi.kumar@example.net or +1 415 555 0177\n")
    during = []
    real = db.finish_run

    def finishing(lease, *args, **kwargs):  # every object of the run committed, not yet ended
        during.append(figures(db, "share"))
        return real(lease, *args, **kwargs)

    monkeypatch.setattr(db, "finish_run", finishing)
    scheduled_again(db, tmp_path)
    assert during[0]["assets_scanned"] == before["assets_scanned"] == 1
    assert during[0]["findings"] == before["findings"]
    after = figures(db, "share")
    assert after["assets_scanned"] == 2
    assert sum(f["count"] for f in after["findings"]) > sum(f["count"] for f in before["findings"])


def scheduled_again(db, tmp_path):
    from test_overview import Job, Pipeline, RunnerConfig, Settings, load_keyring, run_job

    job = Job.model_validate({"version": 1, "name": "share",
                              "source": {"kind": "fs", "root": str(tmp_path / "share")}})
    run_job(job, store=db, keyring=load_keyring(str(tmp_path / "share-ring.json")),
            settings=Settings(provider="none", ocr=False), pipeline=Pipeline(),
            config=RunnerConfig(60, 120, 300))


def test_a_reviewers_mark_changes_the_figures_at_once(env, tmp_path):  # noqa: F811
    db, _ = env
    source_id = scheduled(db, tmp_path)
    total = sum(f["count"] for f in figures(db, "share")["findings"])
    with db.engine.connect() as conn:
        finding_id = conn.execute(
            sa.select(store_mod.findings.c.id).join(store_mod.assets)
            .where(store_mod.assets.c.source_id == source_id).limit(1)).scalar()
    db.suppress_finding(finding_id, "false_positive", "rev")
    assert sum(f["count"] for f in figures(db, "share")["findings"]) == total - 1
    db.lift_suppression(finding_id, "rev")
    assert sum(f["count"] for f in figures(db, "share")["findings"]) == total


def test_an_element_rejected_changes_the_figures_at_once(store):  # noqa: F811
    people_table(store)
    _, key = view(store)
    emails = {f["entity"]: f["count"] for f in figures(store, "db")["findings"]}.get("EMAIL")
    assert emails == 2
    review(store, key, "people/email", "EMAIL", "rejected", reason="test data")
    assert "EMAIL" not in {f["entity"] for f in figures(store, "db")["findings"]}
    review(store, key, "people/email", "EMAIL", "none")
    assert {f["entity"]: f["count"] for f in figures(store, "db")["findings"]}["EMAIL"] == 2


def test_a_source_with_no_figures_kept_is_counted_once_and_kept(env, tmp_path):  # noqa: F811
    db, _ = env
    source_id = scheduled(db, tmp_path)
    expected = figures(db, "share")["findings"]
    with db.engine.begin() as conn:  # a store from before migration 0044
        conn.execute(store_mod.source_summaries.delete())
    assert figures(db, "share")["findings"] == expected
    assert source_id in kept(db)
