"""The Findings page's data (web W25): upload items and source values are listed and counted
apart (web K15); each upload item has the outcome Scan Results gives it; a source value is
open until a reviewer marks it Not Sensitive; rows carry shapes, never values (web K1); the
CSV export cannot run as a spreadsheet formula. Invented values."""

import csv
import io
import json

from test_decisions import PHONE_AND_EMAIL
from test_overview import redact_all, scanned, scheduled
from test_worker import EMAIL_TEXT, env  # noqa: F401  (fixture)

from pii_app.api.findings import export_csv, finding_detail, list_findings

VALUES = ("alex.morgan", "98765", "asha.rao", "hunter2")


def test_upload_items_awaiting_then_redacted(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    page = list_findings(store, "uploads")
    assert page["unit"] == "items" and page["total"] == 3
    assert page["status_counts"] == {"awaiting": 3, "not_redacted": 0, "redacted": 0}
    row = page["rows"][0]
    assert row["kind"] == "upload" and row["source_id"] == scan_id
    assert row["source_name"] == "Q3 records" and row["status"] == "awaiting"
    assert row["shape"] and not row["shape_is_example"]
    assert set(row["shape"]) <= set("X9 .@+-,()•")  # web K1: every character masked
    assert "GDPR" in row["packs"]

    redact_all(store, storage, scan_id)
    assert list_findings(store, "uploads")["total"] == 0  # nothing needs action now
    done = list_findings(store, "uploads", status="redacted")
    assert done["total"] == 3 and {r["style"] for r in done["rows"]} == {"label"}


def test_a_kept_item_says_why(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    redact_all(store, storage, scan_id)
    [kept] = list_findings(store, "uploads", status="not_redacted")["rows"]
    assert kept["entity"] == "PHONE" and kept["reason"] == "report_only"  # web W14: a type rule


def test_sources_are_their_own_scope_and_can_be_marked_not_sensitive(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [EMAIL_TEXT])
    source_id = scheduled(store, tmp_path)
    page = list_findings(store, "sources")
    # web K15: values in sources, never mixed with the upload item.
    assert page["unit"] == "values" and all(r["kind"] == "source" for r in page["rows"])
    assert page["status_counts"]["open"] == page["total"] >= 2
    secret = next(r for r in page["rows"] if r["entity"] == "SECRET")
    assert secret["reason"] == "report_only_source" and secret["shape_is_example"]
    assert secret["source_id"] == source_id and secret["source_kind"] == "fs"

    store.suppress_finding(secret["id"], "test credential", "alex")
    after = list_findings(store, "sources")
    assert after["total"] == page["total"] - 1
    [marked] = list_findings(store, "sources", status="not_sensitive")["rows"]
    assert marked["suppression"]["actor"] == "alex"
    detail = finding_detail(store, "sources", secret["id"])
    assert [e["what"] for e in detail["history"]] == ["found", "marked_not_sensitive"]
    assert finding_detail(store, "uploads", secret["id"]) is None  # not an upload item


def test_filters_and_their_counts(env, tmp_path):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    other = scanned(store, storage, [EMAIL_TEXT])
    assert list_findings(store, "uploads", source=other)["total"] == 1
    assert list_findings(store, "uploads", query="phone")["total"] == 1
    assert list_findings(store, "uploads", category="cred")["total"] == 0
    assert list_findings(store, "uploads", pack="HIPAA")["total"] >= 1
    page = list_findings(store, "uploads", category="pi")
    # Category buttons count with every other filter, not their own.
    assert {c["id"] for c in page["category_counts"]} == {"pi"}
    assert {s["id"] for s in page["sources"]} == {scan_id, other}
    paged = list_findings(store, "uploads", offset=1, limit=1)
    assert paged["total"] == 3 and len(paged["rows"]) == 1


# web W39: the data types needing the most action, under the page's filters, never values
def test_top_data_types_needing_action(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    page = list_findings(store, "uploads", status="redacted")  # the tab does not change them
    assert [(t["entity"], t["count"]) for t in page["type_counts"]] == [("EMAIL", 2), ("PHONE", 1)]
    assert page["type_counts"][0]["name"] == "Email address" and page["type_counts"][0]["category"] == "pi"
    assert [t["entity"] for t in list_findings(store, "uploads", query="phone")["type_counts"]] == ["PHONE"]
    assert not any(v in json.dumps(page["type_counts"]) for v in VALUES)
    redact_all(store, storage, scan_id)
    assert list_findings(store, "uploads")["type_counts"] == []  # nothing needs action now


# web W39: at most six types, most first, a tie by name; the category filter and the sources'
# own needs-action status ("open") apply
def test_top_data_types_cap_order_and_scope(env, monkeypatch, tmp_path):  # noqa: F811
    store, _ = env

    def row(entity, status, category="pi", kind="upload"):
        return {"status": status, "reason": None, "entity": entity, "category": category,
                "shape": "XXXX", "shape_is_example": False, "score": None, "source_name": "s",
                "location": "l", "locus": None, "found_ms": 1, "packs": [], "source_id": "s",
                "type_name": entity.title(), "kind": kind}

    uploads = [row(e, "not_redacted") for e in "HGFEDCBA"] + [row("H", "awaiting"), row("Z", "redacted"),
               row("Q", "awaiting", category="phi")]
    monkeypatch.setattr("pii_app.api.findings.all_rows", lambda store, scope: (uploads, False))
    page = list_findings(store, "uploads")
    assert [(t["entity"], t["count"]) for t in page["type_counts"]] == [
        ("H", 2), ("A", 1), ("B", 1), ("C", 1), ("D", 1), ("E", 1)]
    assert [t["entity"] for t in list_findings(store, "uploads", category="phi")["type_counts"]] == ["Q"]
    monkeypatch.undo()  # gap T121: sources are counted in the database
    scheduled(store, tmp_path)
    page = list_findings(store, "sources", status="all")
    marked = {r["entity"]: r["id"] for r in page["rows"]}
    store.suppress_finding(marked["SECRET"], "test credential", "alex")
    types = [t["entity"] for t in list_findings(store, "sources")["type_counts"]]
    assert "SECRET" not in types and types  # a value marked Not Sensitive needs no action


def test_upload_detail_has_its_decisions(env):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    row = next(r for r in list_findings(store, "uploads")["rows"] if r["entity"] == "EMAIL")
    store.set_occurrence_decision(row["id"], "keep", None, "Shared inbox", "alex")
    detail = finding_detail(store, "uploads", row["id"])
    assert [e["what"] for e in detail["history"]] == ["found", "decision_keep"]
    assert detail["history"][1]["actor"] == "alex"
    assert "Shared inbox" not in json.dumps(detail)  # the free-text reason stays in the scan


def test_no_value_in_rows_or_export(env, tmp_path):  # noqa: F811
    store, storage = env
    scanned(store, storage, [PHONE_AND_EMAIL])
    scheduled(store, tmp_path)
    text = json.dumps([list_findings(store, s, status="all") for s in ("uploads", "sources")])
    text += "".join(export_csv(store, "uploads", "all", None, None, None, ""))
    text += "".join(export_csv(store, "sources", "all", None, None, None, ""))
    for value in VALUES:
        assert value not in text


def test_export_neutralises_formulas(env, monkeypatch):  # noqa: F811
    store, _ = env
    row = {"status": "awaiting", "reason": None, "entity": "EMAIL", "category": "pi",
           "shape": "XXXX", "shape_is_example": False, "score": None, "source_name": "=cmd|1",
           "location": "+evil.txt", "locus": "@x", "found_ms": 1, "packs": ["GDPR"],
           "source_id": "s", "type_name": "Email", "kind": "upload"}
    monkeypatch.setattr("pii_app.api.findings.all_rows", lambda store, scope: ([row], False))
    [header, line] = "".join(export_csv(store, "uploads", "all", None, None, None, "")).splitlines()
    assert header.startswith("scope,status,reason,data_type")
    assert "'=cmd|1" in line and "'+evil.txt" in line and "'@x" in line
    # web W60: the shared guard also catches a leading tab or carriage return
    row.update(source_name="\tcmd", location="\revil.txt")
    [record] = list(csv.reader(io.StringIO(
        "".join(export_csv(store, "uploads", "all", None, None, None, ""))), strict=True))[1:]
    assert "'\tcmd" in record and "'\revil.txt" in record


def test_upload_items_page_by_keyset_too(env):  # noqa: F811
    """gap T132 (infra T10): after a row's id, the rows after it, as in the sources scope; a row
    whose outcome changed meanwhile still marks the place."""
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    whole = list_findings(store, "uploads", status="all")["rows"]
    pages, after = [], None
    while True:
        page = list_findings(store, "uploads", status="all", limit=1, after=after)
        pages.append(page["rows"])
        after = page["next_after"]
        if after is None:
            break
    assert [r for p in pages for r in p] == whole and len(whole) == 3
    first = list_findings(store, "uploads", limit=1)
    store.set_type_decision(scan_id, first["rows"][0]["entity"], "keep", None, "Helpline", "alex")
    redact_all(store, storage, scan_id)  # the first row is no longer awaiting
    rest = list_findings(store, "uploads", status="all", after=first["next_after"])["rows"]
    assert [r["id"] for r in rest] == [r["id"] for r in whole[1:]]
    try:
        list_findings(store, "uploads", after="no-such-id")
    except LookupError:
        pass
    else:
        raise AssertionError("an unknown row was paged after")
