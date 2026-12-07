"""Google Drive connector (gap T55) against a local fake of Google's token endpoint and
the Drive API v3. The fake checks the service account's signed JWT with the key's public
half. Synthetic data only."""

import base64
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.gdrive import SCOPE, GoogleDriveConnector
from pii_app.extract.core import MAX_BYTES
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

TOKEN = "ya29." + "x" * 30
DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"
SLIDES = "application/vnd.google-apps.presentation"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _file(id_, name, mime="text/plain", content=b"", **extra):
    return {"id": id_, "name": name, "mimeType": mime, "modifiedTime": "2026-11-01T10:00:00.000Z",
            "content": content, **({"size": str(len(content)), "md5Checksum": f"md5-{id_}"}
                                   if not mime.startswith("application/vnd.google-apps.") else
                                   {"version": "7"}), **extra}


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Drive:
    """The fake: folders by id, their children, and switches for failures."""

    def __init__(self):
        self.tree = {
            "root": [
                _file("n1", "notes.txt", content=b"Write to asha.rao@example.com\n"),
                _file("d1", "report", DOC), _file("s1", "budget", SHEET),
                _file("p1", "deck", SLIDES), _file("f1", "survey.csv", "application/vnd.google-apps.form"),
                _file("x1", "tool.exe", "application/octet-stream", b"MZ"),
                _file("k1", "link", "application/vnd.google-apps.shortcut"),
                _file("sl1", "a/b.txt", content=b"slash"),
                _file("g1", "big.csv", "text/csv", b"", size=str(MAX_BYTES + 1)),
                _file("bad'id", "odd.txt", content=b"never"),
                {"id": "h1", "name": "HR", "mimeType": "application/vnd.google-apps.folder"},
            ],
            "h1": [
                _file("c1", "staff.csv", "text/csv", b"name,email\nRavi,ravi@example.org\n"),
                _file("c2", "staff.csv", "text/csv", b"name\nSam\n"),
                _file("z1", "secret.txt", content=b"locked"),
                {"id": "h1", "name": "HR again", "mimeType": "application/vnd.google-apps.folder"},
            ],
        }
        self.claims, self.list_params, self.downloads = [], [], []
        self.tokens_issued = 0
        self.bad_key = self.reject_next_get = self.throttle_once = False
        # gap T117 S9c3: the changes feed: two pages from token 100, then 102 to start from
        self.changes: list[dict] = []
        self.changes_gone = False
        self.changes_asked: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body, headers=None, raw=False):
                data = body if raw else json.dumps(body).encode()
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # the token endpoint
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                if self.path == "/token" and form.get("grant_type") == ["refresh_token"]:
                    # web W43c: a person signed in with Google (an OAuth client)
                    if form.get("refresh_token") != ["rt-ok"] or form.get("client_secret") != ["cs"] \
                            or form.get("client_id") != ["web-client"]:
                        return self._send(400, {"error": "invalid_grant"})
                    outer.tokens_issued += 1
                    answer = {"access_token": TOKEN, "expires_in": 3599}
                    if getattr(outer, "rotate_to", None):  # web W43d
                        answer["refresh_token"] = outer.rotate_to
                    return self._send(200, answer)
                if self.path != "/token" or outer.bad_key or form.get("grant_type") != [
                        "urn:ietf:params:oauth:grant-type:jwt-bearer"]:
                    return self._send(400, {"error": "invalid_grant"})
                head, body, signature = form["assertion"][0].split(".")
                KEY.public_key().verify(_unb64(signature), f"{head}.{body}".encode(),
                                        padding.PKCS1v15(), hashes.SHA256())  # raises if forged
                assert json.loads(_unb64(head)) == {"alg": "RS256", "typ": "JWT", "kid": "kid-1"}
                outer.claims.append(json.loads(_unb64(body)))
                outer.tokens_issued += 1
                self._send(200, {"access_token": TOKEN, "expires_in": 3599, "token_type": "Bearer"})

            def do_GET(self):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(401, {})
                if outer.reject_next_get:  # the token was revoked early
                    outer.reject_next_get = False
                    return self._send(401, {})
                if parts.path == "/drive/v3/changes/startPageToken":  # gap T117 S9c3
                    return self._send(200, {"startPageToken": "100"})
                if parts.path == "/drive/v3/changes":
                    outer.changes_asked.append(query["pageToken"])
                    if outer.changes_gone:
                        return self._send(400, {"error": {"message": "Invalid Value"}})
                    half = len(outer.changes) // 2
                    if query["pageToken"] == "100":
                        return self._send(200, {"changes": outer.changes[:half],
                                                "nextPageToken": "101"})
                    return self._send(200, {"changes": outer.changes[half:],
                                            "newStartPageToken": "102"})
                if parts.path == "/drive/v3/files":
                    if outer.throttle_once:
                        outer.throttle_once = False
                        return self._send(429, {}, {"Retry-After": "3"})
                    outer.list_params.append(query)
                    folder = re.fullmatch(r"'([A-Za-z0-9_-]+)' in parents and trashed = false",
                                          query["q"]).group(1)
                    folder = "root" if folder == "R00T" else folder  # the root's real id
                    if folder not in outer.tree:
                        return self._send(404, {})
                    start = int(query.get("pageToken", "0"))
                    page = [{k: v for k, v in item.items() if k != "content"}
                            for item in outer.tree[folder][start:start + 4]]
                    more = start + 4 < len(outer.tree[folder])
                    return self._send(200, {"files": page, **({"nextPageToken": str(start + 4)}
                                                              if more else {})})
                match = re.fullmatch(r"/drive/v3/files/([^/]+)(/export)?", parts.path)
                if match:
                    file_id, export = match.groups()
                    if query.get("fields") == "id":  # gap T117 S9c3: a folder's real id
                        return self._send(200, {"id": "R00T" if file_id == "root" else file_id})
                    outer.downloads.append((file_id, query.get("mimeType") if export else
                                            query.get("alt")))
                    if file_id == "z1":
                        return self._send(403, {})
                    item = next((i for items in outer.tree.values() for i in items
                                 if i["id"] == file_id), None)
                    if item is None:
                        return self._send(404, {})
                    data = item.get("content") or f"exported {file_id}".encode()
                    return self._send(200, data, raw=True)
                return self._send(404, {})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def drive(tmp_path):
    fake = Drive()
    pem = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    key_file = tmp_path / "service-account.json"
    key_file.write_text(json.dumps({"type": "service_account", "client_email": "scanner@proj.iam.example",
                                    "private_key": pem, "private_key_id": "kid-1"}))
    fake.key_file = str(key_file)
    yield fake
    fake.close()


def source(drive, **kw):
    return {"credentials_secret": drive.key_file, "api_url": f"http://127.0.0.1:{drive.port}",
            "token_url": f"http://127.0.0.1:{drive.port}/token", **kw}


def connector(drive, **kw):
    return GoogleDriveConnector(**source(drive, **kw), sleep=lambda s: None)


# gap T55: every file under the folder, subfolders included; Google files get the extension
# of their export; Forms, shortcuts, unsupported types and odd ids are left out; a folder seen
# twice is read once; "/" in a name and a second file of one name are made unique.
def test_lists_files_exports_and_unique_names(drive):
    drive.throttle_once = True
    waits = []
    c = GoogleDriveConnector(**source(drive), sleep=waits.append)
    refs = {r.locator: r for r in c.list_assets()}
    assert set(refs) == {"notes.txt", "report.docx", "budget.xlsx", "deck.pdf", "a_b.txt",
                         "big.csv", "HR/staff.csv", "HR/staff~c2.csv", "HR/secret.txt"}
    assert refs["HR/staff~c2.csv"].filename == "staff~c2.csv"
    assert refs["notes.txt"].digest == "md5-n1:30" and refs["report.docx"].digest.startswith("v7:")
    assert refs["report.docx"].metadata["export_mime"].endswith("wordprocessingml.document")
    assert refs["deck.pdf"].metadata["export_mime"] == "application/pdf"
    assert refs["notes.txt"].metadata["modified_ms"] == 1793527200000
    assert c.stats["skipped_unsupported"] == 3  # the Form, tool.exe and the odd id
    assert c.stats["shortcuts_skipped"] == 1
    assert waits == [3.0] and c.stats["throttled_retries"] == 1
    assert [p.get("pageToken") for p in drive.list_params if "'root'" in p["q"]] == [None, "4", "8"]
    assert all(p["supportsAllDrives"] == "true" and "driveId" not in p for p in drive.list_params)
    picked = connector(drive, include=["HR/**"], exclude=["**/secret*"])
    assert sorted(r.locator for r in picked.list_assets()) == ["HR/staff.csv", "HR/staff~c2.csv"]


# gap T55: the service account's JWT: its email, the read-only scope, the token URL as
# audience, an hour's life, and the delegated user only when one is set.
def test_the_token_request_is_a_signed_service_account_jwt(drive):
    list(connector(drive).list_assets())
    [claims] = drive.claims
    assert claims["iss"] == "scanner@proj.iam.example" and claims["scope"] == SCOPE
    assert claims["aud"] == f"http://127.0.0.1:{drive.port}/token"
    assert claims["exp"] - claims["iat"] == 3600 and "sub" not in claims
    list(connector(drive, subject="dpo@example.com").list_assets())
    assert drive.claims[1]["sub"] == "dpo@example.com"


# gap T55: files are downloaded, Google files exported to the format their name says; a
# file over the limit is never downloaded; a refused file is that asset's failure.
def test_reads_downloads_and_exports(drive):
    c = connector(drive)
    refs = {r.locator: r for r in c.list_assets()}
    assert b"asha.rao@example.com" in c.read(refs["notes.txt"])
    assert c.read(refs["budget.xlsx"]) == b"exported s1"
    assert ("n1", "media") in drive.downloads
    assert ("s1", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet") in drive.downloads
    with pytest.raises(AssetReadError) as error:
        c.read(refs["big.csv"])
    assert error.value.code == "file_size_limit" and not any(d[0] == "g1" for d in drive.downloads)
    with pytest.raises(AssetReadError) as error:
        c.read(refs["HR/secret.txt"])
    assert error.value.code == "permission_denied"


# gap T55: one token for many calls; a token revoked early is replaced once.
def test_a_token_is_reused_and_a_revoked_one_replaced_once(drive):
    c = connector(drive)
    refs = list(c.list_assets())
    assert drive.tokens_issued == 1
    drive.reject_next_get = True
    c.read(next(r for r in refs if r.locator == "notes.txt"))
    assert drive.tokens_issued == 2


# gap T55: a shared drive is listed from its root, with the shared-drive parameters.
def test_a_shared_drive_starts_at_its_root(drive):
    drive.tree["0AbcSharedDrive"] = drive.tree.pop("root")
    refs = list(connector(drive, drive_id="0AbcSharedDrive").list_assets())
    assert "notes.txt" in {r.locator for r in refs}
    assert all(p["corpora"] == "drive" and p["driveId"] == "0AbcSharedDrive"
               for p in drive.list_params)


@pytest.mark.parametrize("break_it, code", [
    (lambda d: setattr(d, "key_file", d.key_file + ".missing"), "gdrive_credentials_unreadable"),
    (lambda d: open(d.key_file, "w").write("not json"), "gdrive_credentials_invalid"),
    (lambda d: open(d.key_file, "w").write(json.dumps({"client_email": "a@b"})),
     "gdrive_credentials_invalid"),
    (lambda d: open(d.key_file, "w").write(json.dumps(
        {"client_email": "a@b", "private_key": "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"})),
     "gdrive_credentials_invalid"),
    (lambda d: setattr(d, "bad_key", True), "gdrive_auth_failed"),
    (lambda d: d.tree.pop("root"), "gdrive_folder_missing"),
])
def test_source_failures_have_fixed_codes(drive, break_it, code):
    break_it(drive)
    with pytest.raises(SourceError) as error:
        list(connector(drive).list_assets())
    assert error.value.code == code
    assert "BEGIN" not in str(error.value) and TOKEN not in str(error.value)


def test_unreachable_google_and_plain_http_are_refused(drive):
    with pytest.raises(SourceError) as error:
        list(GoogleDriveConnector(credentials_secret=drive.key_file, api_url="http://127.0.0.1:9",
                                  token_url="http://127.0.0.1:9/token", sleep=lambda s: None)
             .list_assets())
    assert error.value.code == "gdrive_unreachable"
    with pytest.raises(SourceError) as error:
        GoogleDriveConnector(credentials_secret=drive.key_file, api_url="http://www.googleapis.com")
    assert error.value.code == "gdrive_endpoint_not_https"


@pytest.mark.parametrize("field, value", [
    ("folder_id", "abc' or 'x"), ("drive_id", "a/b"), ("subject", "not an email"),
    ("api_url", "http://www.googleapis.com"), ("token_url", "http://oauth2.googleapis.com/token"),
])
def test_bad_job_fields_are_refused(drive, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "drive", "source": {
            "kind": "gdrive", **source(drive), field: value}})


# gap T55: a whole run: findings in a file, a refused file makes it partial, and the next run
# skips what has not changed.
def test_a_drive_job_runs_and_skips_unchanged_files(drive, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    keyring = load_keyring(str(ring))
    job = Job.model_validate({"version": 1, "name": "team-drive", "full_rescan_every": 1000,
                              "source": {"kind": "gdrive", **source(drive),
                                         "include": ["*.txt", "HR/*.csv", "HR/*.txt"]}})
    assert isinstance(build_connector(job, keyring), GoogleDriveConnector)
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=keyring,
                  settings=Settings(provider="none", ocr=False),
                  config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                      claim_ttl_seconds=300))
    try:
        first = run_job(job, **kwargs)
        assert first.status == "partial" and first.summary["failures"] == {"permission_denied": 1}
        source_id = store.ensure_source(job.name, "gdrive")
        entities = {f.entity for f in store.findings_for_source(source_id)}
        assert "EMAIL" in entities
        downloads = len(drive.downloads)
        second = run_job(job, **kwargs)
        assert second.summary["assets"]["skipped_unchanged"] == 4
        assert [d[0] for d in drive.downloads[downloads:]] == ["z1"]  # only the refused one again
    finally:
        store.close()


# web W43c: a Drive someone signed in to with Google reads with their refresh token (no service
# account); a revoked one fails with the auth code. A job names a key or a client, never both.
def test_a_signed_in_drive_uses_its_refresh_token(drive, tmp_path):
    secret, token = tmp_path / "client.secret", tmp_path / "refresh.token"
    secret.write_text("cs")
    token.write_text("rt-ok")
    signed_in = {**source(drive), "credentials_secret": None, "client_id": "web-client",
                 "client_secret_secret": str(secret), "refresh_token_secret": str(token)}
    assert list(GoogleDriveConnector(**signed_in, sleep=lambda s: None).list_assets())
    assert drive.claims == []  # no service-account assertion was made
    token.write_text("rt-revoked")
    with pytest.raises(SourceError) as error:
        list(GoogleDriveConnector(**signed_in, sleep=lambda s: None).list_assets())
    assert error.value.code == "gdrive_auth_failed"
    for bad in ({**signed_in, "credentials_secret": drive.key_file},   # both
                {**signed_in, "refresh_token_secret": None}):          # half a client
        with pytest.raises(ValueError):
            Job.model_validate({"version": 1, "name": "d", "source": {"kind": "gdrive", **bad}})


# web W43d: a Google refresh token replaced by Google (rare) is written back to memory too.
def test_a_rotated_google_token_is_written_back(drive, tmp_path):
    from pii_app.connectors.base import read_secret, secrets_in_memory

    drive.rotate_to = "rt-ok-next"
    secret = tmp_path / "client.secret"
    secret.write_text("cs")
    with secrets_in_memory({"rt": "rt-ok"}) as refs:
        signed_in = {**source(drive), "credentials_secret": None, "client_id": "web-client",
                     "client_secret_secret": str(secret), "refresh_token_secret": refs["rt"]}
        assert list(GoogleDriveConnector(**signed_in, sleep=lambda s: None).list_assets())
        assert read_secret(refs["rt"], "x") == "rt-ok-next"


# --- gap T116: a file past one read's limit, streamed through the encrypted spool ------------


def big_csv(count=400):
    return ("name,email\n" + "".join(f"Person {n},person{n}@example.com\n"
                                     for n in range(count))).encode()


def small_limits(monkeypatch, tmp_path):
    """One read's limit 4,000 bytes, parts of about 3,000 characters; the spools in a folder of
    the test's own, so it can be seen empty after the run."""
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    return spools


def run_streamed(tmp_path, job):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                      settings=Settings(provider="none", ocr=False),
                      config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                          claim_ttl_seconds=300))
    return outcome, store


def streamed_asset(store, job, name):
    """The asset, and how many distinct emails were found in it."""
    source_id = store.ensure_source(job.name, job.source.kind)
    asset = next(a for a in store.assets_for_source(source_id) if a.locator.endswith(name))
    emails = {f.value_digest for f in store.findings_for_source(source_id)
              if f.asset_id == asset.id and f.entity == "EMAIL"}
    return asset, len(emails)


def assert_read_in_parts(asset, emails, spools):
    meta = asset.asset_metadata
    assert asset.coverage == "full" and meta["read_streamed"] and meta["snapshot"] is True
    assert meta["read_in_parts"] > 3 and emails == 400
    assert list(spools.iterdir()) == []  # the spool is gone


def test_a_large_file_is_streamed_and_one_not_its_listed_size_fails(drive, tmp_path, monkeypatch):
    spools = small_limits(monkeypatch, tmp_path)
    drive.tree["root"].append(_file("b2", "people.csv", "text/csv", big_csv()))
    j = Job.model_validate({"version": 1, "name": "team-drive", "source": {
        "kind": "gdrive", **source(drive), "include": ["people.csv", "big.csv"]}})
    outcome, store = run_streamed(tmp_path, j)
    # big.csv is listed past 10 MiB and downloads 11 bytes: never read as a shorter file
    assert outcome.summary["failures"] == {"asset_size_changed": 1}
    assert_read_in_parts(*streamed_asset(store, j, "people.csv"), spools)
    store.close()


# gap T117 S9c3: with changes: delta, a full run takes Drive's start page token and a map of its
# folders (ids and keyed name digests); a changes run reads changes.list from it: changed and new
# files read under their paths, removed ones gone, a renamed folder listed again, a second file of
# one name named as a full listing names it, a token Drive refuses waits for the full run.
FOLDER = "application/vnd.google-apps.folder"


@pytest.fixture
def drive_run(drive, tmp_path):
    drive.tree = {
        "root": [_file("n1", "notes.txt", content=b"Write to asha.rao@example.com\n"),
                 {"id": "h1", "name": "HR", "mimeType": FOLDER}],
        "h1": [_file("c1", "staff.csv", "text/csv", b"name,email\nRavi,ravi@example.org\n"),
               {"id": "h2", "name": "Old", "mimeType": FOLDER}],
        "h2": [_file("o1", "old.txt", content=b"call 555-0100\n")],
    }
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "team-drive", "changes": "delta",
                              "changes_every_minutes": 30, "full_rescan_every": 1000,
                              "source": {"kind": "gdrive", **source(drive)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=Settings(provider="none", ocr=False),
                  config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                      claim_ttl_seconds=300))
    yield store, (lambda **more: run_job(job, **kwargs, **more))
    store.close()


def drive_held(store):
    source_id = store.ensure_source("team-drive", "gdrive")
    gone = store.unlisted_asset_ids(source_id)
    with store.engine.connect() as conn:
        rows = conn.execute(store_mod.assets.select().where(
            store_mod.assets.c.source_id == source_id)).all()
    return {r.locator: r.id not in gone for r in rows}


def change(file_id, name=None, parent=None, mime="text/plain", removed=False, trashed=False):
    if removed:
        return {"changeType": "file", "fileId": file_id, "removed": True}
    return {"changeType": "file", "fileId": file_id, "removed": False,
            "file": {"id": file_id, "name": name, "mimeType": mime, "parents": [parent],
                     "trashed": trashed}}


def test_drive_changes_read_changed_and_new_files_and_mark_removed_ones_gone(drive_run, drive):
    store, run = drive_run
    assert run().status == "completed"
    state = store.change_checkpoint(store.ensure_source("team-drive", "gdrive"))
    assert state["token"] == "100" and state["root"] == "R00T"
    assert set(state["folders"]) == {"h1", "h2"} and "HR" not in json.dumps(state)
    drive.tree["root"][0] = _file("n1", "notes.txt", content=b"Now mail ravi@example.org\n",
                                  md5Checksum="md5-n1-v2")
    drive.tree["h1"].append(_file("w1", "new.txt", content=b"Write to sam.k@example.net\n"))
    drive.changes = [change("n1", "notes.txt", "R00T"), change("w1", "new.txt", "h1"),
                     change("o1", removed=True), change("zz", "elsewhere.txt", "other-folder")]
    listed = len(drive.list_params)
    changes = run(delta=True)
    assert changes.status == "changes" and changes.summary["changes"] == {"read": 2, "removed": 1}
    assert drive.changes_asked == ["100", "101"]
    asked = {re.search(r"'(.+?)'", p["q"]).group(1) for p in drive.list_params[listed:]}
    assert asked <= {"R00T", "h1"}  # the two folders whose files changed, never a whole listing
    assert drive_held(store) == {"notes.txt": True, "HR/staff.csv": True, "HR/new.txt": True,
                                 "HR/Old/old.txt": False}
    assert store.change_checkpoint(store.ensure_source("team-drive", "gdrive"))["token"] == "102"


def test_a_renamed_drive_folder_is_listed_again_and_a_trashed_one_takes_its_files(drive_run, drive):
    store, run = drive_run
    run()
    drive.tree["root"][1] = {"id": "h1", "name": "People", "mimeType": FOLDER}
    drive.changes = [change("h1", "People", "R00T", FOLDER)]
    assert run(delta=True).summary["changes"]["read"] == 2
    assert drive_held(store) == {"notes.txt": True, "HR/staff.csv": False, "HR/Old/old.txt": False,
                                 "People/staff.csv": True, "People/Old/old.txt": True}
    drive.changes = [change("h2", "Old", "h1", FOLDER, trashed=True)]
    assert run(delta=True).summary["changes"] == {"read": 0, "removed": 1}
    assert drive_held(store)["People/Old/old.txt"] is False
    assert set(store.change_checkpoint(store.ensure_source("team-drive", "gdrive"))["folders"]) \
        == {"h1"}


def test_a_folder_changed_twice_in_one_feed_is_as_its_last_change_says(drive_run, drive):
    """A folder that changed twice between checkpoints (here seen under two parents) is as its
    last change says, never alternating between the two for good."""
    store, run = drive_run
    run()
    drive.tree["root"].append({"id": "h2", "name": "Old", "mimeType": FOLDER})
    drive.changes = [change("h2", "Old", "R00T", FOLDER), change("h2", "Old", "h1", FOLDER)]
    assert run(delta=True).status == "changes"
    folders = store.change_checkpoint(store.ensure_source("team-drive", "gdrive"))["folders"]
    assert folders["h2"][0] == "h1"


def test_a_new_file_of_the_same_name_is_named_as_a_full_listing_names_it(drive_run, drive):
    store, run = drive_run
    run()
    drive.tree["root"].insert(0, _file("a0", "notes.txt", content=b"no one here\n"))
    drive.changes = [change("a0", "notes.txt", "R00T")]
    assert run(delta=True).summary["changes"]["read"] == 2  # the new one and its namesake
    assert drive_held(store) == {"notes.txt": True, "notes~n1.txt": True, "HR/staff.csv": True,
                                 "HR/Old/old.txt": True}
    assert drive_held(store) == {r.locator: True for r in connector(drive).list_assets()}


def test_a_token_drive_refuses_waits_for_a_full_run(drive_run, drive):
    store, run = drive_run
    run()
    drive.changes_gone = True
    expired = run(delta=True)
    assert (expired.status, expired.summary["error"]) == ("failed", "gdrive_changes_expired")
    assert store.change_checkpoint(store.ensure_source("team-drive", "gdrive")) is None
    assert all(drive_held(store).values())
