"""Microsoft 365 Mail connector (gap T63) against a local fake of Graph's token endpoint and
mail API: only the listed mailboxes; each message read whole as MIME, its bodies and
attachments scanned as an .eml is. Synthetic data only."""

import json
import secrets
import threading
from datetime import UTC, datetime
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.m365mail import M365MailConnector
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
TOKEN = "tok-" + "m" * 20


def _mime(n: int) -> bytes:
    message = EmailMessage()
    message["From"] = "payroll@contoso.example"
    message["To"] = "hr@contoso.example"
    message["Subject"] = f"Update {n}"
    message.set_content(f"Please call Asha on 555-123-4567. Ref {n}.")
    message.add_attachment(b"name,email\nRavi,ravi.k@example.com\n", maintype="text",
                           subtype="csv", filename="staff.csv")
    return bytes(message)


class Graph:
    """Two mailboxes: hr (three messages, two pages) and alex (one); others are missing."""

    def __init__(self):
        self.boxes = {"hr@contoso.example": {f"m{n}": _mime(n) for n in range(1, 4)},
                      "alex@contoso.example": {"m9": _mime(9)}}
        self.listed, self.queries, self.read = [], [], []
        self.bad_secret = self.forbid = self.foreign_next = False
        self.grants: list[str] = []  # web W44: the token grant each request used
        # gap T117 S9c: folders and their delta feeds
        self.folder_of: dict[str, str] = {"m3": "archive"}  # message -> folder (else inbox)
        self.folder_changes: dict[str, list] = {}  # mailbox -> folder feed items after t=f1
        self.message_changes: dict[tuple, list] = {}  # (mailbox, folder) -> items after t=m1
        self.feeds_gone = False  # every feed link expired (410)
        self.feed_calls: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if outer.bad_secret or "client_secret=s3cret" not in body:
                    return self._send(401, {"error": "invalid_client"})
                grant = "refresh_token" if "grant_type=refresh_token" in body else "client_credentials"
                outer.grants.append(grant)
                if grant == "refresh_token" and "refresh_token=rt-ok" not in body:
                    return self._send(400, {"error": "invalid_grant"})
                self._send(200, {"access_token": TOKEN, "expires_in": 3599})

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(401, {})
                parts = urlsplit(self.path)
                segments = parts.path.split("/")  # "", v1.0, users, <box>, messages[, id, $value]
                box = segments[3] if len(segments) > 3 else ""
                box = box.replace("%40", "@")
                if outer.forbid:
                    return self._send(403, {"error": {"code": "ErrorAccessDenied"}})
                if box not in outer.boxes:
                    return self._send(404, {"error": {"code": "ErrorInvalidUser"}})
                messages = outer.boxes[box]
                query = parse_qs(parts.query)
                base = f"http://127.0.0.1:{outer.port}/v1.0/users/{quote(box)}/mailFolders"
                if segments[4:] == ["mailFolders", "delta"]:  # gap T117 S9c: the folder feed
                    outer.feed_calls.append("folders")
                    token = query.get("t", [""])[0]
                    if token and outer.feeds_gone:
                        return self._send(410, {"error": {"code": "SyncStateNotFound"}})
                    value = ([{"id": "inbox"}, {"id": "archive"}] if not token
                             else outer.folder_changes.get(box, []))
                    return self._send(200, {"value": value,
                                            "@odata.deltaLink": f"{base}/delta?t=f1"})
                if len(segments) == 8 and segments[4] == "mailFolders" and segments[6:] == [
                        "messages", "delta"]:
                    folder, token = segments[5], query.get("t", [""])[0]
                    outer.feed_calls.append(f"messages:{folder}")
                    if token and outer.feeds_gone:
                        return self._send(410, {"error": {"code": "SyncStateNotFound"}})
                    if token:
                        value = outer.message_changes.get((box, folder), [])
                        return self._send(200, {"value": value, "@odata.deltaLink":
                                                f"{base}/{folder}/messages/delta?t=m1"})
                    ids = sorted(i for i in messages if outer.folder_of.get(i, "inbox") == folder)
                    start = int(query.get("skip", ["0"])[0])
                    value = [{"id": i, "changeKey": f"ck-{i}",
                              "lastModifiedDateTime": "2026-11-01T00:00:00Z",
                              "receivedDateTime": "2026-11-01T09:00:00Z"}
                             for i in ids[start:start + 2]]
                    answer = {"value": value}
                    if start + 2 < len(ids):
                        answer["@odata.nextLink"] = f"{base}/{folder}/messages/delta?skip={start + 2}"
                    else:
                        answer["@odata.deltaLink"] = f"{base}/{folder}/messages/delta?t=m1"
                    return self._send(200, answer)
                if len(segments) == 7 and segments[6] == "$value":
                    outer.read.append((box, segments[5]))
                    if segments[5] not in messages:
                        return self._send(404, {})
                    return self._send(200, messages[segments[5]], "message/rfc822")
                outer.listed.append(box)
                outer.queries.append(query)
                ids = sorted(messages)
                start = int(query.get("skip", ["0"])[0])
                page = ids[start:start + 2]
                value = [{"id": i, "changeKey": f"ck-{i}", "lastModifiedDateTime": "2026-11-01T00:00:00Z",
                          "receivedDateTime": "2026-11-01T09:00:00Z"} for i in page]
                answer = {"value": value}
                if start + 2 < len(ids):
                    host = "https://evil.example" if outer.foreign_next else f"http://127.0.0.1:{outer.port}"
                    answer["@odata.nextLink"] = (f"{host}/v1.0/users/{quote(box)}/messages?"
                                                 f"skip={start + 2}")
                self._send(200, answer)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def graph(tmp_path):
    fake = Graph()
    secret = tmp_path / "client.secret"
    secret.write_text("s3cret\n")
    fake.secret = str(secret)
    yield fake
    fake.server.shutdown()


def source(graph, **kw):
    return {"tenant_id": "t1", "client_id": "c1", "client_secret_secret": graph.secret,
            "mailboxes": ["hr@contoso.example"], "graph_url": f"http://127.0.0.1:{graph.port}/v1.0",
            "authority": f"http://127.0.0.1:{graph.port}", **kw}


def connector(graph, **kw):
    return M365MailConnector(**source(graph, **kw), sleep=lambda s: None)


# gap T63: only the listed mailboxes, every page; each message is an .eml asset read as MIME.
def test_lists_only_the_listed_mailboxes(graph):
    c = connector(graph)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == [f"hr@contoso.example/m{n}" for n in range(1, 4)]
    assert set(graph.listed) == {"hr@contoso.example"}  # alex's mailbox never touched
    assert all(r.filename == "message.eml" and r.digest.startswith("ck-") for r in refs)
    assert all(set(r.metadata) <= {"message_id", "modified_ms"} for r in refs)  # never the address
    assert b"staff.csv" in c.read(refs[0])
    assert graph.read == [("hr@contoso.example", "m1")]


def test_since_days_reads_only_recent_messages(graph):
    now = datetime(2026, 11, 23, tzinfo=UTC)
    c = M365MailConnector(**source(graph, since_days=30), sleep=lambda s: None, now=lambda: now)
    list(c.list_assets())
    assert graph.queries[0]["$filter"] == ["receivedDateTime ge 2026-10-24T00:00:00Z"]


@pytest.mark.parametrize("change, code", [
    ({"mailboxes": ["nobody@contoso.example"]}, "m365mail_mailbox_missing"),
    ("forbid", "m365mail_access_denied"),
    ("bad_secret", "m365mail_auth_failed"),
    ("foreign_next", "m365mail_list_failed"),  # the token stays on Graph
])
def test_mailbox_failures_have_fixed_codes(graph, change, code):
    if isinstance(change, str):
        setattr(graph, change, True)
        change = {}
    with pytest.raises(SourceError) as error:
        list(connector(graph, **change).list_assets())
    assert error.value.code == code


def test_a_message_over_the_limit_is_refused_not_cut(graph, monkeypatch):
    import pii_app.connectors.m365mail as mod

    monkeypatch.setattr(mod, "MAX_BYTES", 100)
    c = connector(graph)
    ref = next(iter(c.list_assets()))
    with pytest.raises(AssetReadError) as error:
        c.read(ref)
    assert error.value.code == "file_size_limit"


# gap T63: a job finds what bodies and attachments hold, by where it was (body or attachment);
# unchanged messages are skipped on the next run.
def test_a_job_scans_bodies_and_attachments(graph, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "hr-mail", "full_rescan_every": 1000,
                              "source": {"kind": "m365mail", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    first = run_job(job, **kwargs)
    assert first.status == "completed", first.summary
    source_id = store.ensure_source("hr-mail", "m365mail")
    found = {(f.entity, f.structural_path) for f in store.findings_for_source(source_id)}
    assert ("PHONE", "") in found  # the body: free text has no structural path
    assert ("EMAIL", "eml/attachment/1/csv/email") in found  # the attached CSV's column
    assert run_job(job, **kwargs).summary["assets"]["skipped_unchanged"] == 3
    store.close()


def test_plain_http_endpoints_are_refused(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: m\nsource: {kind: m365mail, tenant_id: t, client_id: c, "
                    "client_secret_secret: x, mailboxes: [a@b.c], graph_url: 'http://graph.example/v1.0'}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# web W44: mail someone signed in to is read with their refresh token (delegated); a revoked one
# fails with the connector's auth code, never as zero findings.
def test_a_signed_in_mailbox_reads_with_its_refresh_token(graph, tmp_path):
    from pii_app.connectors.base import SourceError

    token = tmp_path / "refresh.token"
    token.write_text("rt-ok\n")
    assert list(connector(graph, refresh_token_secret=str(token)).list_assets())
    assert graph.grants == ["refresh_token"]
    token.write_text("rt-revoked")
    with pytest.raises(SourceError) as error:
        list(connector(graph, refresh_token_secret=str(token)).list_assets())
    assert error.value.code == "m365mail_auth_failed"


# gap T117 S9c: with changes: delta, mail is listed through Graph's delta feeds (folders', then
# each folder's messages'); a changes run reads what is new or changed and marks gone what the
# feed removed, a deleted folder's messages too; mailboxes are never kept in the checkpoint.
@pytest.fixture
def mail_run(graph, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "hr-mail", "changes": "delta",
                              "changes_every_minutes": 30, "full_rescan_every": 1000,
                              "source": {"kind": "m365mail", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    yield store, (lambda **more: run_job(job, **kwargs, **more))
    store.close()


def mail_held(store):
    source_id = store.ensure_source("hr-mail", "m365mail")
    gone = store.unlisted_asset_ids(source_id)
    rows = store.asset_metadata_of(source_id)
    with store.engine.connect() as conn:
        every = conn.execute(store_mod.assets.select().where(
            store_mod.assets.c.source_id == source_id)).all()
    assert len(rows) == len(every) - len(gone)
    return {r.asset_metadata["message_id"]: r.id not in gone for r in every}


def test_mail_changes_read_new_messages_and_mark_removed_ones_gone(mail_run, graph):
    store, run = mail_run
    assert run().status == "completed"
    assert set(graph.feed_calls) == {"folders", "messages:inbox", "messages:archive"}
    assert graph.listed == []  # the plain /messages listing is not used
    assert mail_held(store) == {"m1": True, "m2": True, "m3": True}
    state = store.change_checkpoint(store.ensure_source("hr-mail", "m365mail"))
    assert "contoso" not in json.dumps(state) and "hr%40" not in json.dumps(state)
    graph.boxes["hr@contoso.example"]["m4"] = _mime(4)
    graph.message_changes[("hr@contoso.example", "inbox")] = [
        {"id": "m2", "@removed": {"reason": "deleted"}},
        {"id": "m4", "changeKey": "ck-m4", "lastModifiedDateTime": "2026-12-01T00:00:00Z",
         "receivedDateTime": "2026-12-01T09:00:00Z"}]
    changes = run(delta=True)
    assert changes.status == "changes" and changes.summary["changes"] == {"read": 1, "removed": 1}
    assert changes.summary["new_findings"] > 0
    assert mail_held(store) == {"m1": True, "m2": False, "m3": True, "m4": True}


def test_a_deleted_mail_folder_takes_its_messages_with_it(mail_run, graph):
    store, run = mail_run
    run()
    graph.folder_changes["hr@contoso.example"] = [{"id": "archive", "@removed": {"reason": "deleted"}}]
    assert run(delta=True).summary["changes"] == {"read": 0, "removed": 1}
    assert mail_held(store) == {"m1": True, "m2": True, "m3": False}


def test_expired_mail_feeds_wait_for_a_full_run(mail_run, graph):
    store, run = mail_run
    run()
    graph.feeds_gone = True
    expired = run(delta=True)
    assert (expired.status, expired.summary["error"]) == ("failed", "m365mail_changes_expired")
    assert store.change_checkpoint(store.ensure_source("hr-mail", "m365mail")) is None
    assert all(mail_held(store).values())


# gap T117 S9c2: a feed's link is kept without its mailbox's address, whatever case Graph gives
# it in and as a path segment or a key; a link that still names it is never kept.
def test_a_feeds_link_is_kept_without_its_mailbox_in_any_form(graph):
    from pii_app.connectors.base import SourceError

    c = connector(graph)
    base = f"http://127.0.0.1:{graph.port}/v1.0"
    for given in (f"{base}/users/HR@Contoso.Example/mailFolders/delta?t=1",
                  f"{base}/users/hr%40contoso.example/mailFolders/delta?t=1",
                  f"{base}/users('HR%40contoso.example')/mailFolders/delta?t=1"):
        kept = c._strip(given, "hr@contoso.example")
        assert "contoso" not in kept.lower()
        restored = c._restore(kept, "hr@contoso.example")
        assert restored.lower().replace("%40", "@") == given.lower().replace("%40", "@")
    with pytest.raises(SourceError) as error:  # named again in its query: never kept
        c._strip(f"{base}/users/x/mailFolders/delta?u=HR%40contoso.example", "hr@contoso.example")
    assert error.value.code == "m365mail_changes_failed"
