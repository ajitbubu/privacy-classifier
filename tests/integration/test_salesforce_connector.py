"""Salesforce connector (gap T54) against a local fake of the token, describe and query
endpoints, with a small SOQL engine over invented records, and Files (gap T54b): the latest
ContentVersion of each file and its VersionData. Synthetic data only."""

import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors import salesforce
from pii_app.connectors.base import AssetReadError, AssetRef, SourceError
from pii_app.connectors.salesforce import SalesforceConnector
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

TOKEN = "00D-session-" + "x" * 20
BASE = "/services/data/v64.0"


def _contact(n, created, modified):
    return {"Id": f"003C{n}", "Name": f"Person {n}", "Email": f"person{n}@example.com",
            "Phone": None, "Photo": "aGVsbG8=", "MailingAddress": {"city": "Pune"},
            "MailingCity": "Pune", "CreatedDate": f"2020-0{created}-01T00:00:00.000+0000",
            "LastModifiedDate": f"2026-0{modified}-01T00:00:00.000+0000"}


def _file(version, document, title, extension, data, checksum=None):
    return {"Id": f"{version}{'0' * 14}", "ContentDocumentId": f"{document}{'0' * 14}", "Title": title,
            "FileExtension": extension, "ContentSize": len(data), "Checksum": checksum or f"md5-{version}",
            "ContentModifiedDate": "2026-10-01T09:30:00.000+0000", "data": data}


def _fields(*specs):
    return [{"name": name, "type": kind} for name, kind in specs]


class Org:
    """The fake org: objects, their fields and records, and switches for failures."""

    def __init__(self):
        self.objects = {
            "Contact": (_fields(("Id", "id"), ("Name", "string"), ("Email", "email"),
                                ("Phone", "phone"), ("Photo", "base64"),
                                ("MailingAddress", "address"), ("MailingCity", "string"),
                                ("CreatedDate", "datetime"), ("LastModifiedDate", "datetime"))
                        + [{"name": "Legacy", "type": "string", "deprecatedAndHidden": True}],
                        # created months 1..6 ascending; modified months descending
                        [_contact(n, n, 7 - n) for n in range(1, 7)]),
            "Lead": (_fields(("Id", "id"), ("Email", "email"), ("Company", "string"),
                             ("CreatedDate", "datetime"), ("LastModifiedDate", "datetime")),
                     [{"Id": f"00Q{n}", "Email": f"lead{n}@example.org", "Company": "Acme",
                       "CreatedDate": "2025-01-01T00:00:00.000+0000",
                       "LastModifiedDate": "2026-01-01T00:00:00.000+0000"} for n in range(4)]),
            "Account": (_fields(("Id", "id"), ("Name", "string")),
                        [{"Id": "001A", "Name": "Acme"}]),
            "Note__c": (_fields(("Id", "id"), ("Body__c", "textarea")), []),
            "Note__History": (_fields(("Id", "id")), []),
        }
        self.listed = [{"name": n, "queryable": True, "retrieveable": True} for n in self.objects]
        self.listed += [{"name": "Secret__c", "queryable": False, "retrieveable": True},
                        {"name": "Bad Name", "queryable": True, "retrieveable": True}]
        self.soql, self.tokens_issued, self.cursors, self.grants = [], 0, {}, []
        self.rotate_to = None  # web W43d: a new refresh token in the answer
        self.throttle_once = self.reject_next_get = False
        self.bad_secret = self.foreign_instance = self.foreign_next = False
        self.status_for: dict[str, int] = {}  # path prefix -> forced status
        # gap T54b: the latest version of each File, and each version's bytes
        self.files = [
            _file("0681", "0691", "Claim form", "txt", b"Claimant: claim.person@example.com\n"),
            _file("0682", "0692", "notes.md", "md", b"No personal data here.\n"),
            _file("0683", "0693", "Holiday video", "mp4", b"\x00" * 10),
        ]
        self.downloads: list[str] = []
        self.short_body = False  # gap T135: a download that breaks off before its length
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # the token endpoint
                body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                grant = body.get("grant_type")
                # the original token, or the one a rotation issued (as Salesforce accepts it)
                signed_in = grant == ["refresh_token"] and body.get("refresh_token") in (
                    ["rt-ok"], [outer.rotate_to])
                if self.path != "/services/oauth2/token" or outer.bad_secret \
                        or body.get("client_secret") != ["s3cret"] \
                        or not (grant == ["client_credentials"] or signed_in):
                    return self._json(400, {"error": "invalid_grant"})
                outer.grants.append(grant[0])
                outer.tokens_issued += 1
                instance = ("https://evil.example" if outer.foreign_instance  # https, so only
                            else f"http://127.0.0.1:{outer.port}")  # the host check refuses it
                answer = {"access_token": TOKEN, "instance_url": instance}
                if outer.rotate_to and signed_in:
                    answer["refresh_token"] = outer.rotate_to
                self._json(200, answer)

            def do_GET(self):
                parts = urlsplit(self.path)
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._json(401, [{"errorCode": "INVALID_SESSION_ID"}])
                if outer.reject_next_get:  # the session ended early
                    outer.reject_next_get = False
                    return self._json(401, [{"errorCode": "INVALID_SESSION_ID"}])
                for prefix, status in outer.status_for.items():
                    if parts.path.startswith(prefix):
                        return self._json(status, [{"errorCode": "X"}])
                if parts.path == f"{BASE}/sobjects":
                    if outer.throttle_once:
                        outer.throttle_once = False
                        return self._json(503, {}, {"Retry-After": "2"})
                    return self._json(200, {"sobjects": outer.listed})
                match = re.fullmatch(f"{BASE}/sobjects/(\\w+)/describe", parts.path)
                if match and match.group(1) in outer.objects:
                    return self._json(200, {"fields": outer.objects[match.group(1)][0]})
                if parts.path == f"{BASE}/query":
                    return self._json(200, outer.query(parse_qs(parts.query)["q"][0]))
                if parts.path.startswith(f"{BASE}/query/") and parts.path in outer.cursors:
                    return self._json(200, outer.cursors.pop(parts.path))
                match = re.fullmatch(f"{BASE}/sobjects/ContentVersion/(\\w+)/VersionData", parts.path)
                held = {f["Id"]: f for f in outer.files}
                if match and match.group(1) in held:
                    outer.downloads.append(match.group(1))
                    data = held[match.group(1)]["data"]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length",
                                     str(len(data) + (100 if outer.short_body else 0)))
                    self.end_headers()
                    self.wfile.write(data)
                    if outer.short_body:
                        self.close_connection = True
                    return None
                return self._json(404, [{"errorCode": "NOT_FOUND"}])

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def query(self, soql):
        """A small SOQL engine: SELECT fields | COUNT() FROM o [ORDER BY f dir] [LIMIT n];
        pages of two records, as nextRecordsUrl."""
        self.soql.append(soql)
        if soql == salesforce.FILES_SOQL:  # gap T54b
            rows = [{k: v for k, v in f.items() if k != "data"} for f in self.files]
            return self._page(rows, len(rows))
        match = re.fullmatch(r"SELECT (.+?) FROM (\w+)(?: ORDER BY (\w+) (ASC|DESC))?"
                             r"(?: LIMIT (\d+))?", soql)
        assert match, soql
        fields, name, order, direction, limit = match.groups()
        records = list(self.objects[name][1])
        if fields == "COUNT()":
            return {"totalSize": len(records), "done": True, "records": []}
        if order:
            records.sort(key=lambda r: r[order], reverse=direction == "DESC")
        records = records[:int(limit)] if limit else records
        wanted = [f.strip() for f in fields.split(",")]
        rows = [{"attributes": {"type": name}, **{f: r.get(f) for f in wanted}} for r in records]
        return self._page(rows, len(rows))

    def _page(self, rows, total):
        page = {"totalSize": total, "done": len(rows) <= 2, "records": rows[:2]}
        if len(rows) > 2:
            cursor = f"{BASE}/query/01g{secrets.token_hex(4)}-2"
            if self.foreign_next:
                cursor = "/services/apexrest/elsewhere"
            page["nextRecordsUrl"] = cursor
            self.cursors[cursor] = self._page(rows[2:], total)
        return page

    def close(self):
        self.server.shutdown()


@pytest.fixture
def org(tmp_path):
    fake = Org()
    secret = tmp_path / "consumer.secret"
    secret.write_text("s3cret\n")
    fake.secret = str(secret)
    yield fake
    fake.close()


def source(org, **kw):
    return {"login_url": f"http://127.0.0.1:{org.port}", "client_id": "3MVG-consumer-key",
            "client_secret_secret": org.secret, **kw}


def connector(org, **kw):
    return SalesforceConnector(**source(org, **kw), sleep=lambda s: None)


def text(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T54: the default selection, case-insensitive patterns, objects that cannot be queried
# or whose name is not an API name are never listed; throttling is waited out.
def test_lists_the_selected_queryable_objects(org):
    org.throttle_once = True
    waits = []
    c = SalesforceConnector(**source(org), sleep=waits.append)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == ["Account", "Contact", "Lead", "Note__c"]
    assert refs[0].filename == "Account.sqltable" and refs[0].digest == "salesforce:sampled"
    assert waits == [2.0] and c.stats["throttled_retries"] == 1
    picked = connector(org, include=["contact", "*__C"], exclude=["note*"])
    assert [r.locator for r in picked.list_assets()] == ["Contact"]


# gap T54: SOQL has no random order: a sample is the newest by LastModifiedDate and then the
# oldest by CreatedDate, each record once. Binary and compound fields are never selected.
def test_a_sample_is_the_newest_and_the_oldest_records(org):
    c = connector(org, sample_rows=3)
    ref = next(r for r in c.list_assets() if r.locator == "Contact")
    documents, coverage, extra = c.scan(ref)
    assert coverage == "sampled:3/6"
    assert extra["rows_read"] == 3 and extra["rows_total"] == 6
    read = text(documents)
    # newest modified is person1 (month 6); then the oldest created: person1, person2, person3
    assert {"person1@example.com", "person2@example.com", "person3@example.com"} <= set(
        re.findall(r"person\d@example\.com", read))
    assert "person6@example.com" not in read
    selects = [q for q in org.soql if not q.startswith("SELECT COUNT()")]
    assert selects == [
        "SELECT Id, Name, Email, Phone, MailingCity, CreatedDate, LastModifiedDate FROM Contact "
        "ORDER BY LastModifiedDate DESC LIMIT 1",
        "SELECT Id, Name, Email, Phone, MailingCity, CreatedDate, LastModifiedDate FROM Contact "
        "ORDER BY CreatedDate ASC LIMIT 3"]
    assert extra["binary_columns_skipped"] == ["Photo"]
    assert extra["compound_fields_skipped"] == ["MailingAddress"]
    assert "Email" in extra["column_profile"] and "Photo" not in extra["column_profile"]


# gap T54: full reads follow nextRecordsUrl pages; a skipped binary field makes it partial.
def test_a_full_read_follows_every_page(org):
    c = connector(org, mode="full")
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["Contact"])
    assert coverage == "partial:binary_columns_skipped" and extra["rows_read"] == 6
    assert len(set(re.findall(r"person\d@example\.com", text(documents)))) == 6
    assert c.scan(refs["Account"])[1] == "full"
    assert c.scan(refs["Note__c"])[1] == "full"  # no records: nothing to read


# gap T54: field names only, never a record; an Id-only object still lists its field.
def test_metadata_only_reads_no_record(org):
    c = connector(org, mode="metadata_only")
    ref = next(r for r in c.list_assets() if r.locator == "Lead")
    documents, coverage, extra = c.scan(ref)
    assert (documents, coverage) == ([], "metadata_only")
    assert {"column": "Email", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert org.soql == []


# gap T54: a session that ends early is replaced once.
def test_an_ended_session_is_replaced_once(org):
    c = connector(org)
    refs = list(c.list_assets())
    org.reject_next_get = True
    c.probe(next(r for r in refs if r.locator == "Lead"))
    assert org.tokens_issued == 2


# gap T54: the token stays on the login host: an instance URL on another host is refused
# before any API call, and so is a paging link off the REST API.
def test_the_token_never_leaves_the_login_host(org):
    org.foreign_instance = True
    with pytest.raises(SourceError) as error:
        list(connector(org).list_assets())
    assert error.value.code == "salesforce_instance_unexpected"
    org.foreign_instance, org.foreign_next = False, True
    c = connector(org, mode="full")
    ref = next(r for r in c.list_assets() if r.locator == "Contact")
    with pytest.raises(AssetReadError) as read_error:
        c.scan(ref)
    assert read_error.value.code == "sql_read_failed"


@pytest.mark.parametrize("break_it, code", [
    (lambda org: setattr(org, "bad_secret", True), "salesforce_auth_failed"),
    (lambda org: setattr(org, "secret", org.secret + ".missing"), "salesforce_secret_unreadable"),
    (lambda org: org.status_for.update({f"{BASE}/sobjects": 403}), "salesforce_forbidden"),
])
def test_source_failures_have_fixed_codes(org, break_it, code):
    break_it(org)
    with pytest.raises(SourceError) as error:
        list(connector(org).list_assets())
    assert error.value.code == code
    assert "s3cret" not in str(error.value) and TOKEN not in str(error.value)


def test_unreachable_org_and_plain_http_are_refused(org):
    with pytest.raises(SourceError) as error:
        list(SalesforceConnector(login_url="http://127.0.0.1:9", client_id="c",
                                 client_secret_secret=org.secret, sleep=lambda s: None)
             .list_assets())
    assert error.value.code == "salesforce_unreachable"
    with pytest.raises(SourceError) as error:
        SalesforceConnector(login_url="http://example.my.salesforce.com", client_id="c",
                            client_secret_secret=org.secret)
    assert error.value.code == "salesforce_endpoint_not_https"


# gap T54: one object's failure is that asset's, with the codes SQL tables use.
def test_object_failures_are_the_assets(org, monkeypatch):
    c = connector(org)
    refs = {r.locator: r for r in c.list_assets()}
    org.status_for[f"{BASE}/sobjects/Lead/describe"] = 404
    with pytest.raises(AssetReadError) as error:
        c.scan(refs["Lead"])
    assert error.value.code == "asset_vanished"
    org.status_for = {f"{BASE}/query": 403}
    with pytest.raises(AssetReadError) as error:
        c.scan(refs["Lead"])
    assert error.value.code == "permission_denied"
    org.status_for = {}
    monkeypatch.setattr(salesforce, "MAX_CELLS", 5)
    with pytest.raises(ScanError) as too_large:
        c.scan(refs["Lead"])
    assert too_large.value.code == "sql_table_too_large"
    with pytest.raises(AssetReadError):
        c.read(refs["Lead"])


@pytest.mark.parametrize("field, value", [
    ("login_url", "http://example.my.salesforce.com"), ("client_id", ""),
    ("mode", "everything"), ("sample_rows", 0), ("api_version", "64"), ("api_version", "v64.0"),
])
def test_bad_job_fields_are_refused(org, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "org", "source": {
            "kind": "salesforce", **source(org), field: value}})


# gap T54: a whole run: findings under the field's path, the column classifier, and a new
# field reported as schema drift on the next run.
def test_a_salesforce_job_runs_like_a_sql_job(org, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    keyring = load_keyring(str(ring))
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "salesforce", **source(org), "include": ["Lead"]}})
    assert job.source.include == ["Lead"]
    assert Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "salesforce", **source(org)}}).source.include == salesforce.DEFAULT_INCLUDE
    assert isinstance(build_connector(job, keyring), SalesforceConnector)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    settings = Settings(provider="none", ocr=False)
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=settings, config=config)
        assert outcome.status == "completed", outcome.summary
        source_id = store.ensure_source(job.name, "salesforce")
        [lead] = store.assets_for_source(source_id)
        assert lead.locator == "Lead" and lead.coverage == "full"
        assert lead.asset_metadata["column_labels"]["Email"] == ["EMAIL"]
        findings = store.findings_for_source(source_id)
        assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/Email"}

        org.objects["Lead"][0].append({"name": "Phone", "type": "phone"})
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=settings, config=config)
        assert outcome.summary["schema_drift"]["tables_changed"] == 1
    finally:
        store.close()


# web W43c: a source someone signed in to reads with their refresh token; a revoked one fails
# with the auth code, never as zero findings.
def test_a_signed_in_source_uses_its_refresh_token(org, tmp_path):
    token = tmp_path / "refresh.token"
    token.write_text("rt-ok\n")
    signed_in = connector(org, refresh_token_secret=str(token))
    assert [r.locator for r in signed_in.list_assets()]
    assert org.grants == ["refresh_token"]
    token.write_text("rt-revoked")
    with pytest.raises(SourceError, match="salesforce_auth_failed"):
        list(connector(org, refresh_token_secret=str(token)).list_assets())


# web W43d: with refresh token rotation on, the new token is written back to memory.
def test_a_rotated_salesforce_token_is_written_back(org):
    from pii_app.connectors.base import read_secret, secrets_in_memory

    org.rotate_to = "rt-ok-next"
    with secrets_in_memory({"rt": "rt-ok"}) as refs:
        assert [r.locator for r in connector(org, refresh_token_secret=refs["rt"]).list_assets()]
        assert read_secret(refs["rt"], "x") == "rt-ok-next"


# --- Files (gap T54b) -----------------------------------------------------------------------

def test_files_are_listed_after_the_objects_only_when_asked(org):
    assert [r.locator for r in connector(org).list_assets()] == ["Account", "Contact", "Lead", "Note__c"]
    assert salesforce.FILES_SOQL not in org.soql  # off by default: no File is queried
    c = connector(org, include=["Lead"], files=True)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == ["Lead", "Files/0691" + "0" * 14 + "/Claim form.txt",
                                         "Files/0692" + "0" * 14 + "/notes.md"]
    claim = refs[1]
    assert claim.filename == "Claim form.txt"  # the extension the file records, added
    assert claim.digest == "0681" + "0" * 14 + ":md5-0681"
    assert claim.metadata == {"kind": "file", "version_id": "0681" + "0" * 14,
                              "size_bytes": 35, "modified_ms": 1790847000000}
    assert c.stats["files"] == 2 and c.stats["skipped_unsupported"] == 1  # the video
    named = connector(org, include=["Lead"], files=True, file_include=["*.md"])
    assert [r.filename for r in named.list_assets()][1:] == ["notes.md"]
    unnamed = connector(org, include=["Lead"], files=True, file_exclude=["Claim*"])
    assert [r.filename for r in unnamed.list_assets()][1:] == ["notes.md"]
    org.soql.clear()
    assert [r.locator for r in connector(org, include=["Lead"], files=True,
                                         mode="metadata_only").list_assets()] == ["Lead"]
    assert salesforce.FILES_SOQL not in org.soql  # field names only: no File is read


def test_a_file_is_read_as_bytes_within_the_limit(org, monkeypatch):
    c = connector(org, include=["Lead"], files=True)
    claim = list(c.list_assets())[1]
    assert c.read(claim) == b"Claimant: claim.person@example.com\n"
    c.probe(claim)  # sources test reads the file
    assert org.downloads == [claim.metadata["version_id"]] * 2
    monkeypatch.setattr(salesforce, "MAX_BYTES", 10)
    with pytest.raises(AssetReadError, match="file_size_limit"):
        c.read(claim)  # listed larger than the limit: never downloaded
    assert len(org.downloads) == 2
    understated = AssetRef(claim.locator, claim.filename, claim.digest, {**claim.metadata, "size_bytes": 1})
    with pytest.raises(AssetReadError, match="file_size_limit"):
        c.read(understated)  # larger than listed


@pytest.mark.parametrize("status, code", [(404, "asset_vanished"), (403, "permission_denied"),
                                          (500, "read_failed")])
def test_file_failures_are_the_assets(org, status, code):
    c = connector(org, include=["Lead"], files=True)
    claim = list(c.list_assets())[1]
    org.status_for[f"{BASE}/sobjects/ContentVersion/"] = status
    with pytest.raises(AssetReadError) as error:
        c.read(claim)
    assert error.value.code == code
    bad = AssetRef(claim.locator, claim.filename, claim.digest, {**claim.metadata, "version_id": "../x"})
    with pytest.raises(AssetReadError, match="read_failed"):
        c.read(bad)


def test_files_that_cannot_be_listed_fail_the_source(org):
    org.status_for[f"{BASE}/query"] = 403
    with pytest.raises(SourceError, match="salesforce_forbidden"):
        list(connector(org, include=["Nothing"], files=True).list_assets())


# gap T54b: in a run, a File's findings come from its text; an unchanged File is not downloaded
# again (records always are, gap O1), and a new version is.
def test_a_run_reads_files_once_until_a_new_version(org, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "salesforce", **source(org), "include": ["Lead"], "files": True,
        "file_exclude": ["notes.md"]}})
    assert (job.source.files, job.source.file_include) == (True, ["**"])
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),  # noqa: E731
                          settings=Settings(provider="none", ocr=False),
                          config=RunnerConfig(60, 120, 300))
    try:
        outcome = run()
        assert outcome.status == "completed", outcome.summary
        source_id = store.ensure_source("crm", "salesforce")
        assets = {a.locator: a for a in store.assets_for_source(source_id)}
        claim = assets["Files/0691" + "0" * 14 + "/Claim form.txt"]
        assert claim.coverage == "full" and assets["Lead"].coverage == "full"
        assert claim.asset_metadata["modified_ms"] == 1790847000000  # the retention mtime clock
        by_asset = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert claim.id in by_asset and assets["Lead"].id in by_asset
        assert len(org.downloads) == 1

        outcome = run()
        assert outcome.summary["assets"]["skipped_unchanged"] == 1  # the File; Lead read again
        assert len(org.downloads) == 1

        org.files[0] = _file("0684", "0691", "Claim form", "txt", b"Claimant: claim.person@example.com\n")
        outcome = run()
        assert outcome.summary["assets"].get("skipped_unchanged", 0) == 0
        assert org.downloads[-1] == "0684" + "0" * 14
    finally:
        store.close()


# gap T135 (infra T5): a File past one read's limit, of a type the streaming extractor takes, is
# read in parts through the encrypted spool; other types are still refused without a download;
# a download that breaks off is refused, never a shorter file.
def big_csv(rows=300):
    return ("name,email\n" + "".join(f"Person {n},person{n}@example.com\n"
                                     for n in range(rows))).encode()


def test_a_large_file_is_read_in_parts_in_a_run(org, tmp_path, monkeypatch):
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    for module in (core, salesforce):
        monkeypatch.setattr(module, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    org.files += [_file("0685", "0695", "contacts", "csv", big_csv()),
                  _file("0686", "0696", "contacts", "docx", b"PK" + b"\x00" * 5_000)]
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "salesforce", **source(org), "include": ["Nothing"], "files": True,
        "file_include": ["contacts.*"]}})
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                          settings=Settings(provider="none", ocr=False),
                          config=RunnerConfig(60, 120, 300))
        assert outcome.status == "partial" and outcome.summary["failures"] == {"file_size_limit": 1}
        source_id = store.ensure_source("crm", "salesforce")
        assets = {a.locator.rsplit("/", 1)[-1]: a for a in store.assets_for_source(source_id)}
        big = assets["contacts.csv"]
        assert big.coverage == "full" and big.asset_metadata["read_streamed"]
        assert big.asset_metadata["read_in_parts"] > 3
        emails = [f for f in store.findings_for_source(source_id)
                  if f.asset_id == big.id and f.entity == "EMAIL"]
        assert len(emails) == 300  # every row's, none lost at a part's edge
        assert assets["contacts.docx"].coverage == "failed:file_size_limit"
        assert org.downloads == ["0685" + "0" * 14]  # the docx was never downloaded
        assert list(spools.iterdir()) == []
    finally:
        store.close()


def test_a_file_download_that_breaks_off_is_refused(org):
    c = connector(org, include=["Lead"], files=True)
    claim = list(c.list_assets())[1]
    org.short_body = True
    with pytest.raises(SourceError):
        c.read(claim)  # never the shorter file
    with pytest.raises(SourceError):
        b"".join(c.stream(claim))


def test_an_ended_session_is_replaced_before_a_files_body_starts(org):
    c = connector(org, include=["Lead"], files=True)
    claim = list(c.list_assets())[1]
    issued = org.tokens_issued
    org.reject_next_get = True
    assert b"".join(c.stream(claim)) == b"Claimant: claim.person@example.com\n"
    assert org.tokens_issued == issued + 1
    with pytest.raises(AssetReadError, match="sql_tables_are_read_as_rows"):
        b"".join(c.stream(list(c.list_assets())[0]))  # an object is read as rows
