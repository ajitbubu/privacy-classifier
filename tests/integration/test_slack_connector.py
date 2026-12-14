"""Slack connector (gap T99) against a local fake of the Web API (auth.test,
conversations.list/history/replies, files.list) and its file host, over invented messages, with
a fixed clock: 2026-03-15, so January and February are closed months and March is open.
Synthetic data only."""

import calendar
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.slack import SlackConnector
from pii_app.extract.core import extract
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

TOKEN = "xoxb-" + "1" * 20
NOW = calendar.timegm((2026, 3, 15, 12, 0, 0))


def _ts(month, day, n=0):
    return f"{calendar.timegm((2026, month, day, 9, 0, 0))}.{n:06d}"


class Workspace:
    """The fake workspace: channels, their messages and threads, files, and failure switches."""

    def __init__(self):
        self.channels = [
            {"id": "C001", "name": "general", "is_member": True, "created": 1700000000},
            {"id": "C002", "name": "random", "is_member": False, "created": 1700000000},
            {"id": "G003", "name": "hr-private", "is_member": True,
             "created": calendar.timegm((2026, 2, 10, 0, 0, 0))},
            {"id": "bad id", "name": "odd", "is_member": True, "created": 0},
        ]
        thread = _ts(2, 3)
        self.messages = {"C001": [
            {"ts": _ts(1, 5), "text": "Email me at jan.person@example.com"},
            {"ts": thread, "thread_ts": thread, "reply_count": 2, "text": "Who has the list?"},
            {"ts": _ts(2, 20), "text": "  "},
            {"ts": _ts(3, 2), "text": "Call +1 202 555 0143 today"},
        ], "G003": []}
        self.replies = {thread: [
            {"ts": thread, "text": "Who has the list?"},  # the parent comes first
            {"ts": _ts(2, 4), "text": "Sent to reply.person@example.org"},
            {"ts": _ts(4, 1), "text": "Late answer, filed with its thread"},
        ]}
        self.files = {"C001": [
            {"id": "F001", "name": "notes.txt", "size": 40, "created": NOW - 100},
            {"id": "F002", "name": "intro.mp4", "size": 10, "created": NOW - 100},
        ], "G003": [{"id": "F001", "name": "notes.txt", "size": 40, "created": NOW - 100}]}
        self.blobs = {"F001": b"Owner: file.person@example.com\n", "F002": b"\x00" * 10}
        self.calls: list[tuple[str, dict]] = []
        self.downloads: list[str] = []
        self.error_for: dict[str, str] = {}  # method -> Slack error name
        self.foreign_url = False
        self.short_body = False  # gap T135: a download that breaks off before its length
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, data, kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parts = urlsplit(self.path)
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(200, json.dumps({"ok": False, "error": "invalid_auth"}).encode())
                if parts.path.startswith("/files/"):
                    file_id = parts.path.split("/")[2]
                    outer.downloads.append(file_id)
                    if outer.short_body:
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(outer.blobs[file_id]) + 100))
                        self.end_headers()
                        self.wfile.write(outer.blobs[file_id])
                        self.close_connection = True
                        return None
                    return self._send(200, outer.blobs[file_id], "application/octet-stream")
                method = parts.path.rsplit("/", 1)[-1]
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                outer.calls.append((method, query))
                if method in outer.error_for:
                    return self._send(200, json.dumps({"ok": False, "error": outer.error_for[method]}).encode())
                self._send(200, json.dumps({"ok": True, **outer.answer(method, query)}).encode())

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method, query):
        if method == "auth.test":
            return {"team": "T1"}
        if method == "conversations.list":  # two pages, by cursor
            first = query.get("cursor") is None
            return {"channels": self.channels[:2] if first else self.channels[2:],
                    "response_metadata": {"next_cursor": "c2" if first else ""}}
        if method == "conversations.history":
            oldest, latest = float(query["oldest"]), float(query["latest"])
            found = [m for m in self.messages.get(query["channel"], [])
                     if oldest < float(m["ts"]) < latest]
            return {"messages": sorted(found, key=lambda m: m["ts"], reverse=True),
                    "response_metadata": {"next_cursor": ""}}
        if method == "conversations.replies":
            return {"messages": self.replies[query["ts"]], "response_metadata": {"next_cursor": ""}}
        if method == "files.list":
            host = "https://evil.example" if self.foreign_url else f"http://127.0.0.1:{self.port}"
            listed = [{**f, "url_private_download": f"{host}/files/{f['id']}/{f['name']}"}
                      for f in self.files.get(query["channel"], [])]
            return {"files": listed, "paging": {"page": 1, "pages": 1}}
        raise AssertionError(method)

    def close(self):
        self.server.shutdown()


@pytest.fixture
def workspace(tmp_path):
    fake = Workspace()
    secret = tmp_path / "slack.token"
    secret.write_text(TOKEN + "\n")
    fake.secret = str(secret)
    yield fake
    fake.close()


def source(ws, **kw):
    base = f"http://127.0.0.1:{ws.port}"
    return {"bot_token_secret": ws.secret, "api_url": f"{base}/api", "files_url": base, "months": 3, **kw}


def connector(ws, **kw):
    return SlackConnector(**source(ws, **kw), clock=lambda: NOW, sleep=lambda s: None)


def lines(data):
    return [json.loads(line) for line in data.decode().splitlines()]


# gap T99: the channels the app is in, a document per month from the channel's first month,
# closed months with a fixed change token; channels it is not in are counted; files listed
# once however many channels share them; ids in locators, never names.
def test_lists_months_of_member_channels_and_their_files(workspace):
    c = connector(workspace)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == [
        "channels/C001/2026-01.jsonl", "channels/C001/2026-02.jsonl", "channels/C001/2026-03.jsonl",
        "channels/C001/files/F001/notes.txt",
        "channels/G003/2026-02.jsonl", "channels/G003/2026-03.jsonl"]
    assert refs[0].digest == "slack:2026-01:closed" and refs[2].digest == f"slack:2026-03:open:{NOW * 1000}"
    assert c.stats["channels_not_member"] == 1 and c.stats["channels"] == 2
    assert c.stats["files"] == 1  # intro.mp4: a type the extractors cannot read, not listed
    assert not any("general" in r.locator for r in refs)
    assert all(method != "conversations.join" for method, _ in workspace.calls)  # never joins
    picked = connector(workspace, include=["GEN*"], files=False)
    assert [r.locator for r in picked.list_assets()] == [
        "channels/C001/2026-01.jsonl", "channels/C001/2026-02.jsonl", "channels/C001/2026-03.jsonl"]


# gap T99: a month is its messages' text, oldest first, each thread's replies after their
# parent (a late reply too), after the month's count; blank messages and authors left out.
def test_a_month_is_its_messages_and_threads(workspace):
    c = connector(workspace)
    refs = {r.locator: r for r in c.list_assets()}
    assert lines(c.read(refs["channels/C001/2026-02.jsonl"])) == [
        {"messages": 3}, {"text": "Who has the list?"}, {"text": "Sent to reply.person@example.org"},
        {"text": "Late answer, filed with its thread"}]
    history = [q for m, q in workspace.calls if m == "conversations.history"]
    assert history[-1]["oldest"] == f"{calendar.timegm((2026, 2, 1, 0, 0, 0)) - 1}.999999"
    january = c.read(refs["channels/C001/2026-01.jsonl"])
    document = extract(january, "2026-01.jsonl")
    assert "jan.person@example.com" in "\n".join(s.text for s in document.segments)
    quiet = c.read(refs["channels/G003/2026-02.jsonl"])  # no messages: still a document
    assert lines(quiet) == [{"messages": 0}] and extract(quiet, "2026-02.jsonl").segments


# gap T99: a file is downloaded from the file host only, with the token, within the limit.
def test_files_go_only_to_the_file_host(workspace, monkeypatch):
    c = connector(workspace)
    refs = {r.locator: r for r in c.list_assets()}
    assert c.read(refs["channels/C001/files/F001/notes.txt"]) == workspace.blobs["F001"]
    workspace.foreign_url = True
    foreign = {r.locator: r for r in connector(workspace).list_assets()}
    with pytest.raises(AssetReadError, match="read_failed"):
        c.read(foreign["channels/C001/files/F001/notes.txt"])
    assert workspace.downloads == ["F001"]
    big = refs["channels/C001/files/F001/notes.txt"]
    big.metadata["size_bytes"] = 11 * 1024 * 1024
    with pytest.raises(AssetReadError, match="file_size_limit"):
        c.read(big)


@pytest.mark.parametrize("method, error, code", [
    ("auth.test", "invalid_auth", "slack_auth_failed"),
    ("auth.test", "token_revoked", "slack_auth_failed"),
    ("conversations.list", "missing_scope", "slack_missing_scope"),
    ("files.list", "missing_scope", "slack_missing_scope"),
    ("conversations.list", "internal_error", "slack_list_failed"),
])
def test_source_failures_have_fixed_codes(workspace, method, error, code):
    workspace.error_for[method] = error
    with pytest.raises(SourceError) as failure:
        list(connector(workspace).list_assets())
    assert failure.value.code == code and TOKEN not in str(failure.value)


def test_a_wrong_token_unreachable_api_and_plain_http_are_refused(workspace, tmp_path):
    wrong = tmp_path / "wrong"
    wrong.write_text("xoxb-wrong")
    with pytest.raises(SourceError, match="slack_auth_failed"):
        list(connector(workspace, bot_token_secret=str(wrong)).list_assets())
    with pytest.raises(SourceError, match="slack_secret_unreadable"):
        list(connector(workspace, bot_token_secret=str(tmp_path / "missing")).list_assets())
    with pytest.raises(SourceError, match="slack_unreachable"):
        list(SlackConnector(bot_token_secret=workspace.secret, api_url="http://127.0.0.1:9",
                            sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="slack_endpoint_not_https"):
        SlackConnector(bot_token_secret=workspace.secret, api_url="http://slack.com/api")


# gap T99: a channel the app was removed from is that asset's failure, not the source's.
def test_channel_failures_are_the_assets(workspace):
    c = connector(workspace)
    refs = {r.locator: r for r in c.list_assets()}
    workspace.error_for["conversations.history"] = "not_in_channel"
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.read(refs["channels/C001/2026-03.jsonl"])
    workspace.error_for["conversations.history"] = "channel_not_found"
    with pytest.raises(AssetReadError, match="asset_vanished"):
        c.read(refs["channels/C001/2026-03.jsonl"])
    workspace.error_for["conversations.history"] = "account_inactive"
    with pytest.raises(SourceError, match="slack_auth_failed"):
        c.read(refs["channels/C001/2026-03.jsonl"])


@pytest.mark.parametrize("field, value", [
    ("api_url", "http://slack.com/api"), ("files_url", "http://files.slack.com"),
    ("months", 0), ("months", 121), ("bot_token_secret", None),
])
def test_bad_job_fields_are_refused(workspace, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "chat", "source": {
            "kind": "slack", **source(workspace), field: value}})


def test_the_saved_form_is_a_bot_token_and_reading_options():
    form, credentials = saved.parse("slack", {"include": ["support-*"], "months": 6},
                                    {"bot_token": "xoxb-x"})
    source_fields, secret_fields = saved._source("slack", form, credentials)
    assert source_fields == {"kind": "slack", "include": ["support-*"], "exclude": [],
                             "months": 6, "files": True}
    assert secret_fields == {"bot_token_secret": "xoxb-x"}
    assert saved.bound_fields("slack") == set()
    assert [m.id for m in saved.METHODS["slack"]] == ["internal_app"]
    with pytest.raises(saved.SavedSourceError):
        saved.parse("slack", {"months": 500}, {"bot_token": "xoxb-x"})


# gap T99: Test Connection, then whole runs: findings in a closed month and a shared file; the
# second run reads only the open month again; no channel name or value is stored anywhere.
def test_a_slack_job_reads_closed_months_once(workspace, tmp_path, monkeypatch):
    clock = [NOW]
    monkeypatch.setattr("pii_app.connectors.slack.time.time", lambda: clock[0])
    job = Job.model_validate({"version": 1, "name": "chat", "source": {
        "kind": "slack", **source(workspace), "include": ["general"]}})
    assert probe_source(build_connector(job, None))["status"] == "ok"
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=Settings(provider="none", ocr=False), config=config)
    try:
        first = run()
        assert first.status == "completed", first.summary
        source_id = store.ensure_source(job.name, "slack")
        emails = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert len(emails) == 3  # January, February's thread, the shared file
        clock[0] = NOW + 3600  # an hour on: March is still open, so it is read again
        second = run()
        assert second.status == "completed", second.summary
        assert second.summary["assets"] == {"skipped_unchanged": 3, "scanned": 1}  # Jan, Feb, the file
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("general", "jan.person@example.com", "Who has the list"):
            assert kept_out not in stored
    finally:
        store.close()


# gap T135 (infra T5): a shared file past one read's limit, of a type the streaming extractor
# takes, is read in parts through the encrypted spool; other types are still refused without a
# download; a download that breaks off is refused, never a shorter file.
def test_a_large_shared_file_is_read_in_parts_in_a_run(workspace, tmp_path, monkeypatch):
    import tempfile

    from pii_app.connectors import slack
    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr("pii_app.connectors.slack.time.time", lambda: NOW)
    for module in (core, slack):
        monkeypatch.setattr(module, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    big = ("name,email\n" + "".join(f"Person {n},person{n}@example.com\n"
                                    for n in range(300))).encode()
    workspace.blobs.update({"F010": big, "F011": b"PK" + b"\x00" * 5_000})
    workspace.files["C001"] = [
        {"id": "F010", "name": "contacts.csv", "size": len(big), "created": NOW - 100},
        {"id": "F011", "name": "contacts.docx", "size": 5_002, "created": NOW - 100}]
    job = Job.model_validate({"version": 1, "name": "chat", "source": {
        "kind": "slack", **source(workspace), "include": ["general"]}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                          settings=Settings(provider="none", ocr=False),
                          config=RunnerConfig(60, 120, 300))
        assert outcome.status == "partial" and outcome.summary["failures"] == {"file_size_limit": 1}
        source_id = store.ensure_source("chat", "slack")
        assets = {a.locator.rsplit("/", 1)[-1]: a for a in store.assets_for_source(source_id)}
        streamed = assets["contacts.csv"]
        assert streamed.coverage == "full" and streamed.asset_metadata["read_in_parts"] > 3
        emails = [f for f in store.findings_for_source(source_id)
                  if f.asset_id == streamed.id and f.entity == "EMAIL"]
        assert len(emails) == 300
        assert assets["contacts.docx"].coverage == "failed:file_size_limit"
        assert workspace.downloads == ["F010"]  # the docx was never downloaded
        assert list(spools.iterdir()) == []
    finally:
        store.close()


def test_a_shared_file_download_that_breaks_off_is_refused(workspace):
    c = connector(workspace)
    refs = {r.locator: r for r in c.list_assets()}
    workspace.short_body = True
    with pytest.raises(SourceError, match="slack_unreachable"):
        c.read(refs["channels/C001/files/F001/notes.txt"])  # never the shorter file
    month = next(r for locator, r in refs.items() if "/files/" not in locator)
    with pytest.raises(AssetReadError, match="read_failed"):
        b"".join(c.stream(month))  # a channel's month is built, never streamed
