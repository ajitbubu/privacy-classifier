"""Data Inventory (web W62): what the store counts for each source and object. A finding stands
when its asset is in the latest listing and it is current or its asset's latest read was
incomplete (jobs/diff.finding_status: unverified); the SQL that counts them must agree with that
function for every kind of coverage. Invented values only."""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from test_store import Clock, finding, start

from pii_app.jobs.diff import finding_status
from pii_app.store import store as store_mod
from pii_app.store.store import AssetRecord, Store

COVERAGES = ["full", "partial:binary_columns_skipped", "sampled:10/100", "sampled:10/~1000",
             "metadata_only", "failed:read_error", "partial:members_skipped"]


@pytest.fixture
def store(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    return Store(url, clock=Clock())


def record(locator="hr.csv", coverage="full", metadata=None):
    return AssetRecord(locator=locator, asset_digest=f"sz:{coverage}", scan_config_hash="c",
                       coverage=coverage, tier="CONFIDENTIAL", metadata=metadata or {})


def run(store, source_id, assets):
    """One completed run reading each (record, findings) pair, a tick after the last."""
    store.clock.now += 1_000
    _, lease = start(store, source_id)
    for rec, found in assets:
        store.record_asset(lease, rec, found)
    store.finish_run(lease, "completed", {})


def standing(store, **kw):
    return sum(r["count"] for r in store.inventory_finding_counts(**kw))


@pytest.mark.parametrize("coverage", COVERAGES)
def test_sql_counts_agree_with_finding_status(store, coverage):
    source = store.ensure_source("db", "sql")
    run(store, source, [(record(), [finding("d1"), finding("d2")])])
    run(store, source, [(record(coverage=coverage), [finding("d1")])])  # d2 not seen again
    with store.engine.connect() as conn:
        asset = conn.execute(sa.select(store_mod.assets)).one()
        rows = conn.execute(sa.select(store_mod.findings)).all()
    by_status = [finding_status(row, asset, set()) for row in rows]
    assert standing(store) == sum(s in ("current", "unverified") for s in by_status)


def test_current_suppressed_and_per_asset_flags(store):
    source = store.ensure_source("share", "fs")
    run(store, source, [(record("a.csv"), [finding("d1"), finding("d2")]),
                        (record("b.csv"), [finding("d3")])])
    first = store.inventory_finding_counts()[0]
    assert set(first) >= {"source_id", "entity", "internal_label", "current", "suppressed", "count"}
    with store.engine.connect() as conn:
        d1 = conn.execute(sa.select(store_mod.findings.c.id)
                          .where(store_mod.findings.c.value_digest == "d1")).scalar_one()
    store.suppress_finding(d1, "test data", "asha")
    rows = store.inventory_finding_counts(source, by_asset=True)
    assert {r["asset_id"] for r in rows} and sum(r["count"] for r in rows if r["suppressed"]) == 1
    assert all(r["current"] for r in rows)


def test_an_asset_the_latest_listing_drops_is_left_out(store):
    source = store.ensure_source("share", "fs")
    run(store, source, [(record("old.csv"), [finding("d1")]), (record("kept.csv"), [finding("d2")])])
    run(store, source, [(record("kept.csv"), [finding("d2")])])  # old.csv deleted since
    assert standing(store) == 1
    assert [a["locator"] for a in store.inventory_assets(source)] == ["kept.csv"]


def test_a_complete_read_drops_what_it_no_longer_finds(store):
    source = store.ensure_source("db", "sql")
    run(store, source, [(record(coverage="sampled:10/100"), [finding("d1"), finding("d2")])])
    run(store, source, [(record(coverage="sampled:10/100"), [finding("d3")])])
    assert standing(store) == 3  # a sample proves nothing about d1 and d2: unverified
    run(store, source, [(record(coverage="full"), [finding("d3")])])
    assert standing(store) == 1  # read in full: d1 and d2 are not detected


def test_coverage_classes_and_read_times(store):
    source = store.ensure_source("db", "sql")
    run(store, source, [(record(f"t{i}", c), []) for i, c in enumerate(COVERAGES)])
    classes = {r["coverage_class"]: r["count"] for r in store.inventory_coverage()}
    assert classes == {"complete": 2, "sampled": 2, "metadata_only": 1, "failed": 1, "partial": 1}
    assets = store.inventory_assets(source)
    assert len(assets) == len(COVERAGES) and all(a["read_ms"] for a in assets)


def test_name_candidates_come_only_from_metadata_only_assets(store):
    source = store.ensure_source("db", "sql")
    candidates = {"name_based_candidates": [{"column": "c1", "entity": "EMAIL"},
                                            {"column": "c2", "entity": "EMAIL"},
                                            {"column": "c3", "entity": "PHONE"}]}
    run(store, source, [(record("people", "metadata_only", candidates), []),
                        (record("orders", "full", candidates), [])])
    found = store.inventory_name_candidates()
    assert sorted(r["entity"] for r in found) == ["EMAIL", "PHONE"]
    assert {r["source_id"] for r in found} == {source}


def test_upload_sources_are_never_counted(store):
    scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
    upload = store.ensure_source(f"upload:{scan_id}", "upload")
    run(store, upload, [(record(), [finding("d1")])])
    assert store.inventory_finding_counts() == [] and store.inventory_coverage() == []


def test_finding_status_reads_the_shared_tuple():
    asset = SimpleNamespace(id="a", coverage="partial:binary_columns_skipped", last_scanned_run_id="r")
    row = SimpleNamespace(last_seen_run_id="r")
    assert finding_status(row, asset, set()) == "current"
    # gap T144: a log with every whole line read, the line still being written left for later
    assert store_mod.COMPLETE_COVERAGES == ("full", "partial:binary_columns_skipped",
                                            "partial:log_line_incomplete")


# --- the inventory module (web W62) ------------------------------------------------------

import json  # noqa: E402

from pii_app.api import inventory as inv  # noqa: E402
from pii_app.audit.keys import load_keyring  # noqa: E402
from pii_app.connectors.base import mask_locator  # noqa: E402
from pii_app.extract.core import ALLOWED  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_caches():
    inv.clear_caches()
    yield
    inv.clear_caches()


def labelled(digest, label="CONFIDENTIAL", entity="EMAIL"):
    item = finding(digest)
    return item.model_copy(update={"internal_label": label, "entity": entity})


def systems(store, **filters):
    return {r["name"]: r for r in inv.inventory(store, inv.Filters(**filters))["systems"]}


def test_every_extension_extraction_reads_has_a_shape():
    assert sorted(ext for ext in ALLOWED if ext not in inv.SHAPES) == []


@pytest.mark.parametrize("locator, metadata, kind, expected", [
    ("hr.people", {"kind": "table"}, "sql", ("table", "structured")),
    ("crm.contacts", {"kind": "collection"}, "mongodb", ("collection", "semi_structured")),
    ("CUST.DAT", {"copybook": 0}, "fs", ("record_file", "structured")),
    ("[EMAIL#ab12cd34]/AAMk1", {}, "m365mail", ("message", "semi_structured")),
    ("in/[EMAIL#ab12cd34].PDF", {}, "fs", ("file", "unstructured")),  # masked name, upper case
    ("dump.zip", {}, "s3", ("file", "mixed")),
    ("notes.eml", {}, "fs", ("message", "semi_structured")),
    ("Files/069/report", {"kind": "file"}, "salesforce", ("file", "unknown")),
])
def test_derivation_order(locator, metadata, kind, expected):
    assert inv.derive(locator, metadata, kind) == expected


def test_risk_count_and_types_follow_what_still_stands(store):
    source = store.ensure_source("db", "sql")
    run(store, source, [(record("people", "sampled:10/100"),
                         [labelled("d1", "RESTRICTED", "US_SSN"), labelled("d2")])])
    run(store, source, [(record("people", "sampled:10/100"), [labelled("d3")])])
    row = systems(store)["db"]
    assert row["risk"] == "RESTRICTED"  # a sample can't erase an earlier finding
    assert row["needs_action"] == 1  # only the latest sample's current finding
    by_entity = {t["entity"]: t for t in row["types"]}
    assert by_entity["US_SSN"]["unverified"] and not by_entity["EMAIL"]["unverified"]
    assert row["coverage"]["worst"] == "sampled" and not row["coverage"]["not_fully_read"]
    with store.engine.connect() as conn:
        ids = conn.execute(sa.select(store_mod.findings.c.id)).scalars().all()
    for finding_id in ids:
        store.suppress_finding(finding_id, "test data", "asha")
    row = systems(store)["db"]
    assert (row["risk"], row["needs_action"], row["types"]) == ("none_found", 0, [])


def test_a_metadata_only_table_reads_column_names_only(store):
    source = store.ensure_source("db", "sql")
    candidates = {"name_based_candidates": [{"column": "c1", "entity": "EMAIL"}]}
    run(store, source, [(record("people", "metadata_only", candidates), [])])
    row = systems(store)["db"]
    assert row["risk"] == "column_names_only"
    assert row["types"] == [{"entity": "EMAIL", "name": row["types"][0]["name"],
                             "category": "pi", "count": 0,  # a column name is never a finding
                             "unverified": False, "from_column_names": True}]
    assert row["coverage"]["not_fully_read"] and row["regulations"] == []
    view = inv.inventory(store, inv.Filters())
    assert view["counts"]["not_fully_read"] == 1


def test_filters_counts_groups_and_order(store):
    hr = store.ensure_source("hr", "sql")
    share = store.ensure_source("share", "fs")
    run(store, hr, [(record("people", metadata={"kind": "table"}), [labelled("d1", "RESTRICTED", "US_SSN")])])
    run(store, share, [(record("a.csv"), [labelled("d2")]), (record("b.pdf", "failed:read_error"), [])])
    store.add_folder_source("finance", "/tmp/finance", None, "admin", scan_now=False)
    view = inv.inventory(store, inv.Filters())
    assert [s["name"] for s in view["systems"]] == ["hr", "share", "finance"]
    assert view["counts"] == {"systems": 3, "high_risk": 1, "not_fully_read": 1}
    assert view["systems"][2]["state"] == "not_scanned_yet" and view["systems"][2]["risk"] is None
    either = inv.inventory(store, inv.Filters(types=["EMAIL", "US_SSN"]))
    assert [s["name"] for s in either["systems"]] == ["hr", "share"]  # any of them
    toggled = inv.inventory(store, inv.Filters(high_risk=True))
    assert [s["name"] for s in toggled["systems"]] == ["hr"] and toggled["counts"]["systems"] == 3
    shaped = inv.inventory(store, inv.Filters(), group="shape")
    items = {g["id"]: g["systems"] for g in shaped["groups"]["items"]}
    assert shaped["groups"]["overlap"] and items["structured"] == ["hr", "share"]
    assert items["unstructured"] == ["share"]  # a system can count under several
    kinds = inv.inventory(store, inv.Filters(), group="kind")["groups"]
    assert not kinds["overlap"]
    assert view["range"]["newest_ms"] >= view["range"]["oldest_ms"]


def test_a_deleted_saved_source_is_no_longer_scanned(store):
    store.add_folder_source("old", "/tmp/old", None, "admin", scan_now=False)
    run(store, store.ensure_source("old", "fs"), [(record("a.csv"), [labelled("d1")])])
    store.delete_folder_source("old", "admin")
    row = systems(store)["old"]
    assert row["state"] == "no_longer_scanned" and row["deleted_ms"] and row["needs_action"] == 1


def test_mailboxes_roll_up_worst_first(store, tmp_path):
    ring_file = tmp_path / "ring.json"
    ring_file.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    ring = load_keyring(str(ring_file))
    box = mask_locator("hr@example.com/AAMk1", ring.fingerprint).split("/", 1)[0]
    assert box == f"[EMAIL#{ring.fingerprint('EMAIL', 'hr@example.com').digest[:8]}]"
    store.add_saved_source("mail", "m365mail", None, "admin", False,
                           settings={"mailboxes": ["hr@example.com"]})
    source = store.ensure_source("mail", "m365mail")
    run(store, source, [(record(f"{box}/m1"), [labelled("d1")]),
                        (record(f"{box}/m2", "failed:read_error"), []),
                        (record(f"{box}/m3"), [])])
    view = inv.system_objects(store, "mail", inv.Filters())
    [mailbox] = view["objects"]
    assert (mailbox["name"], mailbox["object_type"], mailbox["messages"]) == (box, "mailbox", 3)
    assert mailbox["coverage"]["worst"] == "failed" and mailbox["coverage"]["counts"]["failed"] == 1
    assert mailbox["risk"] == "CONFIDENTIAL" and mailbox["needs_action"] == 1
    admin = inv.system_objects(store, "mail", inv.Filters(), is_admin=True, keyring=ring)
    assert admin["objects"][0]["name"] == "hr@example.com"  # read time only; never stored


def test_objects_page_worst_first_and_counts_are_live(store):
    source = store.ensure_source("share", "fs")
    run(store, source, [(record("a.txt"), []), (record("b.csv"), [labelled("d1")]),
                        (record("c.csv"), [labelled("d2", "RESTRICTED", "US_SSN")])])
    view = inv.system_objects(store, "share", inv.Filters())
    assert [o["name"] for o in view["objects"]] == ["c.csv", "b.csv", "a.txt"]
    assert view["objects"][2]["risk"] == "none_found" and view["total"] == 3
    with store.engine.connect() as conn:
        d2 = conn.execute(sa.select(store_mod.findings.c.id)
                          .where(store_mod.findings.c.value_digest == "d2")).scalar_one()
    store.suppress_finding(d2, "test data", "asha")  # no new run: still shows at once
    again = inv.system_objects(store, "share", inv.Filters())
    assert [o["name"] for o in again["objects"]][-1] in ("a.txt", "c.csv")
    assert next(o for o in again["objects"] if o["name"] == "c.csv")["risk"] == "none_found"
    grouped = inv.system_objects(store, "share", inv.Filters(), group="shape", in_group="structured")
    assert {o["name"] for o in grouped["objects"]} == {"b.csv", "c.csv"}
    assert inv.system_objects(store, "nobody", inv.Filters()) is None


def test_sap_operator_details_are_whitelisted_and_value_free():
    details = inv._sap_read({
        "sap_scan_plan": {"product": "s4hana_odata_v2", "contract_version": "3",
                          "mode": "full", "bounded": True,
                          "resumable": True, "resume_key_required": True,
                          "consistent_snapshot": False,
                          "partitioning": "none", "resume_strategy": "odata_cursor",
                          "token": "do-not-expose"},
        "odata_checkpoint": "encrypted-provider-token-must-not-escape",
        "consistency": "best_effort", "record_identity_available": True,
        "stable_key_ordering": True,
        "records_without_identity": 3, "primary_key_value": "private-sap-key",
        "password": "private-secret",
    })
    assert details == {
        "product": "s4hana_odata_v2", "contract_version": "3", "mode": "full", "bounded": True,
        "resumable": True, "resume_key_required": True, "consistent_snapshot": False,
        "partitioning": "none", "checkpoint_available": True,
        "resume_strategy": "odata_cursor", "consistency": "best_effort",
        "record_identity_available": True, "stable_key_ordering": True,
        "records_without_identity": 3,
    }
    assert all(secret not in repr(details) for secret in (
        "private-sap-key", "private-secret", "encrypted-provider-token-must-not-escape"))


def test_sap_read_details_are_available_in_the_inventory_api(store):
    source = store.ensure_source("s4", "s4hana")
    run(store, source, [(record("A_BusinessPartner", "partial:odata_no_snapshot", {
        "sap_scan_plan": {"product": "s4hana_odata_v2", "contract_version": "3", "mode": "full",
                          "resumable": True, "resume_key_required": True,
                          "consistent_snapshot": False, "partitioning": "none",
                          "resume_strategy": "odata_cursor"},
        "consistency": "best_effort", "record_identity_available": True,
        "records_without_identity": 1,
    }), [])])
    view = inv.system_objects(store, "s4", inv.Filters())
    assert view is not None
    assert view["objects"][0]["sap_read"] == {
        "product": "s4hana_odata_v2", "contract_version": "3", "mode": "full", "resumable": True,
        "resume_key_required": True, "checkpoint_available": False,
        "consistent_snapshot": False,
        "partitioning": "none", "resume_strategy": "odata_cursor",
        "consistency": "best_effort", "record_identity_available": True,
        "records_without_identity": 1,
    }
    page = inv.all_objects(store)
    assert page["objects"][0]["sap_read"] == view["objects"][0]["sap_read"]


def test_a_new_finished_run_replaces_the_caches(store):
    source = store.ensure_source("share", "fs")
    run(store, source, [(record("a.csv"), [])])
    assert [o["name"] for o in inv.system_objects(store, "share", inv.Filters())["objects"]] == ["a.csv"]
    assert inv.summary_of(store, source, "fs", store.latest_finished_runs()[source])["shape"] == {"structured": 1}
    run(store, source, [(record("a.csv"), []), (record("b.pdf"), [])])
    names = [o["name"] for o in inv.system_objects(store, "share", inv.Filters())["objects"]]
    assert sorted(names) == ["a.csv", "b.pdf"]
    summary = inv.summary_of(store, source, "fs", store.latest_finished_runs()[source])
    assert summary["shape"] == {"structured": 1, "unstructured": 1}
    other = store.ensure_source("other", "fs")
    run(store, other, [(record("z.json"), [])])
    assert inv.summary_of(store, other, "fs", store.latest_finished_runs()[other])["shape"] == {"semi_structured": 1}


# --- the Detection page's totals (web W65) -------------------------------------------------

def _estate_store(store):
    hr = store.ensure_source("hr", "sql")
    run(store, hr, [(record("people", metadata={"kind": "table"}),
                     [labelled("d1", "RESTRICTED", "US_SSN")])])
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("a.csv"), [labelled("d2")]), (record("b.pdf", "failed:read_error"), [])])
    crm = store.ensure_source("crm", "sql")
    names = {"name_based_candidates": [{"column": "c1", "entity": "EMAIL"}]}
    run(store, crm, [(record("contacts", "metadata_only", names), [])])
    store.add_folder_source("finance", "/tmp/finance", None, "admin", scan_now=False)
    store.add_folder_source("old", "/tmp/old", None, "admin", scan_now=False)
    run(store, store.ensure_source("old", "fs"), [(record("x.csv"), [labelled("d9", "RESTRICTED", "US_SSN")])])
    store.delete_folder_source("old", "admin")


def test_estate_counts_scanned_systems_only(store):
    _estate_store(store)
    view = inv.inventory(store, inv.Filters())
    estate = view["estate"]
    assert estate["systems_scanned"] == 3  # not finance (never run) nor old (deleted)
    assert estate["high_risk"] == 1 and estate["not_fully_read"] == 2  # share's failed file, crm
    assert estate["objects"] == 4
    assert estate["coverage"] == {"failed": 1, "partial": 0, "metadata_only": 1, "sampled": 0,
                                  "complete": 2}
    scanned = [s for s in view["systems"] if s["state"] == "scanned"]
    summed = {c: sum(s["coverage"]["counts"][c] for s in scanned) for c in inv.COVERAGE_ORDER}
    assert estate["coverage"] == summed  # the same counting as each system's coverage cell
    types = {t["entity"]: t for t in estate["types"]}
    assert (types["EMAIL"]["systems"], types["EMAIL"]["column_name_systems"]) == (1, 1)
    assert (types["US_SSN"]["systems"], types["US_SSN"]["column_name_systems"]) == (1, 0)
    assert "d1" not in json.dumps(estate) and "d2" not in json.dumps(estate)  # counts only


def test_estate_follows_the_filters_like_counts(store):
    _estate_store(store)
    view = inv.inventory(store, inv.Filters(types=["US_SSN"]))
    assert view["estate"]["systems_scanned"] == 1 and view["estate"]["objects"] == 1
    assert view["counts"]["systems"] == 2  # counts keep the deleted source, estate does not


def test_estate_type_counts_leave_out_findings_marked_not_sensitive(store):
    source = store.ensure_source("share", "fs")
    run(store, source, [(record("a.csv"), [labelled("d1")])])
    with store.engine.connect() as conn:
        finding_id = conn.execute(sa.select(store_mod.findings.c.id)).scalar_one()
    store.suppress_finding(finding_id, "test data", "asha")
    inv.clear_caches()
    assert inv.inventory(store, inv.Filters())["estate"]["types"] == []


def test_a_scanned_source_with_nothing_listed_is_never_read_in_full(store):
    source = store.ensure_source("db", "sql")
    store.clock.now += 1_000
    _, lease = start(store, source)
    store.finish_run(lease, "failed", {})  # failed before listing anything
    view = inv.inventory(store, inv.Filters())
    row = view["systems"][0]
    assert row["state"] == "scanned" and row["coverage"]["worst"] == "none_listed"
    assert row["coverage"]["not_fully_read"]
    assert view["counts"]["not_fully_read"] == 1
    assert view["estate"]["none_listed"] == 1 and view["estate"]["not_fully_read"] == 1
    assert view["estate"]["coverage"]["complete"] == 0
    from pii_app.api.inventory_export import _coverage
    assert _coverage(row["coverage"]) == "Nothing listed"  # the export says so too
