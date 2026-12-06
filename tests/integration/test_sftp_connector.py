"""SFTP connector (gap T11) against a local paramiko server on 127.0.0.1.

The server serves a temporary folder to one user with one key. Synthetic data only.
"""

import json
import os
import secrets
import socket
import threading

import pytest

paramiko = pytest.importorskip("paramiko")

from pii_app.audit.keys import load_keyring  # noqa: E402
from pii_app.connectors.base import SourceError  # noqa: E402
from pii_app.connectors.sftp import SftpConnector  # noqa: E402
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job  # noqa: E402
from pii_app.pipeline import Pipeline  # noqa: E402
from pii_app.settings import Settings  # noqa: E402
from pii_app.store import store as store_mod  # noqa: E402
from pii_app.store.store import Store  # noqa: E402

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


class _Handle(paramiko.SFTPHandle):
    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


class _Sftp(paramiko.SFTPServerInterface):
    ROOT = ""

    def _real(self, path):
        return os.path.join(self.ROOT, os.path.normpath("/" + path).lstrip("/"))

    def canonicalize(self, path):
        """Like a real server's realpath: links are resolved."""
        real = os.path.realpath(self._real(path))
        root = os.path.realpath(self.ROOT)
        if real == root:
            return "/"
        if real.startswith(root + os.sep):
            return "/" + os.path.relpath(real, root)
        return "/outside" + real  # resolved to a place outside the served folder

    def list_folder(self, path):
        real = self._real(path)
        out = []
        for name in os.listdir(real):
            attr = paramiko.SFTPAttributes.from_stat(os.lstat(os.path.join(real, name)))
            attr.filename = name
            out.append(attr)
        return out

    def stat(self, path):
        return paramiko.SFTPAttributes.from_stat(os.stat(self._real(path)))

    def lstat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.lstat(self._real(path)))
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def open(self, path, flags, attr):
        try:
            handle = _Handle(flags)
            handle.readfile = open(self._real(path), "rb")  # noqa: SIM115
            return handle
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)


class _Server(paramiko.ServerInterface):
    def __init__(self, user_key):
        self.user_key = user_key

    def check_auth_publickey(self, username, key):
        ok = username == "scanner" and key == self.user_key
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "publickey"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


@pytest.fixture
def server(tmp_path):
    served = tmp_path / "served"
    (served / "hr").mkdir(parents=True)
    (served / "hr" / "staff.csv").write_text("name,email\nAsha,asha@example.com\n")
    (served / "hr" / "tool.exe").write_bytes(b"MZ")
    outside = tmp_path / "secret.txt"
    outside.write_text("ravi@example.com")
    os.symlink(outside, served / "hr" / "link.txt")

    host_key = paramiko.Ed25519Key.generate() if hasattr(paramiko.Ed25519Key, "generate") else paramiko.RSAKey.generate(2048)
    user_key = paramiko.RSAKey.generate(2048)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    _Sftp.ROOT = str(served)
    stop = threading.Event()

    def serve():
        listener.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                continue
            transport = paramiko.Transport(conn)
            transport.add_server_key(host_key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _Sftp)
            try:
                transport.start_server(server=_Server(user_key))
            except Exception:
                transport.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    key_file = tmp_path / "id_rsa"
    user_key.write_private_key_file(str(key_file))
    known = tmp_path / "known_hosts"
    known.write_text(f"[127.0.0.1]:{port} {host_key.get_name()} {host_key.get_base64()}\n")
    yield {"port": port, "key": str(key_file), "known": str(known), "tmp": tmp_path,
           "served": served}
    stop.set()
    listener.close()


def connector(server, **kw):
    args = {"username": "scanner", "known_hosts_secret": server["known"], "port": server["port"],
            "key_secret": server["key"], "root": "/hr", **kw}
    return SftpConnector("127.0.0.1", **args)


def test_lists_regular_supported_files_and_never_follows_links(server):
    c = connector(server)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == ["staff.csv"]
    assert c.stats["skipped_symlink"] == 1 and c.stats["skipped_unsupported"] == 1
    assert b"asha@example.com" in c.read(refs[0])
    c.close()


def test_unknown_host_key_is_refused(server, tmp_path):
    other = tmp_path / "other_known"
    other.write_text("")
    c = connector(server, known_hosts_secret=str(other))
    with pytest.raises(SourceError) as error:
        list(c.list_assets())
    assert error.value.code == "sftp_host_key_unknown_or_ssh_error"


def test_wrong_key_fails_authentication(server, tmp_path):
    wrong = tmp_path / "wrong"
    paramiko.RSAKey.generate(2048).write_private_key_file(str(wrong))
    with pytest.raises(SourceError) as error:
        list(connector(server, key_secret=str(wrong)).list_assets())
    assert error.value.code == "sftp_auth_failed"


def test_job_run_scans_and_then_skips_unchanged_files(server, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    j = Job.model_validate({"version": 1, "name": "partner", "full_rescan_every": 1000, "source": {
        "kind": "sftp", "host": "127.0.0.1", "port": server["port"], "username": "scanner",
        "known_hosts_secret": server["known"], "key_secret": server["key"], "root": "/hr"}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    first = run_job(j, **kwargs)
    assert first.status == "completed" and first.summary["new_findings"] >= 1
    second = run_job(j, **kwargs)
    assert second.summary["assets"] == {"skipped_unchanged": 1}
    store.close()


def test_job_needs_a_credential(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: p\nsource: {kind: sftp, host: h, username: u, known_hosts_secret: k}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


@pytest.mark.parametrize("how", ["read", "stream"])  # gap T116: stream has read's checks
def test_read_refuses_escapes_late_links_and_swapped_folders(server, how):
    from pii_app.connectors.base import AssetReadError, AssetRef

    c = connector(server)
    get = c.read if how == "read" else (lambda ref: b"".join(c.stream(ref)))
    [ref] = list(c.list_assets())
    with pytest.raises(AssetReadError) as error:
        get(AssetRef(locator="../secret.txt", filename="secret.txt", digest="x", metadata={}))
    assert error.value.code == "path_outside_root"

    target = server["served"] / "hr" / "staff.csv"
    target.unlink()
    os.symlink(server["tmp"] / "secret.txt", target)
    with pytest.raises(AssetReadError) as error:
        get(ref)
    assert error.value.code == "symlink_not_followed"

    # A folder above the file swapped for a link to outside the served folder.
    outside = server["tmp"] / "elsewhere"
    outside.mkdir()
    (outside / "x.txt").write_text("ravi@example.com")
    (server["served"] / "hr" / "sub").symlink_to(outside)
    sneaky = AssetRef(locator="sub/x.txt", filename="x.txt", digest="x", metadata={})
    with pytest.raises(AssetReadError) as error:
        get(sneaky)
    assert error.value.code == "path_outside_root"
    c.close()


def test_changed_host_key_is_refused(server, tmp_path):
    other = paramiko.RSAKey.generate(2048)
    known = tmp_path / "changed"
    known.write_text(f"[127.0.0.1]:{server['port']} {other.get_name()} {other.get_base64()}\n")
    with pytest.raises(SourceError) as error:
        list(connector(server, known_hosts_secret=str(known)).list_assets())
    assert error.value.code in ("sftp_host_key_mismatch", "sftp_host_key_unknown_or_ssh_error")


def test_unreadable_root_is_a_source_failure_not_an_empty_source(server):
    hr = server["served"] / "hr"
    hr.chmod(0)
    try:
        with pytest.raises(SourceError) as error:
            list(connector(server).list_assets())
        assert error.value.code == "source_root_unreadable"
    finally:
        hr.chmod(0o755)



def test_a_connection_lost_while_reading_ends_the_run(server):
    c = connector(server)
    [ref] = list(c.list_assets())
    c.sftp().get_channel().close()  # the server went away after listing
    with pytest.raises(SourceError) as error:
        c.read(ref)
    assert error.value.code == "sftp_connection_lost"


def test_a_file_past_the_limit_is_streamed_through_the_spool_and_read_in_parts(
        server, tmp_path, monkeypatch):
    """gap T116: a file past one read's limit is streamed into the encrypted spool (one download,
    so its parts are one version of it), read a part at a time, and the spool is removed."""
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    (server["served"] / "hr" / "big.csv").write_text(
        "name,email\n" + "".join(f"Person {n},person{n}@example.com\n" for n in range(400)))
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    j = Job.model_validate({"version": 1, "name": "partner", "source": {
        "kind": "sftp", "host": "127.0.0.1", "port": server["port"], "username": "scanner",
        "known_hosts_secret": server["known"], "key_secret": server["key"], "root": "/hr"}})
    outcome = run_job(j, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                      settings=SETTINGS, config=CONFIG)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    source_id = store.ensure_source("partner", "sftp")
    asset = next(a for a in store.assets_for_source(source_id) if a.locator.endswith("big.csv"))
    meta = asset.asset_metadata
    assert asset.coverage == "full" and meta["read_streamed"] and meta["snapshot"] is True
    assert meta["read_in_parts"] > 3
    emails = {f.value_digest for f in store.findings_for_source(source_id)
              if f.asset_id == asset.id and f.entity == "EMAIL"}
    assert len(emails) == 400 and list(spools.iterdir()) == []
    store.close()
