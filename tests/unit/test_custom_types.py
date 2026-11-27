"""Custom data types (PRD C2 "custom"): a named pattern added from Configure
Detection, detected, previewed and redacted like a built-in type. Invented
values only."""

import json

import pytest
import sqlalchemy as sa
from test_preview import NAMED, client, preview  # noqa: F401  (fixture)
from test_upload_api import KEY, run_worker, upload

import pii_app.api.routes as api
from pii_app.policy.catalog import label_for

EMPLOYEE = {"name": "Employee code", "description": "Staff numbers from HR.",
            "pattern": r"EMP-\d{6}"}
TEXT = b"Staff EMP-123456, email alex.morgan@example.com\nSecond line EMP-654321\n"


def add(client, body=EMPLOYEE):  # noqa: F811
    return client.post("/v1/custom-types", json=body, headers=NAMED)


def start(client, data_types, files=(("staff.txt", TEXT),), **config):  # noqa: F811
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    for name, body in files:
        assert upload(client, scan_id, name, body).status_code == 201
    response = client.post(f"/v1/upload-scans/{scan_id}/start",
                           json={"pack": "GDPR", "style": "label", "data_types": data_types,
                                 **config}, headers=NAMED)
    return scan_id, response


def test_add_list_and_delete_a_custom_type(client):  # noqa: F811
    added = add(client)
    assert added.status_code == 201
    body = added.json()
    assert (body["entity"], body["name"], body["created_by"], body["validator"], body["window"]) == (
        "CUSTOM_EMPLOYEE_CODE", "Employee code", "alex", "none", 40)
    assert client.get("/v1/custom-types", headers=NAMED).json() == {"custom_types": [body]}

    catalog = client.get("/v1/catalog", headers=NAMED).json()
    assert catalog["categories"][-1] == {"id": "custom", "name": "Custom",
                                         "description": "Patterns and word lists you define."}
    [listed] = [t for t in catalog["data_types"] if t["category"] == "custom"]
    assert listed == {"id": "CUSTOM_EMPLOYEE_CODE", "category": "custom", "name": "Employee code",
                      "description": "Staff numbers from HR.", "masked_example": "XXXXXXXX",  # web K1
                      "label": "EMPLOYEE CODE", "custom_type_id": body["id"]}
    # A custom type belongs to no pack: a person switches it on.
    assert not any("CUSTOM_EMPLOYEE_CODE" in pack["data_type_ids"] for pack in catalog["packs"])

    assert client.delete(f"/v1/custom-types/{body['id']}", headers=NAMED).status_code == 204
    catalog = client.get("/v1/catalog", headers=NAMED).json()
    assert all(c["id"] != "custom" for c in catalog["categories"])
    gone = client.delete(f"/v1/custom-types/{body['id']}", headers=NAMED)
    assert (gone.status_code, gone.json()["detail"]) == (404, "custom_type_not_found")


@pytest.mark.parametrize("change, status, code", [
    ({"pattern": "EMP-(\\d{6}"}, 422, "custom_type_pattern_invalid"),      # does not compile
    ({"label_regex": "staff[ "}, 422, "custom_type_pattern_invalid"),
    ({"name": "!!!"}, 422, "custom_type_name_invalid"),                    # no letters or digits
    ({"name": "employee   CODE"}, 409, "custom_type_exists"),              # same id as the first
])
def test_a_custom_type_is_checked_before_it_is_stored(client, change, status, code):  # noqa: F811
    assert add(client).status_code == 201
    response = add(client, {**EMPLOYEE, **change})
    assert (response.status_code, response.json()["detail"]) == (status, code)


@pytest.mark.parametrize("change", [
    {"pattern": ""}, {"pattern": "x" * 501}, {"name": "x" * 61}, {"validator": "sha1"},
    {"window": 0}, {"entity": "PHONE"}, {"description": "x" * 201},
])
def test_malformed_custom_types_are_refused(client, change):  # noqa: F811
    assert add(client, {**EMPLOYEE, **change}).status_code == 422
    assert client.get("/v1/custom-types", headers=NAMED).json() == {"custom_types": []}


def test_only_a_named_person_can_add_or_delete(client, monkeypatch):  # noqa: F811
    custom_id = add(client).json()["id"]
    monkeypatch.setattr(api.app.state, "api_keys", None)  # the shared PII_API_KEY mode
    monkeypatch.setenv("PII_API_KEY", KEY)
    for response in (add(client, {**EMPLOYEE, "name": "Other"}),
                     client.delete(f"/v1/custom-types/{custom_id}", headers=NAMED)):
        assert (response.status_code, response.json()["detail"]) == (403, "named_actor_required")
    assert len(client.get("/v1/custom-types", headers=NAMED).json()["custom_types"]) == 1


def test_a_custom_type_is_detected_previewed_and_redacted(client):  # noqa: F811
    add(client)
    scan_id, started = start(client, ["EMAIL", "CUSTOM_EMPLOYEE_CODE"])
    assert started.status_code == 200
    assert started.json()["config"]["custom_types"] == [{
        "entity": "CUSTOM_EMPLOYEE_CODE", "pattern": r"EMP-\d{6}", "label_regex": None,
        "validator": "none", "window": 40}]
    run_worker()

    seen = preview(client, scan_id)
    by_entity = {}
    for row in seen["rows"]:
        by_entity.setdefault(row["entity"], []).append(row["after"])
    assert by_entity == {"CUSTOM_EMPLOYEE_CODE": ["[EMPLOYEE CODE]", "[EMPLOYEE CODE]"],
                         "EMAIL": ["[EMAIL ADDRESS]"]}
    assert "EMP-123456" not in json.dumps(seen)  # previews are masked

    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    [file] = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()["files"]
    assert file["status"] == "verified"
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{file['scan_file_id']}",
                      headers=NAMED).content.decode()
    assert body == "Staff [EMPLOYEE CODE], email [EMAIL ADDRESS]\nSecond line [EMPLOYEE CODE]\n"


def test_a_custom_type_is_only_looked_for_when_switched_on(client):  # noqa: F811
    add(client)
    scan_id, _ = start(client, ["EMAIL"])
    run_worker()
    assert {row["entity"] for row in preview(client, scan_id)["rows"]} == {"EMAIL"}
    assert "custom_types" not in client.get(f"/v1/upload-scans/{scan_id}",
                                            headers=NAMED).json()["config"]


def test_a_scan_keeps_the_definition_it_started_with(client):  # noqa: F811
    custom_id = add(client).json()["id"]
    scan_id, _ = start(client, ["CUSTOM_EMPLOYEE_CODE"])
    assert client.delete(f"/v1/custom-types/{custom_id}", headers=NAMED).status_code == 204
    run_worker()  # the type is gone from the list; the scan has its own copy
    rows = preview(client, scan_id)["rows"]
    assert [row["entity"] for row in rows] == ["CUSTOM_EMPLOYEE_CODE"] * 2
    assert rows[0]["type_name"] == "CUSTOM_EMPLOYEE_CODE"  # its name went with the type


def test_a_custom_type_that_does_not_exist_cannot_be_switched_on(client):  # noqa: F811
    _scan_id, started = start(client, ["EMAIL", "CUSTOM_NOT_ADDED"])
    assert (started.status_code, started.json()["detail"]) == (422, "unknown_data_type")


def test_a_label_and_a_checksum_narrow_a_custom_type(client):  # noqa: F811
    add(client, {"name": "Loyalty card", "pattern": r"\d{16}", "label_regex": r"loyalty",
                 "validator": "luhn"})
    text = (b"loyalty 4539578763621486 ok\n"      # labelled, passes the Luhn check
            b"loyalty 4539578763621487 bad\n"     # labelled, fails it
            b"order 4539578763621486 other\n")    # passes, but no label
    scan_id, _ = start(client, ["CUSTOM_LOYALTY_CARD"], files=(("cards.txt", text),))
    run_worker()
    rows = preview(client, scan_id)["rows"]
    assert len(rows) == 1 and rows[0]["entity"] == "CUSTOM_LOYALTY_CARD"


def test_a_slow_pattern_fails_the_file_instead_of_hanging_the_scan(client, monkeypatch):  # noqa: F811
    # The regex engine defuses many classic catastrophic patterns, so force the
    # time limit deterministically, as tests/unit/test_dictionary.py does: a tiny
    # budget over a long input.
    import pii_app.detectors.dictionary as dictionary

    monkeypatch.setattr(dictionary, "MATCH_TIMEOUT_SECONDS", 1e-6)
    add(client, {"name": "Slow", "pattern": r"(?:\w+\s?)*X"})
    scan_id, _ = start(client, ["CUSTOM_SLOW"],
                       files=(("slow.txt", b"word " * 50_000), ("other.txt", b"word " * 50_000)))
    run_worker()
    scan = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()
    # Explicit, never zero findings; and the scan went on to its other file and ended.
    assert scan["state"] == "completed"
    assert [(f["stage"], f["error_code"], f["findings_count"]) for f in scan["files"]] == [
        ("failed", "dictionary_timeout", 0)] * 2


def test_custom_types_work_with_label_text_and_type_decisions(client):  # noqa: F811
    add(client)
    scan_id, started = start(client, ["CUSTOM_EMPLOYEE_CODE"],
                             style_options={"label_text": {"CUSTOM_EMPLOYEE_CODE": "STAFF ID"}})
    assert started.status_code == 200
    run_worker()
    assert {row["after"] for row in preview(client, scan_id)["rows"]} == {"[STAFF ID]"}
    kept = client.put(f"/v1/upload-scans/{scan_id}/decisions/types/CUSTOM_EMPLOYEE_CODE",
                      json={"decision": "keep", "reason": "Public staff numbers"}, headers=NAMED)
    assert kept.status_code == 200
    assert {row["decision"] for row in preview(client, scan_id)["rows"]} == {"keep"}


def test_label_for_a_custom_type():
    assert label_for("CUSTOM_EMPLOYEE_CODE") == "EMPLOYEE CODE"
    assert label_for("EMAIL") == "EMAIL ADDRESS"


def test_patterns_are_stored_but_never_a_value(client):  # noqa: F811
    add(client)
    scan_id, _ = start(client, ["CUSTOM_EMPLOYEE_CODE"])
    run_worker()
    with api.app.state.uploads.store.engine.connect() as conn:
        dump = " ".join(str(conn.execute(sa.text(f"SELECT * FROM {table}")).all())
                        for table in ("custom_types", "scans", "findings", "occurrences"))
    assert "EMP-123456" not in dump and "EMP-654321" not in dump


# web W50: a custom type is edited in place; its name and entity stay
def test_a_custom_type_is_edited_in_place(client):  # noqa: F811
    added = add(client).json()
    edit = {"description": "Staff and contractor numbers.", "pattern": r"(?:EMP|CON)-\d{6}",
            "label_regex": None, "validator": "none", "window": 40}
    response = client.put(f"/v1/custom-types/{added['id']}", json=edit, headers=NAMED)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["entity"], body["name"]) == (added["id"], added["entity"], added["name"])
    assert (body["pattern"], body["description"]) == (edit["pattern"], edit["description"])
    assert body["updated_by"] == "alex" and body["updated_ms"] is not None
    assert (body["created_by"], body["created_ms"]) == (added["created_by"], added["created_ms"])
    assert client.get("/v1/custom-types", headers=NAMED).json() == {"custom_types": [body]}
    [listed] = [t for t in client.get("/v1/catalog", headers=NAMED).json()["data_types"]
                if t["category"] == "custom"]
    assert listed["description"] == "Staff and contractor numbers."


def test_the_next_scan_uses_the_edited_pattern_and_a_started_one_keeps_its_own(client):  # noqa: F811
    custom_id = add(client).json()["id"]
    before, _ = start(client, ["CUSTOM_EMPLOYEE_CODE"])
    edit = {"pattern": r"EMP-\d{3}(?=\d{3})", "label_regex": None, "validator": "none"}
    assert client.put(f"/v1/custom-types/{custom_id}", json=edit, headers=NAMED).status_code == 200
    after, _ = start(client, ["CUSTOM_EMPLOYEE_CODE"])
    store = api.app.state.uploads.store
    patterns = [store.get_scan(s)["config"]["custom_types"][0]["pattern"] for s in (before, after)]
    assert patterns == [r"EMP-\d{6}", r"EMP-\d{3}(?=\d{3})"]


@pytest.mark.parametrize("edit, status, code", [
    ({"pattern": "EMP-("}, 422, "custom_type_pattern_invalid"),
    ({"pattern": "x", "name": "Renamed"}, 422, None),  # the name is not something an edit changes
])
def test_an_edit_is_checked_before_it_is_stored(client, edit, status, code):  # noqa: F811
    added = add(client).json()
    response = client.put(f"/v1/custom-types/{added['id']}", json=edit, headers=NAMED)
    assert response.status_code == status
    if code:
        assert response.json()["detail"] == code
    assert client.get("/v1/custom-types", headers=NAMED).json() == {"custom_types": [added]}


def test_editing_a_missing_custom_type_or_with_the_shared_key_is_refused(client, monkeypatch):  # noqa: F811
    missing = client.put("/v1/custom-types/no-such-id", json={"pattern": "x"}, headers=NAMED)
    assert (missing.status_code, missing.json()["detail"]) == (404, "custom_type_not_found")
    custom_id = add(client).json()["id"]
    monkeypatch.setattr(api.app.state, "api_keys", None)  # the shared PII_API_KEY mode
    monkeypatch.setenv("PII_API_KEY", KEY)
    for response in (client.put(f"/v1/custom-types/{custom_id}", json={"pattern": "x"}, headers=NAMED),
                     client.post("/v1/custom-types/try", json={"pattern": "x", "text": "x"},
                                 headers=NAMED)):
        assert (response.status_code, response.json()["detail"]) == (403, "named_actor_required")


# web W51: a pattern is tried on sample text before it is saved
def try_(client, text, **pattern):  # noqa: F811
    return client.post("/v1/custom-types/try", json={"pattern": r"EMP-\d{6}", **pattern,
                                                    "text": text}, headers=NAMED)


def test_trying_a_pattern_gives_positions_never_values(client):  # noqa: F811
    text = "Staff EMP-123456 and EMP-654321, not EMP-12"
    response = try_(client, text)
    assert response.status_code == 200, response.text
    assert response.json() == {"matches": [{"start": 6, "end": 16}, {"start": 21, "end": 31}],
                               "more": False}
    assert "EMP-123456" not in response.text  # positions only
    assert client.get("/v1/custom-types", headers=NAMED).json() == {"custom_types": []}  # nothing saved


def test_trying_uses_the_label_and_check_the_scan_would(client):  # noqa: F811
    text = "employee code EMP-123456; EMP-654321"
    assert [m["start"] for m in try_(client, text, label_regex=r"employee\s+code").json()["matches"]] == [14]
    card = "Card 4111 1111 1111 1111 or 4111 1111 1111 1112"
    found = try_(client, card, pattern=r"\d{4}(?: \d{4}){3}", validator="luhn").json()["matches"]
    assert found == [{"start": 5, "end": 24}]


def test_positions_are_python_character_offsets(client):  # noqa: F811
    text = "😀 Staff EMP-123456"  # one code point before the value, two UTF-16 units
    assert try_(client, text).json()["matches"] == [{"start": 8, "end": 18}]


def test_matches_are_capped(client):  # noqa: F811
    body = try_(client, "a" * 150, pattern="a").json()
    assert (len(body["matches"]), body["more"]) == (100, True)


@pytest.mark.parametrize("change, code", [
    ({"pattern": "EMP-("}, "custom_type_pattern_invalid"),
    ({"text": "x" * 5001}, None),
    ({"text": ""}, None),
])
def test_a_bad_pattern_or_text_is_refused(client, change, code):  # noqa: F811
    response = client.post("/v1/custom-types/try", json={"pattern": "x", "text": "x", **change},
                           headers=NAMED)
    assert response.status_code == 422
    if code:
        assert response.json()["detail"] == code


def test_a_slow_pattern_is_refused_when_tried(client, monkeypatch):  # noqa: F811
    from pii_app.detectors import dictionary
    monkeypatch.setattr(dictionary, "MATCH_TIMEOUT_SECONDS", 1e-6)  # as the scan test above
    response = try_(client, "word " * 999, pattern=r"(?:\w+\s?)*X")
    assert (response.status_code, response.json()["detail"]) == (422, "custom_type_pattern_too_slow")
