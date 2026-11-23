"""web W17: a scan paused too long is stopped, with a notice (PRD S6); in-app notices when a scan
ends (PRD P10); the summary report as PDF (PRD R8); Rescan and Retry are the owner's or an
admin's, as Pause and Stop are (PRD S8; web K18). Invented values only."""

import io

import pytest
from pypdf import PdfReader
from test_preview import EMAIL, NAMED, TXT, client, preview, scanned  # noqa: F401
from test_retention import DAY_MS, env  # noqa: F401  (fixture)
from test_worker import EMAIL_TEXT, make_scan

import pii_app.api.routes as api
from pii_app.settings import load_settings
from pii_app.store.retention import PAUSE_LIMIT_ACTOR, stop_long_paused
from pii_app.store.store import scans
from pii_app.transform.report_pdf import fit, scan_report_pdf, width


def paused(store, storage, now):  # noqa: F811
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    with store.engine.begin() as conn:  # as a worker leaves it after a Pause
        conn.execute(scans.update().where(scans.c.id == scan_id).values(state="paused"))
    store.record_event(scan_id, "paused", None)
    return scan_id


# PRD S6: past the limit a paused scan is stopped, its timeline says by whom, and a notice says so
def test_a_scan_paused_past_the_limit_is_stopped_with_a_notice(env):  # noqa: F811
    store, storage, now = env
    old = paused(store, storage, now)
    now["ms"] += 6 * DAY_MS
    recent = paused(store, storage, now)
    now["ms"] += 1 * DAY_MS + 1
    assert stop_long_paused(store, 7) == 1
    assert store.get_scan(old)["state"] == "stopped"
    assert store.get_scan(recent)["state"] == "paused"  # paused only a day ago
    actions = [(e["action"], e["actor"]) for e in store.scan_events(old)][-2:]
    assert actions == [("stopped", PAUSE_LIMIT_ACTOR), ("auto_stopped", None)]
    [notice] = store.notices(0)
    assert (notice["scan_id"], notice["action"]) == (old, "auto_stopped")
    assert stop_long_paused(store, 7) == 0  # once only


def test_the_pause_limit_is_a_whole_number_of_days(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_PAUSE_LIMIT_DAYS", "3")
    assert load_settings().pause_limit_days == 3
    monkeypatch.setenv("PII_PAUSE_LIMIT_DAYS", "0")
    with pytest.raises(ValueError, match="PII_PAUSE_LIMIT_DAYS"):
        load_settings()


# PRD P10: a notice for each scan that finished, failed or was stopped after the limit, newest
# first, only those after the time asked for; a person's own stop is not a notice
def test_notices_are_scans_that_ended_since_a_time(client):  # noqa: F811
    first = scanned(client)
    second = scanned(client)
    body = client.get("/v1/notices", headers=NAMED).json()
    assert [(n["scan_id"], n["action"]) for n in body["notices"]] == [(second, "completed"), (first, "completed")]
    assert body["notices"][0]["name"] == "Q3" and body["now_ms"] >= body["notices"][0]["at_ms"]
    later = client.get("/v1/notices", params={"since_ms": body["notices"][0]["at_ms"]}, headers=NAMED)
    assert later.json()["notices"] == []
    assert EMAIL not in str(body)
    assert client.get("/v1/notices", params={"since_ms": -1}, headers=NAMED).status_code == 422


# PRD R8: the PDF report has the Scan Results numbers, a page footer, and never a value
def test_the_pdf_report_has_the_numbers_and_no_value(client):  # noqa: F811
    scan_id = scanned(client)
    seen = preview(client, scan_id)
    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    response = client.get(f"/v1/upload-scans/{scan_id}/report.pdf", headers=NAMED)
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    reader = PdfReader(io.BytesIO(response.content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    results = client.get(f"/v1/upload-scans/{scan_id}/results", headers=NAMED).json()
    totals = results["totals"]
    assert "Scan Report" in text and "Q3" in text and "notes.txt" in text
    assert f"{totals['detected']} detected = {totals['redacted']} redacted" in text
    assert "Email address" in text and "Redacted and verified" in text
    assert "Approved by alex" in text and "safe to share" in text
    assert "Page 1 of 1" in text
    assert EMAIL not in text and "98765" not in text and "Alex Morgan" not in text
    assert EMAIL.encode() not in response.content


def test_a_long_report_runs_onto_more_pages_and_long_names_are_cut():
    files = [{"file_id": str(i), "name": f"{'very-long-file-name-' * 8}{i}.txt", "extension": ".txt",
              "coverage": "scanned", "detected": 1, "redacted": 0, "not_redacted": 0, "awaiting": 1,
              "outcome": "awaiting"} for i in range(80)]
    results = {"totals": {"detected": 80, "redacted": 0, "not_redacted": 0, "awaiting": 80},
               "coverage": {"scanned": 80, "partial": 0, "not_scanned": 0, "failed": 0},
               "run": None, "by_type": [], "files": files, "not_redacted_reasons": [], "partial": None}
    scan = {"name": "Rāhul's नमूना scan", "state": "completed", "files_total": 80, "config": {"pack": "GDPR"},
            "started_ms": 1, "finished_ms": 2}
    reader = PdfReader(io.BytesIO(scan_report_pdf(scan, results, now_ms=0)))
    assert len(reader.pages) >= 3
    first = reader.pages[0].extract_text()
    assert f"Page 1 of {len(reader.pages)}" in first
    assert "R?hul's ????? scan" in first  # outside WinAnsi: "?", the CSV keeps the name
    assert "..." in first and "No redaction approved yet" in first
    assert fit("x" * 500, 100, 9).endswith("...") and width(fit("x" * 500, 100, 9), 9) <= 100


# PRD S8; web K18: Rescan and Retry on someone else's scan are refused for a reviewer
def test_a_reviewer_rescans_or_retries_only_their_own_scans(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client)
    file_id = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["files"][0]["id"]
    role = {"alex": "reviewer"}
    monkeypatch.setattr(api, "actor_role", lambda _request, actor: role.get(actor))
    with api.app.state.store.engine.begin() as conn:
        conn.execute(scans.update().where(scans.c.id == scan_id).values(created_by="sam"))
    for path, body in ((f"/v1/upload-scans/{scan_id}/rescan", {"mode": "strict"}),
                       (f"/v1/upload-scans/{scan_id}/files/{file_id}/retry", None)):
        refused = client.post(path, json=body, headers=NAMED)
        assert (refused.status_code, refused.json()["detail"]) == (403, "owner_required")
    assert client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["state"] == "completed"
    role["alex"] = "admin"
    assert client.post(f"/v1/upload-scans/{scan_id}/rescan", json={"mode": "strict"},
                       headers=NAMED).status_code == 200


assert TXT  # the scanned() file
