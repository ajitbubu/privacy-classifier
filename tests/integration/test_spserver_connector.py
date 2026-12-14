"""SharePoint Server (on-premises) connector (gap T64) against a local fake of its REST API that
signs in with real NTLM (pyspnego as the server, the users in NTLM_USER_FILE): a library's
folders and files; https with a certificate from a throwaway CA. Synthetic data only."""

import base64
import datetime
import json
import secrets
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import pytest

spnego = pytest.importorskip("spnego")
pytest.importorskip("requests_ntlm")

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

from pii_app.audit.keys import load_keyring  # noqa: E402
from pii_app.connectors.base import AssetReadError, SourceError  # noqa: E402
from pii_app.connectors.spserver import SharePointServerConnector  # noqa: E402
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job  # noqa: E402
from pii_app.pipeline import Pipeline  # noqa: E402
from pii_app.settings import Settings  # noqa: E402
from pii_app.store import store as store_mod  # noqa: E402
from pii_app.store.store import Store  # noqa: E402

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
LIB = "/sites/HR/Shared Documents"
PASSWORD = "Pw-not-real-1"


class Farm:
    """One site's library: files and folders by server-relative path; switches for failures."""

    def __init__(self, tls=None):
        self.files = {
            f"{LIB}/notes.txt": b"Please call Asha on 555-123-4567.",
            f"{LIB}/Payroll/staff.csv": b"name,email\nRavi,ravi.k@example.com\n",
            f"{LIB}/Bob's Files/plan.txt": b"nothing personal here",
            f"{LIB}/Forms/AllItems.aspx": b"<html>a view</html>",
            "/sites/Other/elsewhere.txt": b"another library",
        }
        self.sizes = {}  # path -> a Length to report instead of the real one
        self.requests, self.forbid = [], False
        self.page_files = False  # one file per page, with d.__next (review: paging)
        self.foreign_next = False
        self.throttle = []  # (status, Retry-After) answered to downloads before the file
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _reply(self, code, body=b"", headers=()):
                self.send_response(code)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _signed_in(self):
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("NTLM "):
                    self._reply(401, headers=[("WWW-Authenticate", "NTLM")])
                    return False
                token = base64.b64decode(auth[5:])
                if token[8:12] == b"\x01\x00\x00\x00":  # a negotiate message starts a sign-in
                    self.ctx = spnego.server(protocol="ntlm")
                try:
                    out = self.ctx.step(token)
                except Exception:
                    self._reply(401, headers=[("WWW-Authenticate", "NTLM")])
                    return False
                if not self.ctx.complete:
                    self._reply(401, headers=[("WWW-Authenticate",
                                               "NTLM " + base64.b64encode(out).decode())])
                    return False
                self.signed_in = True
                return True

            def do_GET(self):
                if not getattr(self, "signed_in", False) and not self._signed_in():
                    return
                path = unquote(urlsplit(self.path).path)
                outer.requests.append(path)
                if outer.forbid:
                    return self._reply(403, b"{}")
                inner = path.split("('", 1)[1].rsplit("')", 1)[0].replace("''", "'") if "('" in path else ""
                if path.endswith("/$value"):
                    if outer.throttle:
                        status, after = outer.throttle.pop(0)
                        return self._reply(status, headers=[("Retry-After", after)])
                    data = outer.files.get(inner)
                    return self._reply(200, data) if data is not None else self._reply(404)
                if "/GetFolderByServerRelativeUrl(" in path:
                    known = {p.rsplit("/", 1)[0] for p in outer.files} | {LIB}
                    if inner not in known and not any(p.startswith(inner + "/") for p in outer.files):
                        return self._reply(404, b"{}")
                    if path.endswith("/Files"):
                        rows = [{"Name": p.rsplit("/", 1)[1], "ServerRelativeUrl": p,
                                 "Length": str(outer.sizes.get(p, len(d))), "ETag": f'"{{G}},{len(d)}"',
                                 "TimeLastModified": "2026-11-01T09:00:00Z"}
                                for p, d in outer.files.items() if p.rsplit("/", 1)[0] == inner]
                        if inner == LIB:  # a row the server should never get: outside the library
                            rows.append({"Name": "x.txt", "ServerRelativeUrl": "/sites/Other/x.txt",
                                         "Length": "1", "ETag": "e", "TimeLastModified": ""})
                        if outer.page_files:
                            query = dict(p.split("=", 1) for p in urlsplit(self.path).query.split("&") if "=" in p)
                            skip = int(query.get("skip", 0))
                            page = {"results": rows[skip:skip + 1]}
                            if skip + 1 < len(rows):
                                host = ("https://evil.example" if outer.foreign_next
                                        else f"http://localhost:{outer.server.server_port}")
                                page["__next"] = f"{host}{urlsplit(self.path).path}?skip={skip + 1}"
                            return self._reply(200, json.dumps({"d": page}).encode(),
                                               [("Content-Type", "application/json")])
                    else:
                        children = sorted({p[len(inner) + 1:].split("/", 1)[0] for p in outer.files
                                           if p.startswith(inner + "/") and "/" in p[len(inner) + 1:]})
                        rows = [{"Name": c, "ServerRelativeUrl": f"{inner}/{c}"} for c in children]
                    return self._reply(200, json.dumps({"d": {"results": rows}}).encode(),
                                       [("Content-Type", "application/json")])
                self._reply(404, b"{}")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        scheme = "http"
        if tls is not None:
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
            scheme = "https"
        self.url = f"{scheme}://localhost:{self.server.server_port}/sites/HR"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def farm(tmp_path, monkeypatch):
    users = tmp_path / "ntlm.users"
    users.write_text(f"CORP:svc-scan:{PASSWORD}\n")
    monkeypatch.setenv("NTLM_USER_FILE", str(users))
    fake = Farm()
    secret = tmp_path / "password"
    secret.write_text(PASSWORD + "\n")
    fake.secret = str(secret)
    yield fake
    fake.server.shutdown()


def source(farm, **kw):
    return {"site_url": farm.url, "username": "CORP\\svc-scan", "password_secret": farm.secret, **kw}


def connector(farm, **kw):
    return SharePointServerConnector(**source(farm, **kw), sleep=lambda s: None)


# gap T64: NTLM sign-in; every folder of the library (a quote in a name doubled), never its Forms
# folder or anything outside it; each file read.
def test_lists_a_library_signed_in_with_ntlm(farm):
    c = connector(farm)
    refs = {r.locator: r for r in c.list_assets()}
    assert sorted(refs) == ["Bob's Files/plan.txt", "Payroll/staff.csv", "notes.txt"]
    assert not any("/Forms" in p or "/sites/Other" in p for p in farm.requests)
    assert c.read(refs["Payroll/staff.csv"]) == b"name,email\nRavi,ravi.k@example.com\n"
    assert c.read(refs["Bob's Files/plan.txt"]) == b"nothing personal here"
    c.close()


@pytest.mark.parametrize("change, code", [
    ({"password_secret": None}, "spserver_auth_failed"),
    ({"library": "Missing Library"}, "spserver_library_missing"),
    ({"folder": "Nope"}, "spserver_folder_missing"),
    ("forbid", "spserver_access_denied"),
])
def test_failures_have_fixed_codes(farm, tmp_path, change, code):
    if change == "forbid":
        farm.forbid, change = True, {}
    elif change.get("password_secret", "") is None:
        wrong = tmp_path / "wrong"
        wrong.write_text("not-the-password")
        change = {"password_secret": str(wrong)}
    with pytest.raises(SourceError) as error:
        list(connector(farm, **change).list_assets())
    assert error.value.code == code


def test_a_file_over_the_limit_is_not_downloaded(farm, monkeypatch):
    import pii_app.connectors.spserver as mod

    farm.sizes[f"{LIB}/notes.txt"] = mod.MAX_BYTES + 1
    c = connector(farm)
    ref = next(r for r in c.list_assets() if r.locator == "notes.txt")
    with pytest.raises(AssetReadError) as error:
        c.read(ref)
    assert error.value.code == "file_size_limit"
    assert not any(p.endswith("notes.txt')/$value") for p in farm.requests)


def _tls(tmp_path):
    """A throwaway CA and a server certificate for localhost, signed by it."""
    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    now = datetime.datetime.now(datetime.UTC)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(name("test-ca")).issuer_name(name("test-ca"))
          .public_key(ca_key.public_key()).serial_number(1).not_valid_before(now)
          .not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .sign(ca_key, hashes.SHA256()))
    cert = (x509.CertificateBuilder().subject_name(name("localhost")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(2).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    (tmp_path / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "server.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "server.pem")
    return context, str(tmp_path / "ca.pem")


# gap T64: the certificate is checked: with the CA that signed it, it reads; against the system's
# authorities (the default) it refuses with its own code; tls_verify false reads, unchecked.
def test_the_certificate_is_checked(tmp_path, monkeypatch):
    users = tmp_path / "ntlm.users"
    users.write_text(f"CORP:svc-scan:{PASSWORD}\n")
    monkeypatch.setenv("NTLM_USER_FILE", str(users))
    context, ca = _tls(tmp_path)
    farm = Farm(tls=context)
    secret = tmp_path / "password"
    secret.write_text(PASSWORD)
    farm.secret = str(secret)
    try:
        assert len(list(connector(farm, tls_ca=ca).list_assets())) == 3
        with pytest.raises(SourceError) as error:
            list(connector(farm).list_assets())
        assert error.value.code == "spserver_tls_failed"
        assert len(list(connector(farm, tls_verify=False).list_assets())) == 3
    finally:
        farm.server.shutdown()


# gap T64: a job finds what the files hold; unchanged files skip on the next run.
def test_a_job_runs_a_library(farm, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "hr-library", "full_rescan_every": 1000,
                              "source": {"kind": "spserver", **source(farm)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    first = run_job(job, **kwargs)
    assert first.status == "completed", first.summary
    source_id = store.ensure_source("hr-library", "spserver")
    assert {f.entity for f in store.findings_for_source(source_id)} >= {"PHONE", "EMAIL"}
    assert run_job(job, **kwargs).summary["assets"]["skipped_unchanged"] == 3
    store.close()


def test_plain_http_is_refused(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: s\nsource: {kind: spserver, site_url: 'http://sp.corp.example/sites/HR', "
                    "username: 'CORP\\\\svc', password_secret: x}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# gap T64 (review): continuation pages are followed, on the site's host only; no stored metadata
# holds a path (only the masked locator does).
def test_continuation_pages_are_followed_on_the_site_only(farm):
    farm.page_files = True
    refs = list(connector(farm).list_assets())
    assert sorted(r.locator for r in refs) == ["Bob's Files/plan.txt", "Payroll/staff.csv", "notes.txt"]
    assert all(set(r.metadata) <= {"size_bytes", "modified_ms"} for r in refs)
    farm.foreign_next = True
    with pytest.raises(SourceError) as error:
        list(connector(farm).list_assets())
    assert error.value.code == "spserver_list_failed"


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


def test_a_file_past_the_limit_is_streamed_through_the_spool_and_read_in_parts(
        farm, tmp_path, monkeypatch):
    spools = small_limits(monkeypatch, tmp_path)
    farm.files[f"{LIB}/Payroll/people.csv"] = big_csv()
    j = Job.model_validate({"version": 1, "name": "hr-library", "source": {
        "kind": "spserver", **source(farm), "include": ["Payroll/people.csv"]}})
    outcome, store = run_streamed(tmp_path, j)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    assert_read_in_parts(*streamed_asset(store, j, "people.csv"), spools)
    store.close()


def test_the_last_throttled_download_is_kept_for_every_worker(farm, tmp_path):
    """gap T117: when a download's attempts run out on a 503 its Retry-After is still kept, so
    the next worker of the farm waits for it rather than asking at once."""
    from pii_app.connectors import budget
    from pii_app.connectors.spserver import _Status
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    clock = {"now": 1_700_000_000_000}
    store = Store(url, clock=lambda: clock["now"])

    def worker(slept):
        def sleep(seconds):
            slept.append(seconds)
            clock["now"] += int(seconds * 1000)
        return SharePointServerConnector(**source(farm), sleep=sleep)

    farm.throttle = [(503, "5")] * 5
    download = f"{farm.url}/_api/web/GetFileByServerRelativeUrl('{LIB}/notes.txt')/$value"
    slept_a, slept_b = [], []
    with budget.using(budget.Budget(store, "source:hr")), pytest.raises(_Status):
        b"".join(worker(slept_a)._get_stream(download))
    assert slept_a == [5.0] * 4
    with budget.using(budget.Budget(store, "source:hr")):
        assert b"".join(worker(slept_b)._get_stream(download)).startswith(b"Please call")
    assert slept_b == [5.0]
    store.close()
