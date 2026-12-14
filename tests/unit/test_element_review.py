"""web W121: a data object's elements, identified, confirmed (by a check or a reviewer) and tagged
(the policy file's verdict). A rejection marks the element's findings not sensitive and its undo
lifts only those marks; a value found later is never hidden. Invented values only."""

import sqlalchemy as sa
from test_inventory import fresh_caches, labelled, record, run, store  # noqa: F401  (fixtures)
from test_inventory_api import KEYS, client  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.api import elements as el
from pii_app.store import store as store_mod

POLICY = """version: 1
default_action: redact
rules:
  - match: { label: EMAIL, source_type: sql }
    action: mask
"""


def found(digest, path, entity, validation):
    item = labelled(digest, entity=entity)
    return item.model_copy(update={"structural_path": path, "validation": validation})


def people_table(db):
    source = db.ensure_source("db", "sql")
    run(db, source, [(record("hr.people", metadata={"kind": "table"}), [
        found("d1", "people/email", "EMAIL", "format_candidate"),
        found("d2", "people/email", "EMAIL", "format_candidate"),
        found("d3", "people/pan", "IN_PAN", "checksum_pass"),
        found("d4", "people/phone", "PHONE", "model_candidate_accepted_by_context"),
        found("d5", "people/name", "PERSON", "model_candidate_below_threshold_needs_review"),
    ])])
    return source


def view(db, policy_path=None, name="db"):
    key = db.inventory_assets(db.ensure_source(name, "sql" if name == "db" else "fs"))[0]["id"]
    return el.object_elements(db, name, key, policy_path), key


def by_path(answer):
    return {(r["path"], r["entity"]): r for r in answer["elements"]}


def review(db, key, path, entity, decision, reason=None, actor="asha", name="db"):
    system, base = el.element_exists(db, name, key, path, entity)
    return db.review_element(name=name, kind=system["kind"], source_id=system["source_id"],
                             object_key=base.key, asset_ids=base.asset_ids, path=path,
                             entity=entity, decision=decision, reason=reason, actor=actor)


def marks(db):
    with db.engine.connect() as conn:
        return conn.execute(sa.select(store_mod.suppressions)).all()


def test_the_migration_adds_the_review_tables_and_the_link(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    store_mod.migrate(url)
    inspector = sa.inspect(sa.create_engine(url))
    assert {"element_reviews", "element_review_events"} <= set(inspector.get_table_names())
    assert "element_review_id" in {c["name"] for c in inspector.get_columns("suppressions")}


def test_which_checks_confirm_an_element():
    assert el.confirms("checksum_pass") and el.confirms("luhn_pass_not_issuance_verified")
    assert el.confirms("label_and_value") and el.confirms("column_header")
    assert el.confirms("ipv4_format_valid")
    assert el.confirms("model_candidate_accepted_by_context")
    assert el.confirms("model_candidate_accepted_by_column")
    for code in ("format_candidate", "north_american_format_candidate", "not_validated",
                 "model_candidate_accepted_by_policy", "model_candidate_accepted_by_verifier",
                 "model_candidate_below_threshold_needs_review", "checksum_failed"):
        assert not el.confirms(code), code


def test_elements_are_columns_and_checks_confirm_some(store):  # noqa: F811
    people_table(store)
    answer, _key = view(store)
    assert answer["figures"] == {"detected": 5, "identified": 4, "confirmed": 2,
                                 "confirmed_by_check": 2, "confirmed_by_reviewer": 0,
                                 "rejected": 0, "tagged": None}
    assert answer["policy"] == {"status": "not_set"}
    rows = by_path(answer)
    assert rows[("people/pan", "IN_PAN")]["confirmed"] == "check"
    assert rows[("people/phone", "PHONE")]["confirmed"] == "check"
    assert rows[("people/email", "EMAIL")]["confirmed"] is None  # a format alone: a reviewer's call
    assert rows[("people/email", "EMAIL")]["values"] == 2
    assert all(r["tag"] is None for r in answer["elements"])


def test_a_file_s_elements_are_its_data_types(store):  # noqa: F811
    share = store.ensure_source("share", "fs")
    run(store, share, [(record("letters/a.txt"), [found("f1", "", "EMAIL", "label_and_value"),
                                                  found("f2", "", "EMAIL", "format_candidate")])])
    answer, _key = view(store, name="share")
    assert [(r["path"], r["entity"], r["values"], r["confirmed"]) for r in answer["elements"]] == [
        ("", "EMAIL", 2, "check")]


def test_a_reviewer_confirms_and_rejects_and_undo_lifts_only_the_rejections_marks(store):  # noqa: F811
    people_table(store)
    _answer, key = view(store)
    review(store, key, "people/email", "EMAIL", "confirmed")
    with store.engine.connect() as conn:  # a reviewer's own mark on one value, before the rejection
        d5 = conn.execute(sa.select(store_mod.findings.c.id)
                          .where(store_mod.findings.c.value_digest == "d5")).scalar_one()
    store.suppress_finding(d5, "a test name", "sam")
    store.lift_suppression(d5, "sam")
    review(store, key, "people/name", "PERSON", "rejected", reason="Column holds team names")
    answer, _key = view(store)
    assert answer["figures"]["identified"] == 3 and answer["figures"]["rejected"] == 1
    assert (answer["figures"]["confirmed"], answer["figures"]["confirmed_by_reviewer"]) == (3, 1)
    rejected = by_path(answer)[("people/name", "PERSON")]
    assert rejected["values"] == 0 and rejected["confirmed"] is None
    assert rejected["review"]["decision"] == "rejected" and rejected["review"]["by"] == "asha"
    [mark] = marks(store)
    assert mark.finding_id == d5 and mark.element_review_id is not None
    assert store.source_events("db")[0]["action"] == "element_reviewed"

    review(store, key, "people/name", "PERSON", "none")
    assert marks(store) == [] and view(store)[0]["figures"]["identified"] == 4
    with store.engine.connect() as conn:
        events = [r.decision for r in conn.execute(sa.select(store_mod.element_review_events))]
    assert events == ["confirmed", "rejected", "none"]


def test_a_mark_made_before_the_rejection_stays_after_its_undo(store):  # noqa: F811
    people_table(store)
    _answer, key = view(store)
    with store.engine.connect() as conn:
        d1 = conn.execute(sa.select(store_mod.findings.c.id)
                          .where(store_mod.findings.c.value_digest == "d1")).scalar_one()
    store.suppress_finding(d1, "a test address", "sam")
    review(store, key, "people/email", "EMAIL", "rejected", reason="Shared mailboxes")
    assert len(marks(store)) == 2
    review(store, key, "people/email", "EMAIL", "none")
    assert [m.finding_id for m in marks(store)] == [d1]


def test_a_value_found_after_the_rejection_is_shown_again(store):  # noqa: F811
    source = people_table(store)
    _answer, key = view(store)
    review(store, key, "people/name", "PERSON", "rejected", reason="Team names")
    run(store, source, [(record("hr.people", metadata={"kind": "table"}), [
        found("d5", "people/name", "PERSON", "model_candidate_below_threshold_needs_review"),
        found("d6", "people/name", "PERSON", "model_candidate_below_threshold_needs_review")])])
    row = by_path(view(store)[0])[("people/name", "PERSON")]
    assert row["values"] == 1 and row["new_since_rejected"] and row["confirmed"] is None


def test_confirmed_elements_are_tagged_by_the_policy_file(store, tmp_path):  # noqa: F811
    people_table(store)
    policy = tmp_path / "policy.yaml"
    policy.write_text(POLICY)
    _answer, key = view(store)
    review(store, key, "people/email", "EMAIL", "confirmed")
    answer, _key = view(store, str(policy))
    rows = by_path(answer)
    assert answer["policy"] == {"status": "set"} and answer["figures"]["tagged"] == 3
    assert rows[("people/email", "EMAIL")]["tag"] == "mask"  # its rule: EMAIL in a SQL source
    assert rows[("people/pan", "IN_PAN")]["tag"] == "redact"  # the default action
    assert rows[("people/name", "PERSON")]["tag"] is None  # not confirmed: no tag


def test_a_broken_policy_file_is_an_error_never_zero_tags(store, tmp_path):  # noqa: F811
    people_table(store)
    bad = tmp_path / "policy.yaml"
    bad.write_text("version: 1\nrules: [ { match: { label: NOT_A_TYPE }, action: mask } ]\n")
    answer, _key = view(store, str(bad))
    assert answer["policy"] == {"status": "error", "code": "policy_invalid"}
    assert answer["figures"]["tagged"] is None
    missing, _key = view(store, str(tmp_path / "nowhere.yaml"))
    assert missing["policy"] == {"status": "error", "code": "policy_file_unreadable"}


# --- the API -------------------------------------------------------------------------------

def _seed(client):  # noqa: F811
    """The people table in the app's store (its real clock: one run, started and finished)."""
    db = api.app.state.store
    source = db.ensure_source("db", "sql")
    _, lease = db.start_run(source, {"job": "t"}, {"policy": "p"}, 60_000)
    db.record_asset(lease, record("hr.people", metadata={"kind": "table"}), [
        found("d1", "people/email", "EMAIL", "format_candidate"),
        found("d3", "people/pan", "IN_PAN", "checksum_pass"),
        found("d4", "people/phone", "PHONE", "model_candidate_accepted_by_context"),
        found("d5", "people/name", "PERSON", "model_candidate_below_threshold_needs_review")])
    db.finish_run(lease, "completed", {})
    return db.inventory_assets(source)[0]["id"]


def put_review(client, body, role="reviewer"):  # noqa: F811
    return client.put("/v1/inventory/sources/db/elements/review", json=body,
                      headers={"X-API-Key": KEYS[role]})


def test_any_role_reads_an_object_s_elements(client):  # noqa: F811
    key = _seed(client)
    response = client.get("/v1/inventory/sources/db/elements", params={"object": key},
                          headers={"X-API-Key": KEYS["viewer"]})
    assert response.status_code == 200, response.text
    assert response.json()["figures"]["identified"] == 4
    missing = client.get("/v1/inventory/sources/db/elements", params={"object": "nope"},
                         headers={"X-API-Key": KEYS["viewer"]})
    assert (missing.status_code, missing.json()["detail"]) == (404, "object_not_found")


def test_a_reviewer_reviews_an_element_with_a_reason_to_reject(client):  # noqa: F811
    key = _seed(client)
    body = {"object": key, "path": "people/name", "entity": "PERSON", "decision": "rejected"}
    assert put_review(client, body, role="viewer").status_code == 403
    no_reason = put_review(client, body)
    assert (no_reason.status_code, no_reason.json()["detail"]) == (422, "element_reason_required")
    done = put_review(client, {**body, "reason": "Team names"})
    assert done.status_code == 200, done.text
    assert done.json()["decision"] == "rejected" and done.json()["by"] == "reviewer-person"
    cleared = put_review(client, {**body, "decision": "none"})
    assert cleared.json() == {"decision": None}
    unknown = put_review(client, {**body, "path": "people/salary", "reason": "x"})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "element_not_found")
    bad_type = put_review(client, {**body, "entity": "NOT_A_TYPE", "reason": "x"})
    assert (bad_type.status_code, bad_type.json()["detail"]) == (422, "inventory_unknown_type")


# --- web W134: one object's Summary and Detailed Report ---------------------------------------

def _two_tables(db):
    source = db.ensure_source("db", "sql")
    run(db, source, [
        (record("hr.people", metadata={"kind": "table"}), [
            found("d1", "people/email", "EMAIL", "format_candidate"),
            found("d3", "people/pan", "IN_PAN", "checksum_pass")]),
        (record("hr.pay", metadata={"kind": "table"}), [
            found("d9", "pay/iban", "IBAN", "checksum_pass")]),
    ])
    return {a["locator"]: a["id"] for a in db.inventory_assets(source)}


def test_an_object_s_summary_report_is_its_elements(store, tmp_path):  # noqa: F811
    keys = _two_tables(store)
    policy = tmp_path / "policy.yaml"
    policy.write_text(POLICY)
    name, body = el.object_report(store, "db", keys["hr.people"], str(policy), "summary")
    rows = [line.split(",") for line in body.strip().splitlines()]
    assert name == "hr.people"
    assert rows[0] == el.SUMMARY_COLUMNS
    # as the dialog orders them: confirmed first; an unconfirmed element has no tag
    assert [r[4:12] for r in rows[1:]] == [
        ["people/pan", "IN_PAN", "PAN", "pi", "1", "check", "redact", "set"],
        ["people/email", "EMAIL", "Email address", "pi", "1", "", "", "set"],
    ]
    assert all(r[:4] == ["db", "hr.people", "table", "full"] for r in rows[1:])  # read in full
    # no policy file: no tags, and the report says why
    _, plain = el.object_report(store, "db", keys["hr.people"], None, "summary")
    assert all(line.endswith(",not_set,,") for line in plain.strip().splitlines()[1:])


def test_an_object_s_detailed_report_is_its_findings_only(store):  # noqa: F811
    from pii_app.jobs.report import COLUMNS

    keys = _two_tables(store)
    _, body = el.object_report(store, "db", keys["hr.people"], None, "detailed")
    lines = body.strip().splitlines()
    assert lines[0].split(",") == COLUMNS
    assert sorted(line.split(",")[3] for line in lines[1:]) == ["EMAIL", "IN_PAN"]
    assert all(line.startswith("hr.people,") for line in lines[1:])
    assert el.object_report(store, "db", "nope", None, "detailed") is None


def test_any_role_downloads_an_object_s_reports(client):  # noqa: F811
    key = _seed(client)
    for level in ("summary", "detailed"):
        response = client.get("/v1/inventory/sources/db/report", params={"object": key, "level": level},
                              headers={"X-API-Key": KEYS["viewer"]})
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert response.headers["content-disposition"] == f"attachment; filename*=UTF-8''db-hr.people-{level}.csv"
    missing = client.get("/v1/inventory/sources/db/report", params={"object": "nope"},
                         headers={"X-API-Key": KEYS["viewer"]})
    assert (missing.status_code, missing.json()["detail"]) == (404, "object_not_found")
    bad = client.get("/v1/inventory/sources/db/report", params={"object": key, "level": "values"},
                     headers={"X-API-Key": KEYS["viewer"]})
    assert bad.status_code == 422
