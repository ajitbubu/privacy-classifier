"""Firebase connector (gap T101) against a local fake of Google's APIs for one project: the token
endpoint (a service account's signed JWT), Cloud Firestore (listCollectionIds, runQuery,
runAggregationQuery), Identity Toolkit (accounts:batchGet), Cloud Storage (objects list and media)
and the Realtime Database REST API, in their documented shapes, over invented data. Synthetic
data only."""

import base64
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from pii_app.audit.keys import load_keyring
from pii_app.connectors import firebase
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.firebase import FirebaseConnector, check_database_url
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

PROJECT = "demo-proj"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()
TOKEN = "ya29.fake-access-token"
ROOT = f"projects/{PROJECT}/databases/(default)/documents"


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _s(text):
    return {"stringValue": text}


class Google:
    """The fake project: Firestore documents, user accounts, a bucket, a Realtime Database, and
    failure switches."""

    def __init__(self):
        # Firestore: document path -> typed fields (customers/c1/orders/o1 is a subcollection's)
        self.documents = {
            "customers/c1": {"name": _s("Ana Example"), "email": _s("ana.person@example.com"),
                             "photo": {"bytesValue": base64.b64encode(b"\x89PNG").decode()},
                             "since": {"timestampValue": "2026-01-02T03:04:05Z"},
                             "visits": {"integerValue": "4"},
                             "home": {"geoPointValue": {"latitude": 1.5, "longitude": 2.5}}},
            "customers/c2": {"email": _s("ben.person@example.org"),
                             "tags": {"arrayValue": {"values": [_s("vip"), {"nullValue": None}]}}},
            "customers/c3": {"contact": {"mapValue": {"fields": {"phone": _s("+1 415 555 0100")}}}},
            "customers/c1/orders/o1": {"ship_to": _s("cara.person@example.net")},
            "customers/c1/orders/o2": {"total": {"doubleValue": 12.5},
                                       "by": {"referenceValue": f"{ROOT}/customers/c1"}},
            "settings/app": {"support": _s("help@example.com")},
        }
        self.users = [
            {"localId": f"u{i}", "email": f"user{i}.person@example.com", "displayName": f"User {i}",
             "passwordHash": f"HASH{i}SECRET", "salt": f"SALT{i}SECRET", "emailVerified": True,
             "customAttributes": json.dumps({"role": "member", "manager": f"boss{i}@example.com"}),
             "providerUserInfo": [{"providerId": "password", "email": f"user{i}.person@example.com"}]}
            for i in range(5)]
        self.buckets = {f"{PROJECT}.appspot.com": {  # an older project: no .firebasestorage.app
            "uploads/": b"",  # a folder placeholder
            "uploads/id-card.txt": b"Passport holder dana.person@example.com\n",
            "uploads/eve.person@example.com/notes.txt": b"Call eve.person@example.com\n",
            "uploads/clip.mp4": b"\x00\x00",
        }}
        self.rtdb = {"users": {"k1": {"email": "fay.person@example.com"},
                               "k2": {"email": "gus.person@example.com"},
                               "k3": "plain value"},
                     "config": {"support_email": "ops@example.com", "retries": 3}}
        self.claims: list[dict] = []
        self.requests: list[tuple[str, str]] = []
        self.auth_headers: list[str | None] = []
        self.status_for: dict[str, int] = {}  # path prefix -> status
        self.firestore_missing = self.auth_missing = self.rtdb_missing = False
        self.generations: dict[str, str] = {}  # gap T136: an object's generation, "1" unless set
        self.short_body = False  # gap T136: a download that breaks off before its length
        self.reject_next_media = False  # gap T136: a token that ended early, once
        self.media: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, data, kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, body, code=200):
                self._send(code, json.dumps(body).encode())

            def _body(self):
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _handle(self, method):
                parts = urlsplit(self.path)
                path = unquote(parts.path)
                outer.requests.append((method, self.path))
                body = self._body() if method == "POST" else b""
                if path == "/token":
                    return outer.token(self, body)
                outer.auth_headers.append(self.headers.get("Authorization"))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._json({"error": {"code": 401}}, 401)
                for prefix, status in outer.status_for.items():
                    if path.startswith(prefix):
                        return self._json({"error": {"code": status}}, status)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                if path.startswith("/firestore/v1/"):
                    return outer.firestore(self, path.removeprefix("/firestore/v1/"),
                                           json.loads(body or b"{}"))
                if path == f"/identitytoolkit/v1/projects/{PROJECT}/accounts:batchGet":
                    return outer.accounts(self, query)
                if path.startswith("/storage/storage/v1/b/"):
                    return outer.storage(self, parts.path.removeprefix("/storage/storage/v1/b/"), query)
                if path.startswith("/rtdb/"):
                    return outer.realtime(self, path.removeprefix("/rtdb/"), query)
                return self._json({"error": {"code": 404}}, 404)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    # --- the APIs -----------------------------------------------------------------------
    def token(self, h, body):
        form = parse_qs(body.decode())
        if form.get("grant_type") != ["urn:ietf:params:oauth:grant-type:jwt-bearer"]:
            return h._json({"error": "unsupported_grant_type"}, 400)
        head, claims, signature = form["assertion"][0].split(".")
        try:
            KEY.public_key().verify(_unb64(signature), f"{head}.{claims}".encode(),
                                    padding.PKCS1v15(), hashes.SHA256())
        except Exception:
            return h._json({"error": "invalid_grant"}, 400)
        self.claims.append(json.loads(_unb64(claims)))
        return h._json({"access_token": TOKEN, "expires_in": 3600, "token_type": "Bearer"})

    def _in(self, parent, collection_id, descendants):
        """The documents of a collection id under parent (a document path, "" at the root):
        directly under it, or with descendants at any depth below it."""
        found = []
        for name in sorted(self.documents):
            segments = name.split("/")
            if segments[-2] != collection_id:
                continue
            above = "/".join(segments[:-2])
            if above == parent or (descendants and (parent == "" or above.startswith(parent + "/"))):
                found.append(name)
        return found

    def firestore(self, h, rest, body):
        if self.firestore_missing:
            return h._json({"error": {"code": 404, "status": "NOT_FOUND"}}, 404)
        resource, _, action = rest.rpartition(":")
        assert resource.startswith(ROOT), resource
        parent = resource.removeprefix(ROOT).strip("/")
        if action == "listCollectionIds":
            prefix = parent + "/" if parent else ""
            ids = sorted({name[len(prefix):].split("/")[0] for name in self.documents
                          if name.startswith(prefix) and name[len(prefix):].count("/") >= 1})
            return h._json({"collectionIds": ids})
        if action == "runAggregationQuery":
            query = body["structuredAggregationQuery"]["structuredQuery"]
            source = query["from"][0]
            n = len(self._in(parent, source["collectionId"], source.get("allDescendants", False)))
            return h._json([{"result": {"aggregateFields": {"n": {"integerValue": str(n)}}},
                             "readTime": "2026-12-01T00:00:00Z"}])
        assert action == "runQuery", action
        query = body["structuredQuery"]
        source = query["from"][0]
        names = self._in(parent, source["collectionId"], source.get("allDescendants", False))
        if "startAt" in query:
            after = query["startAt"]["values"][0]["referenceValue"].removeprefix(ROOT + "/")
            assert query["startAt"]["before"] is False
            names = [n for n in names if n > after]
        names = names[:int(query.get("limit", 10_000))]
        only_name = query.get("select", {}).get("fields") == [{"fieldPath": "__name__"}]
        return h._json([{"document": {"name": f"{ROOT}/{n}",
                                      **({} if only_name else {"fields": self.documents[n]})},
                         "readTime": "2026-12-01T00:00:00Z"} for n in names]
                       or [{"readTime": "2026-12-01T00:00:00Z"}])

    def accounts(self, h, query):
        if self.auth_missing:
            return h._json({"error": {"code": 400, "message": "CONFIGURATION_NOT_FOUND"}}, 400)
        start = int(query.get("nextPageToken") or 0)
        size = int(query["maxResults"])
        page = self.users[start:start + size]
        body = {"users": page} if page else {}
        if start + size < len(self.users):
            body["nextPageToken"] = str(start + size)
        return h._json(body)

    def storage(self, h, rest, query):
        bucket_part, _, object_part = rest.partition("/o")
        bucket = unquote(bucket_part)
        if bucket not in self.buckets:
            return h._json({"error": {"code": 404}}, 404)
        objects = self.buckets[bucket]
        if object_part in ("", "/"):
            start = int(query.get("pageToken") or 0)
            names = sorted(objects)
            page = names[start:start + 2]
            body = {"items": [{"name": n, "size": str(len(objects[n])), "md5Hash": f"md5-{len(objects[n])}-{n[-6:]}",
                               "generation": self.generations.get(n, "1"),
                               "updated": "2026-11-01T10:00:00.000Z"} for n in page]}
            if start + 2 < len(names):
                body["nextPageToken"] = str(start + 2)
            return h._json(body)
        name = unquote(object_part.removeprefix("/"))
        assert query.get("alt") == "media"
        if name not in objects:
            return h._json({"error": {"code": 404}}, 404)
        if self.reject_next_media:
            self.reject_next_media = False
            return h._json({"error": {"code": 401}}, 401)
        wanted = query.get("ifGenerationMatch")
        if wanted is not None and wanted != self.generations.get(name, "1"):
            return h._json({"error": {"code": 412}}, 412)
        self.media.append(name)
        if self.short_body:
            h.send_response(200)
            h.send_header("Content-Length", str(len(objects[name]) + 100))
            h.end_headers()
            h.wfile.write(objects[name])
            h.close_connection = True
            return None
        return h._send(200, objects[name], "application/octet-stream")

    def realtime(self, h, rest, query):
        if self.rtdb_missing:
            return h._json({"error": "404 Not Found"}, 404)
        key = rest.removesuffix(".json")
        value = self.rtdb if key == "" else self.rtdb.get(key)
        if query.get("shallow") == "true":
            shallow = {k: True for k in value} if isinstance(value, dict) else value
            return h._json(shallow)
        if "limitToFirst" in query:
            assert query["orderBy"] == '"$key"'
            value = {k: value[k] for k in sorted(value)[:int(query["limitToFirst"])]}
        return h._json(value)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def google(tmp_path):
    fake = Google()
    key_file = tmp_path / "firebase-key.json"
    key_file.write_text(json.dumps({"type": "service_account", "client_email": "scanner@demo-proj.iam.example",
                                    "private_key": PEM, "private_key_id": "kid-1"}))
    fake.key_file = str(key_file)
    yield fake
    fake.close()


def source(google, **kw):
    base = f"http://127.0.0.1:{google.port}"
    return {"project_id": PROJECT, "credentials_secret": google.key_file,
            "database_url": f"{base}/rtdb", "firestore_url": f"{base}/firestore",
            "auth_url": f"{base}/identitytoolkit", "storage_url": f"{base}/storage",
            "token_url": f"{base}/token", **kw}


def connector(google, **kw):
    return FirebaseConnector(**source(google, **kw), sleep=lambda s: None)


def text_of(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T101: every part of the project, in one listing: each Firestore collection id (top level
# and the subcollections found under its documents), the users, the bucket's files (a folder
# placeholder left out, a type the extractors cannot read counted) and the database's top keys.
def test_lists_every_part_of_the_project(google):
    c = connector(google)
    refs = {r.locator: r for r in c.list_assets()}
    assert sorted(refs) == ["auth/users", "firestore/customers", "firestore/orders",
                            "firestore/settings", "rtdb/config", "rtdb/users",
                            "storage/uploads/eve.person@example.com/notes.txt",
                            "storage/uploads/id-card.txt"]
    assert {r.metadata["kind"] for loc, r in refs.items() if not loc.startswith("storage/")} == {"collection"}
    assert refs["storage/uploads/id-card.txt"].metadata["kind"] == "file"
    assert c.stats["skipped_unsupported"] == 1 and c.stats["parts_not_set_up"] == 0
    # one token, for the scopes of the four parts, signed by the service account
    (claims,) = google.claims
    assert claims["iss"] == "scanner@demo-proj.iam.example"
    assert set(claims["scope"].split()) == set(firebase.SCOPES["firestore"] + firebase.SCOPES["users"]
                                               + firebase.SCOPES["storage"]
                                               + firebase.SCOPES["realtime_database"])
    assert all(h == f"Bearer {TOKEN}" for h in google.auth_headers)
    # nothing but reads: listing, queries and downloads
    assert all(p.split("?")[0].rsplit(":", 1)[-1] in ("listCollectionIds", "runQuery", "runAggregationQuery")
               for m, p in google.requests if m == "POST" and p.startswith("/firestore/"))


# gap T101: only the chosen parts are listed, and the token asks only for their scopes.
def test_only_the_chosen_parts(google):
    c = connector(google, users=False, storage=False, realtime_database=False)
    assert [r.locator for r in c.list_assets()] == ["firestore/customers", "firestore/orders",
                                                     "firestore/settings"]
    assert google.claims[0]["scope"].split() == firebase.SCOPES["firestore"]
    with pytest.raises(SourceError, match="firebase_no_part_chosen"):
        connector(google, firestore=False, users=False, storage=False, realtime_database=False)


# gap T101: a collection id is read as a collection group (every collection with that id), each
# document's fields one JSON line: values as text, bytes left out and counted, never an id.
def test_firestore_documents_are_json_lines(google):
    c = connector(google)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["firestore/customers"])
    text = text_of(documents)
    for value in ("ana.person@example.com", "ben.person@example.org", "+1 415 555 0100",
                  "2026-01-02T03:04:05Z", "Ana Example"):
        assert value in text
    assert "customers/c1" not in text  # a document's path or id is never a value
    assert "\\x89PNG" not in text and "iVBO" not in text
    assert coverage == "partial:binary_fields_skipped"
    assert extra == {"documents_total": 3, "documents_read": 3, "binary_fields_skipped": 1}
    orders, coverage, _ = c.scan(refs["firestore/orders"])
    assert "cara.person@example.net" in text_of(orders) and coverage == "full"
    assert ROOT not in text_of(orders)  # a reference's document path is never kept


# gap T101: sampled reads the first sample_rows documents by id (automatic ids are random);
# full pages through all of them (cursor after the last name) and refuses past the limit.
def test_firestore_sampled_full_and_the_size_limit(google, monkeypatch):
    c = connector(google, sample_rows=2)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["firestore/customers"])
    assert coverage == "sampled:2/3" and extra["documents_read"] == 2
    monkeypatch.setattr(firebase, "PAGE", 1)
    c = connector(google, mode="full", sample_rows=1)
    documents, coverage, extra = c.scan(refs["firestore/customers"])
    assert extra["documents_read"] == 3
    assert sum(1 for m, p in google.requests if p.endswith(":runQuery")) >= 3
    monkeypatch.setattr(firebase, "MAX_BYTES", 40)
    with pytest.raises(ScanError, match="collection_too_large"):
        c.scan(refs["firestore/customers"])


# gap T101: field names only: masked field paths and name-based candidates, no value.
def test_firestore_field_names_only(google):
    c = connector(google, mode="metadata_only", mask=lambda name: f"<{name}>")
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["firestore/customers"])
    assert documents == [] and coverage == "metadata_only"
    assert "<email>" in extra["field_names"] and "<contact/phone>" in extra["field_names"]
    assert {"column": "<email>", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert "ana.person@example.com" not in json.dumps(extra)


# gap T101: the user accounts as JSON lines; password hashes and salts never kept; custom
# claims read as JSON; a sample stops at sample_rows with the total unknown.
def test_users_without_their_password_hashes(google):
    c = connector(google, sample_rows=3)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["auth/users"])
    text = text_of(documents)
    assert "user0.person@example.com" in text and "boss0@example.com" in text
    assert "SECRET" not in text and "HASH" not in text and "SALT" not in text
    assert coverage == "sampled:3/3+" and extra["documents_read"] == 3
    documents, coverage, extra = connector(google, mode="full").scan(refs["auth/users"])
    assert coverage == "full" and extra["documents_read"] == 5


# gap T101: the database's top keys: each child one JSON line (a plain child under its key);
# sampled asks for the first sample_rows children by key.
def test_realtime_database_children(google):
    c = connector(google, sample_rows=2)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["rtdb/users"])
    text = text_of(documents)
    assert "fay.person@example.com" in text and "gus.person@example.com" in text
    assert "plain value" not in text and coverage == "sampled:2/3"
    assert "k1" not in text  # a child's key (often an id) is not a field
    documents, coverage, _ = c.scan(refs["rtdb/config"])
    assert "ops@example.com" in text_of(documents) and coverage == "full"
    assert "support_email" in text_of(documents)


# gap T101: files as S3 and Drive: the default bucket names tried in turn, md5 and size as the
# change token, downloaded without the size limit passed.
def test_storage_files(google, monkeypatch):
    c = connector(google)
    refs = {r.locator: r for r in c.list_assets()}
    ref = refs["storage/uploads/id-card.txt"]
    assert ref.digest.startswith("md5-") and ref.metadata["bucket"] == f"{PROJECT}.appspot.com"
    assert c.read(ref) == b"Passport holder dana.person@example.com\n"
    google.buckets[f"{PROJECT}.appspot.com"].pop("uploads/id-card.txt")
    with pytest.raises(AssetReadError, match="asset_vanished"):
        c.read(ref)
    google.status_for = {"/storage/storage/v1/b/": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.read(refs["storage/uploads/eve.person@example.com/notes.txt"])
    google.status_for = {}
    monkeypatch.setattr(firebase, "MAX_BYTES", 5)
    with pytest.raises(AssetReadError, match="file_size_limit"):
        c.read(refs["storage/uploads/eve.person@example.com/notes.txt"])
    named = connector(google, storage_bucket="other-bucket", firestore=False, users=False,
                      realtime_database=False)
    with pytest.raises(SourceError, match="firebase_project_missing"):
        list(named.list_assets())


# gap T101: a part the project has not set up is counted, not an error; none set up is.
def test_parts_not_set_up(google):
    google.firestore_missing = google.auth_missing = True
    c = connector(google)
    assert {r.locator.split("/")[0] for r in c.list_assets()} == {"storage", "rtdb"}
    assert c.stats["parts_not_set_up"] == 2
    google.rtdb_missing = True
    google.buckets.clear()
    with pytest.raises(SourceError, match="firebase_project_missing"):
        list(connector(google).list_assets())


@pytest.mark.parametrize("prefix, status, code", [
    ("/firestore/", 403, "firebase_access_denied"), ("/identitytoolkit/", 403, "firebase_access_denied"),
    ("/firestore/", 500, "firebase_list_failed"), ("/rtdb/", 429, "firebase_throttled"),
])
def test_source_failures_have_fixed_codes(google, prefix, status, code):
    google.status_for = {prefix: status}
    with pytest.raises(SourceError, match=code):
        list(connector(google).list_assets())


def test_wrong_credentials_hosts_and_plain_http_are_refused(google, tmp_path):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"client_email": "x@y", "private_key": other.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()}))
    with pytest.raises(SourceError, match="firebase_auth_failed"):
        list(connector(google, credentials_secret=str(wrong)).list_assets())
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    with pytest.raises(SourceError, match="firebase_credentials_invalid"):
        list(connector(google, credentials_secret=str(broken)).list_assets())
    with pytest.raises(SourceError, match="firebase_unreachable"):
        list(FirebaseConnector(project_id=PROJECT, credentials_secret=google.key_file,
                               token_url="http://127.0.0.1:9/token", sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="firebase_host_unexpected"):
        check_database_url("https://db.evil.example")
    with pytest.raises(SourceError, match="firebase_endpoint_not_https"):
        check_database_url("http://demo-proj-default-rtdb.firebaseio.com")
    assert check_database_url("https://demo-proj-default-rtdb.firebaseio.com/") == \
        "https://demo-proj-default-rtdb.firebaseio.com"
    assert check_database_url("https://db1.europe-west1.firebasedatabase.app") == \
        "https://db1.europe-west1.firebasedatabase.app"
    with pytest.raises(SourceError, match="firebase_host_unexpected"):
        check_database_url("https://demo-proj-default-rtdb.firebaseio.com/path")
    # the database's default URL is the project's own
    assert FirebaseConnector(project_id=PROJECT, credentials_secret="x").database_url == \
        "https://demo-proj-default-rtdb.firebaseio.com"


# gap T101: one asset's failure is that asset's.
def test_asset_failures_are_the_assets(google):
    c = connector(google)
    refs = {r.locator: r for r in c.list_assets()}
    google.status_for = {"/firestore/": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.scan(refs["firestore/customers"])
    google.status_for = {"/rtdb/": 500}
    with pytest.raises(AssetReadError, match="collection_read_failed"):
        c.scan(refs["rtdb/users"])
    with pytest.raises(AssetReadError, match="collections_are_read_as_documents"):
        c.read(refs["auth/users"])


@pytest.mark.parametrize("field, value", [
    ("project_id", "Demo_Proj"), ("project_id", "ab"), ("database_url", "https://db.evil.example"),
    ("firestore_url", "http://firestore.googleapis.com"), ("credentials_secret", None),
    ("storage_bucket", "bad/bucket"), ("mode", "everything"),
])
def test_bad_job_fields_are_refused(google, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "app", "source": {
            "kind": "firebase", **source(google), field: value}})


def test_a_job_needs_a_part():
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "app", "source": {
            "kind": "firebase", "project_id": PROJECT, "credentials_secret": "/run/secrets/k",
            "firestore": False, "users": False, "storage": False, "realtime_database": False}})


def test_the_saved_form_is_the_project_and_a_service_account_key():
    fields = {"project_id": PROJECT, "include": ["cust*"], "storage": False}
    form, credentials = saved.parse("firebase", fields, {"service_account_json": "{}"})
    source_fields, secret_fields = saved._source("firebase", form, credentials)
    assert source_fields == {"kind": "firebase", "project_id": PROJECT, "database": "(default)",
                             "database_url": None, "storage_bucket": None, "firestore": True,
                             "users": True, "storage": False, "realtime_database": True,
                             "include": ["cust*"], "exclude": [], "file_include": ["**"],
                             "file_exclude": [], "mode": "sampled", "sample_rows": 1000}
    assert secret_fields == {"credentials_secret": "{}"}
    assert saved.bound_fields("firebase") == {"project_id", "database_url"}
    assert saved.hosts_of("firebase", {**form, "database_url": "https://x.firebaseio.com"}) == ["x.firebaseio.com"]
    for bad in ({"database_url": "https://db.evil.example"}, {"firestore": False, "users": False,
                                                              "storage": False, "realtime_database": False}):
        with pytest.raises(saved.SavedSourceError):
            saved.parse("firebase", {**fields, **bad}, {"service_account_json": "{}"})


# gap T101: Test Connection, then runs: findings in every part; on the second run the files are
# skipped unchanged and the collections read again; no value, key or hash is stored.
def test_a_firebase_job(google, tmp_path):
    job = Job.model_validate({"version": 1, "name": "app", "source": {"kind": "firebase", **source(google)}})
    assert probe_source(build_connector(job, None)) == {
        "status": "ok", "assets": 8, "more": False, "first_asset_read": "ok"}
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
        source_id = store.ensure_source(job.name, "firebase")
        emails = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert len(emails) == 8  # customers, orders, settings, users, two files, rtdb users and config
        second = run()
        assert second.summary["assets"] == {"skipped_unchanged": 2, "scanned": 6}
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("ana.person@example.com", "eve.person@example.com", "HASH0SECRET",
                         "PRIVATE KEY", TOKEN):
            assert kept_out not in stored
    finally:
        store.close()


# gap T136 (infra T5): a Storage file past one read's limit, of a type the streaming extractor
# takes, is read in parts through the encrypted spool, only the generation listed; other types
# are still refused without a download; a download that breaks off is refused.
def test_a_large_storage_file_is_read_in_parts_in_a_run(google, tmp_path, monkeypatch):
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    for module in (core, firebase):
        monkeypatch.setattr(module, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    google.buckets[f"{PROJECT}.appspot.com"] = {
        "exports/contacts.csv": ("name,email\n" + "".join(
            f"Person {n},person{n}@example.com\n" for n in range(300))).encode(),
        "exports/contacts.docx": b"PK" + b"\x00" * 5_000}
    job = Job.model_validate({"version": 1, "name": "app", "source": {
        "kind": "firebase", **source(google), "firestore": False, "users": False,
        "realtime_database": False}})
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
        source_id = store.ensure_source("app", "firebase")
        assets = {a.locator: a for a in store.assets_for_source(source_id)}
        streamed = assets["storage/exports/contacts.csv"]
        assert streamed.coverage == "full" and streamed.asset_metadata["read_in_parts"] > 3
        emails = [f for f in store.findings_for_source(source_id)
                  if f.asset_id == streamed.id and f.entity == "EMAIL"]
        assert len(emails) == 300
        assert assets["storage/exports/contacts.docx"].coverage == "failed:file_size_limit"
        assert google.media == ["exports/contacts.csv"]  # the docx was never downloaded
        assert list(spools.iterdir()) == []
    finally:
        store.close()


def test_a_storage_file_is_read_only_as_listed(google):
    c = connector(google, firestore=False, users=False, realtime_database=False)
    refs = {r.locator: r for r in c.list_assets()}
    ref = refs["storage/uploads/id-card.txt"]
    assert ref.metadata["generation"] == "1"
    google.generations["uploads/id-card.txt"] = "2"  # replaced since it was listed
    with pytest.raises(AssetReadError, match="asset_changed"):
        b"".join(c.stream(ref))
    google.generations.clear()
    google.reject_next_media = True  # the token ended early: replaced before the body
    assert b"".join(c.stream(ref)) == b"Passport holder dana.person@example.com\n"
    google.short_body = True
    with pytest.raises(SourceError, match="firebase_unreachable"):
        c.read(ref)  # never the shorter file
