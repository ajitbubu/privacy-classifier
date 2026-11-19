"""Syslog/CEF and email alert destinations (gap T19a). Local listeners only."""

import datetime
import json
import secrets
import socket
import socketserver
import ssl
import threading

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.jobs.alerts import (
    AlertConfigError,
    EmailSink,
    SyslogSink,
    _for_sink,
    cef_header,
    cef_message,
    cef_value,
    drain,
)
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import ClaimedEvent, Store

EVENT = ClaimedEvent(id="ev-1", token="t", kind="new_findings", attempts=0, payload={
    "run_id": "run-1", "new_findings": 3, "by_entity": {"EMAIL": 2, "IN_PAN": 1},
    "by_tier": {"RESTRICTED": 1, "CONFIDENTIAL": 2}, "asset_ids": ["a1", "a2"],
    "locators": ["hr/[EMAIL#3fa2c19b].csv"]})


# --- CEF -----------------------------------------------------------------------------


def test_cef_escaping():
    assert cef_header("a|b\\c") == "a\\|b\\\\c"
    assert cef_value("x=y\\z\nq") == "x\\=y\\\\z\\nq"


def test_cef_message_carries_counts_not_values():
    text = cef_message(_for_sink(EVENT, SyslogSink("h", transport="udp")), "share=1|x")
    assert text.startswith("CEF:0|Data Safeguard|Privacy Classifier|")
    assert "|new_findings|New personal data found|8|" in text  # RESTRICTED -> 8
    assert "cs1=share\\=1|x" in text and "cnt=3" in text
    assert "cs3=CONFIDENTIAL:2,RESTRICTED:1" in text
    assert "maskedPaths" not in text  # include_paths off for this destination


def test_masked_paths_only_for_a_destination_that_asks():
    assert "locators" in _for_sink(EVENT, SyslogSink("h", transport="udp", include_paths=True)).payload
    assert "locators" not in _for_sink(EVENT, SyslogSink("h", transport="udp")).payload


# --- syslog transports ------------------------------------------------------------------


def test_udp_datagram_is_rfc5424_with_cef():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)
        sink = SyslogSink("127.0.0.1", server.getsockname()[1], "udp")
        assert sink.send(EVENT, "share")
        data = server.recv(65535).decode()
    assert data.startswith("<131>1 ")  # local0 (16) * 8 + err (3)
    assert " privacy-scan - new_findings - CEF:0|" in data


class _Collect(socketserver.BaseRequestHandler):
    received: list = []

    def handle(self):
        chunks = []
        while True:
            part = self.request.recv(65535)
            if not part:
                break
            chunks.append(part)
        _Collect.received.append(b"".join(chunks))


def _tcp_server(tls_context=None):
    _Collect.received = []

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

        def get_request(self):
            conn, addr = super().get_request()
            return (tls_context.wrap_socket(conn, server_side=True) if tls_context else conn), addr

    server = Server(("127.0.0.1", 0), _Collect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _wait_received():
    for _ in range(100):
        if _Collect.received:
            return _Collect.received[0]
        threading.Event().wait(0.05)
    raise AssertionError("nothing received")


def test_tcp_uses_octet_counting():
    server = _tcp_server()
    try:
        assert SyslogSink("127.0.0.1", server.server_address[1], "tcp").send(EVENT, "share")
        frame = _wait_received()
    finally:
        server.shutdown()
    length, _, message = frame.partition(b" ")
    assert int(length) == len(message) and b"CEF:0|" in message


@pytest.fixture
def certificate(tmp_path):
    crypto = pytest.importorskip("cryptography")  # noqa: F841
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test siem")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return {"ca": str(cert_file), "context": context}


def test_tls_checks_the_certificate(certificate):
    server = _tcp_server(certificate["context"])
    port = server.server_address[1]
    try:
        assert not SyslogSink("127.0.0.1", port, "tls").send(EVENT, "share")  # unknown CA
        assert SyslogSink("127.0.0.1", port, "tls", ca_file=certificate["ca"]).send(EVENT, "share")
        frame = _wait_received()
    finally:
        server.shutdown()
    assert b"CEF:0|" in frame


def test_unreadable_ca_file_is_a_config_error(tmp_path):
    with pytest.raises(AlertConfigError):
        SyslogSink("h", transport="tls", ca_file=str(tmp_path / "missing.pem"))


# --- email -----------------------------------------------------------------------------


class _Smtp(socketserver.StreamRequestHandler):
    """Just enough SMTP to accept one message; offers no STARTTLS."""

    messages: list = []

    def handle(self):
        self.wfile.write(b"220 test\r\n")
        data_mode, lines = False, []
        for raw in self.rfile:
            line = raw.decode().rstrip("\r\n")
            if data_mode:
                if line == ".":
                    _Smtp.messages.append("\n".join(lines))
                    data_mode, lines = False, []
                    self.wfile.write(b"250 queued\r\n")
                else:
                    lines.append(line)
                continue
            verb = line.split(" ")[0].upper()
            if verb == "EHLO":
                self.wfile.write(b"250-test\r\n250 SIZE 1000000\r\n")
            elif verb == "DATA":
                data_mode = True
                self.wfile.write(b"354 go\r\n")
            elif verb == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


@pytest.fixture
def smtp():
    _Smtp.messages = []
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Smtp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def test_email_to_a_local_relay(smtp):
    sink = EmailSink("127.0.0.1", smtp, "scanner@example.com", ["soc@example.com"], security="none")
    assert sink.send(_for_sink(EVENT, sink), "share")
    [message] = _Smtp.messages
    assert "Subject: [Privacy Classifier] share: New personal data found" in message
    assert "Message-ID: <ev-1@privacy-classifier>" in message
    assert "By tier: CONFIDENTIAL:2,RESTRICTED:1" in message
    assert "Masked paths" not in message


def test_email_refuses_to_send_without_tls(smtp):
    sink = EmailSink("127.0.0.1", smtp, "scanner@example.com", ["soc@example.com"])  # starttls
    assert not sink.send(EVENT, "share")  # the server offers no STARTTLS
    assert _Smtp.messages == []


def test_plaintext_email_only_to_localhost(tmp_path):
    with pytest.raises(AlertConfigError):
        EmailSink("smtp.example.com", 25, "a@example.com", ["b@example.com"], security="none")
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: x\nsource: {kind: fs, root: /data}\nalerts:\n"
                    "  - {kind: email, smtp_host: smtp.example.com, security: none, "
                    "sender: a@example.com, recipients: [b@example.com]}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# --- delivery semantics ----------------------------------------------------------------------


class _Fake:
    def __init__(self, ok, include_paths=False, key=None):
        self.ok, self.include_paths, self.seen = ok, include_paths, []
        self.key = key or f"fake:{id(self)}"

    def send(self, event, source):
        self.seen.append(event.payload)
        return self.ok


def test_refused_delivery_stays_pending_and_paths_go_only_where_asked(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    (root / "a.txt").write_text("contact asha@example.com")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()  # nothing listens here
    job = Job.model_validate({"version": 1, "name": "share", "source": {"kind": "fs", "root": str(root)},
                              "alerts": [{"kind": "syslog", "host": "127.0.0.1", "port": port,
                                          "transport": "tcp", "include_paths": True}]})
    outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                      settings=Settings(provider="none", ocr=False),
                      config=RunnerConfig(60, 120, 300))
    assert outcome.summary["alerts"]["pending"] == 1

    with_paths, without = _Fake(True, include_paths=True), _Fake(True)
    source_id = store.ensure_source("share", "fs")
    assert drain(store, source_id, "share", [with_paths, without], 0)["sent"] == 1
    assert "locators" in with_paths.seen[0] and "locators" not in without.seen[0]
    store.close()


class _SmtpRefusingOne(_Smtp):
    def handle(self):
        self.wfile.write(b"220 test\r\n")
        data_mode, lines = False, []
        for raw in self.rfile:
            line = raw.decode().rstrip("\r\n")
            if data_mode:
                if line == ".":
                    _Smtp.messages.append("\n".join(lines))
                    data_mode, lines = False, []
                    self.wfile.write(b"250 queued\r\n")
                else:
                    lines.append(line)
                continue
            verb = line.split(" ")[0].upper()
            if verb == "EHLO":
                self.wfile.write(b"250 test\r\n")
            elif verb == "RCPT" and "refused@" in line:
                self.wfile.write(b"450 try later\r\n")
            elif verb == "DATA":
                data_mode = True
                self.wfile.write(b"354 go\r\n")
            elif verb == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


# Decided in the 2026-11-16 /review of PR #2: a recipient the server refused while
# others accepted is logged (a count, no address) and the alert counts as
# delivered; resending would repeat it to everyone, on every run, while a dead
# address keeps refusing. Every recipient refused leaves it pending.
def test_partly_refused_email_is_logged_not_resent_and_fully_refused_stays_pending(caplog):
    import logging

    _Smtp.messages = []
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SmtpRefusingOne)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        partly = EmailSink("127.0.0.1", port, "s@example.com",
                           ["soc@example.com", "refused@example.com"], security="none")
        with caplog.at_level(logging.WARNING):
            assert partly.send(EVENT, "share")
        assert "refused@example.com" not in caplog.text
        assert any(getattr(r, "refused", 0) == 1 for r in caplog.records)
        nobody = EmailSink("127.0.0.1", port, "s@example.com", ["refused@example.com"],
                           security="none")
        assert not nobody.send(EVENT, "share")
    finally:
        server.shutdown()


# --- per-destination delivery (TODOS: one failing destination resent to the others) -----


def _pending_alert(tmp_path):
    """A store holding one pending new_findings alert for job "share"."""
    root = tmp_path / "share"
    root.mkdir()
    (root / "a.txt").write_text("contact asha@example.com")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()  # nothing listens here, so the run leaves its alert pending
    job = Job.model_validate({"version": 1, "name": "share", "source": {"kind": "fs", "root": str(root)},
                              "alerts": [{"kind": "syslog", "host": "127.0.0.1", "port": port,
                                          "transport": "tcp"}]})
    run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
            settings=Settings(provider="none", ocr=False), config=RunnerConfig(60, 120, 300))
    return store, store.ensure_source("share", "fs")


def test_a_failing_destination_does_not_make_the_others_receive_the_alert_again(tmp_path):
    store, source_id = _pending_alert(tmp_path)
    working, broken = _Fake(True, key="webhook:a"), _Fake(False, key="email:b")
    assert drain(store, source_id, "share", [working, broken], 0) == {"sent": 0, "failed": 1}
    assert len(working.seen) == 1 and len(broken.seen) == 1
    assert store.event_counts() == {"pending": 1}

    for _ in range(2):  # later runs: the broken one is retried, the working one is not
        assert drain(store, source_id, "share", [working, broken], 0)["failed"] == 1
    assert len(working.seen) == 1 and len(broken.seen) == 3

    broken.ok = True
    assert drain(store, source_id, "share", [working, broken], 0) == {"sent": 1, "failed": 0}
    assert len(working.seen) == 1 and len(broken.seen) == 4
    assert store.event_counts() == {"sent": 1}
    store.close()


def test_a_destination_added_later_still_gets_a_pending_alert(tmp_path):
    store, source_id = _pending_alert(tmp_path)
    first, broken = _Fake(True, key="webhook:a"), _Fake(False, key="email:b")
    drain(store, source_id, "share", [first, broken], 0)
    added = _Fake(True, key="syslog:c")
    broken.ok = True
    assert drain(store, source_id, "share", [first, broken, added], 0)["sent"] == 1
    assert [len(s.seen) for s in (first, broken, added)] == [1, 2, 1]
    store.close()


def test_a_delivery_is_not_recorded_under_an_expired_claim(tmp_path):
    store, _ = _pending_alert(tmp_path)
    now = store.clock()
    store.clock = lambda: now
    [stale] = store.claim_events(1000)
    store.clock = lambda: now + 2000
    [current] = store.claim_events(1000)  # the claim expired and another drain took it
    assert not store.record_delivery(stale, "webhook:a")
    assert store.record_delivery(current, "webhook:a")
    store.release_event(current)
    [again] = store.claim_events(0)
    assert again.delivered == ("webhook:a",)
    store.close()


def test_destination_keys_are_stable_hashes_without_urls_or_addresses():
    from pii_app.jobs.alerts import WebhookSink

    url = "https://hooks.example.com/T0/secret-token"
    hook = WebhookSink(url)
    assert hook.key == WebhookSink(url).key and "secret-token" not in hook.key
    assert hook.key != WebhookSink(url + "x").key
    mail = EmailSink("smtp.example.com", 587, "s@example.com", ["soc@example.com"])
    assert "example" not in mail.key
    assert mail.key == EmailSink("smtp.example.com", 587, "s@example.com", ["soc@example.com"]).key
    assert mail.key != EmailSink("smtp.example.com", 587, "s@example.com", ["it@example.com"]).key
    assert SyslogSink("h", transport="udp").key != SyslogSink("h", transport="tcp").key


# State-machines review (TODOS "Smaller items"): an alert whose findings were all
# suppressed before delivery is closed as "suppressed" and reaches no destination.
def test_an_alert_whose_findings_were_all_suppressed_is_closed_not_sent(tmp_path):
    import sqlalchemy as sa

    store, source_id = _pending_alert(tmp_path)
    with store.engine.connect() as conn:
        ids = conn.execute(sa.select(store_mod.findings.c.id)).scalars().all()
    assert ids
    for finding_id in ids:
        store.suppress_finding(finding_id, "test value", "asha")
    sink = _Fake(True)
    assert drain(store, source_id, "share", [sink], 0) == {"sent": 0, "failed": 0}
    assert sink.seen == [] and store.event_counts() == {"suppressed": 1}
    store.close()
