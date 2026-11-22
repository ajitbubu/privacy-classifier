"""The Redaction page's data (web W28): redaction jobs across scans with what each wrote and
why a file was not redacted, items waiting for approval by category, and the style each
category was masked with. Upload items only (web K15). Invented values."""

import json

from test_decisions import PHONE_AND_EMAIL
from test_overview import redact_all, scanned
from test_worker import EMAIL_TEXT, env  # noqa: F401  (fixture)

from pii_app.api.redaction_overview import redaction_overview


def test_waiting_before_any_job(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    view = redaction_overview(store)
    assert view["jobs"] == [] and view["styles"] == []
    assert view["totals"] == {"redacted": 0, "awaiting": 3, "files_written": 0, "files_not_redacted": 0}
    [group] = view["waiting"]
    assert group["category"] == "pi" and group["count"] == 3 and group["scans"] == 1
    assert group["scan_id"] == scan_id and "GDPR" in group["packs"]


def test_a_finished_job(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    redact_all(store, storage, scan_id)
    view = redaction_overview(store)
    [job] = view["jobs"]
    assert job["scan_id"] == scan_id and job["state"] == "completed" and job["approved_by"] == "alex"
    assert job["items_redacted"] == 3 and job["files_written"] == 2 and job["files_not_redacted"] == 0
    assert job["downloadable"] and job["reasons"] == []
    assert view["waiting"] == []
    assert view["styles"] == [{"category": "pi", "style": "label", "items": 3,
                               "by_style": [{"style": "label", "items": 3}]}]
    assert view["totals"]["files_written"] == 2


def test_no_value_in_the_page(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    redact_all(store, storage, scan_id)
    text = json.dumps(redaction_overview(store))
    assert "alex.morgan" not in text and "98765" not in text
