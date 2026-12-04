"""Person lookup (web W112): one person found by several identifiers at once, answered by place;
the other data types a place holds are listed apart (the place's, not proven the person's); each
identifier recorded as a lookup, never a value. Invented values only."""

from test_lookup import AADHAAR, AUTH, client, uploaded  # noqa: F401  (fixture)
from test_store import asset, start

import pii_app.api.routes as api
from pii_app.schema import Anchor, StoredFinding

EMAIL = "asha.rao@example.org"
PHONE = "+91 98765 43210"


def seed_place(values, locator="hr/staff.csv", source="share"):
    """One asset holding every (data type, value) in `values`, read in one run."""
    store = api.app.state.store
    _, lease = start(store, store.ensure_source(source, "fs"))
    items = [StoredFinding(
        segment_id="s1", start=i * 10, end=i * 10 + 5, entity=entity, detector="rules", id=f"x{i}",
        anchor=Anchor(path=f"csv/row/{i}"), internal_label="RESTRICTED", mappings=[],
        structural_path=f"csv/{entity.lower()}",
        fingerprint=api.app.state.keyring.fingerprint(entity, value))
        for i, (entity, value) in enumerate(values)]
    store.record_asset(lease, asset(locator), items)
    store.finish_run(lease, "completed", {})


def person(client, identifiers):  # noqa: F811
    return client.post("/v1/lookup/person", headers=AUTH,
                       json={"identifiers": [{"entity": e, "value": v} for e, v in identifiers]})


def test_one_person_by_several_identifiers_is_answered_by_place(client, tmp_path):  # noqa: F811
    seed_place([("IN_AADHAAR", AADHAAR), ("EMAIL", EMAIL), ("PAYMENT_CARD", "4111 1111 1111 1111")])
    seed_place([("EMAIL", EMAIL)], locator="crm/contacts.json", source="crm")
    seed_place([("EMAIL", "someone.else@example.org")], locator="crm/other.json", source="crm2")
    scan_id, _ = uploaded(tmp_path, [f"Mail {EMAIL}\n".encode(), b"nothing here\n"])
    response = person(client, [("EMAIL", EMAIL), ("IN_AADHAAR", AADHAAR)])
    assert response.status_code == 200
    body = response.json()
    places = {(p["kind"], p.get("source") or p["scan"]): p for p in body["places"]}
    assert set(places) == {("source", "share"), ("source", "crm"), ("upload", "Q3 records")}
    share = places[("source", "share")]
    assert share["matched"] == ["EMAIL", "IN_AADHAAR"] and share["status"] == "current"
    assert share["also_found"] == ["PAYMENT_CARD"]  # the place's, listed apart
    assert share["locator"] == "hr/staff.csv" and len(share["finding_ids"]) == 2
    assert places[("source", "crm")]["matched"] == ["EMAIL"] and places[("source", "crm")]["also_found"] == []
    upload = places[("upload", "Q3 records")]
    assert upload["scan_id"] == scan_id and upload["matched"] == ["EMAIL"] and upload["places"] == 1
    assert body["identifiers"] == [{"entity": "EMAIL", "sources": 2, "upload_files": 1},
                                   {"entity": "IN_AADHAAR", "sources": 1, "upload_files": 0}]
    assert body["summary"] == {"sources": 2, "source_places": 2, "upload_scans": 1, "upload_files": 1,
                               "data_types": ["EMAIL", "IN_AADHAAR", "PAYMENT_CARD"]}
    for value in (EMAIL, AADHAAR, AADHAAR.replace(" ", "")):
        assert value not in response.text


def test_each_identifier_is_recorded_without_its_value(client):  # noqa: F811
    seed_place([("EMAIL", EMAIL)])
    person(client, [("EMAIL", EMAIL), ("PHONE", PHONE)])
    listed = client.get("/v1/lookups?limit=2", headers=AUTH).json()["lookups"]
    assert sorted((row["entity"], row["matches"]) for row in listed) == [("EMAIL", 1), ("PHONE", 0)]
    assert EMAIL not in str(listed) and PHONE not in str(listed)


def test_no_match_is_answered_without_calling_it_absent(client):  # noqa: F811
    body = person(client, [("EMAIL", EMAIL)]).json()
    assert body["places"] == [] and body["summary"]["data_types"] == []
    assert body["awaiting_rescan"] == [] and body["uploads_awaiting_rescan"] == []


def test_person_lookup_refusals(client, monkeypatch):  # noqa: F811
    assert person(client, []).status_code == 422
    assert person(client, [("EMAIL", EMAIL)] * 11).status_code == 422
    assert person(client, [("EMAIL", "")]).status_code == 422
    response = person(client, [("EMAIL", EMAIL), ("NOT_A_TYPE", "x")])
    assert response.status_code == 422 and response.json()["detail"] == "unknown_data_type"
    assert client.get("/v1/lookups", headers=AUTH).json()["lookups"] == []  # refused: nothing recorded
    monkeypatch.setattr(api.app.state, "keyring", None)
    assert person(client, [("EMAIL", EMAIL)]).status_code == 503


def test_a_place_marked_a_false_positive_is_not_counted_as_held(client):  # noqa: F811
    seed_place([("EMAIL", EMAIL)])
    [place] = person(client, [("EMAIL", EMAIL)]).json()["places"]
    store = api.app.state.store
    store.suppress_finding(place["finding_ids"][0], "test data", "asha")
    body = person(client, [("EMAIL", EMAIL)]).json()
    assert body["places"][0]["suppressed"] is True
    assert body["summary"]["sources"] == 0 and body["summary"]["source_places"] == 0
