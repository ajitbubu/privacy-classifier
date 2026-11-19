"""Alert delivery from the store's outbox.

Delivery is at-least-once per destination: each destination that accepts an
event is recorded (alert_events.delivered_to), a retry sends only to the ones
that have not, and the event is acked once all have. A crash after sending but
before that record resends it to that destination. Receivers de-duplicate on
event_id. Payloads carry counts and ids, never detected values. Webhook URLs
can hold tokens, so they are never logged or included in errors.

Destinations: a webhook (JSON POST), syslog (RFC 5424 with a CEF body, over
UDP, TCP or TLS) and email (SMTP). Masked locators reach only a destination
whose job entry sets include_paths. Syslog over UDP has no acknowledgement:
a datagram that was sent counts as delivered, so UDP is best-effort.

Each event is composed immediately before it is sent (diff.compose_alert), so
a finding suppressed while its alert was pending is left out; an alert with
nothing left to report is closed as "suppressed" without being sent.
"""

import hashlib
import json
import logging
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..store.store import ClaimedEvent, Store

if TYPE_CHECKING:
    from email.message import EmailMessage
from .diff import compose_alert

log = logging.getLogger(__name__)


class AlertConfigError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def destination_key(kind: str, *parts: object) -> str:
    """A stable name for one destination, stored with each event it accepted.
    A hash: a webhook URL can hold a token, and addresses are not stored."""
    identity = json.dumps([kind, *parts], separators=(",", ":"))
    return f"{kind}:{hashlib.sha256(identity.encode()).hexdigest()[:16]}"


class WebhookSink:
    def __init__(self, url: str, timeout_seconds: float = 10.0, include_paths: bool = False):
        if not url.startswith(("https://", "http://")):
            raise AlertConfigError("webhook_url_invalid")
        self._url = url
        self.key = destination_key("webhook", url)
        self.timeout_seconds = timeout_seconds
        self.include_paths = include_paths

    def __repr__(self) -> str:
        return "WebhookSink(url=<secret>)"

    @classmethod
    def from_secret_file(cls, path: str, include_paths: bool = False) -> "WebhookSink":
        try:
            url = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            raise AlertConfigError("webhook_secret_unreadable") from None
        return cls(url, include_paths=include_paths)

    def send(self, event: ClaimedEvent, source: str) -> bool:
        body = json.dumps({
            "event_id": event.id,
            "kind": event.kind,
            "source": source,
            "payload": event.payload,
        }).encode("utf-8")
        request = urllib.request.Request(
            self._url, data=body, method="POST",
            headers={"Content-Type": "application/json", "Idempotency-Key": event.id},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                return bool(200 <= response.status < 300)
        except (urllib.error.URLError, TimeoutError, OSError):
            return False


# --- syslog / CEF (gap T19a) -------------------------------------------------------

EVENT_NAMES = {
    "new_findings": "New personal data found",
    "run_failed": "Scan run failed",
    "run_partial": "Scan run partly failed",
    "schema_drift": "Database schema changed",
}
MAX_LISTED = 50  # ids or paths per message; a syslog line must stay small


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("privacy-classifier")
    except Exception:  # not installed as a distribution
        return "0"


def cef_header(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def cef_value(value: object) -> str:
    return (str(value).replace("\\", "\\\\").replace("=", "\\=")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def severity(event: ClaimedEvent) -> int:
    """CEF severity, 0-10."""
    if event.kind == "new_findings":
        tiers = event.payload.get("by_tier", {})
        return 8 if tiers.get("RESTRICTED") else 5
    return {"run_failed": 7, "run_partial": 5, "schema_drift": 4}.get(event.kind, 3)


def _counts(mapping: dict[str, Any]) -> str:
    return ",".join(f"{key}:{value}" for key, value in sorted(mapping.items()))


def cef_message(event: ClaimedEvent, source: str) -> str:
    payload = event.payload
    ext = [("externalId", event.id), ("cs1Label", "source"), ("cs1", source),
           ("cs2Label", "runId"), ("cs2", payload.get("run_id", ""))]
    if event.kind == "new_findings":
        ext += [("cnt", payload.get("new_findings", 0)),
                ("cs3Label", "byTier"), ("cs3", _counts(payload.get("by_tier", {}))),
                ("cs4Label", "byDataType"), ("cs4", _counts(payload.get("by_entity", {})))]
        ids = payload.get("asset_ids", [])[:MAX_LISTED]
        ext += [("cs6Label", "assetIds"), ("cs6", ",".join(ids))]
        if "locators" in payload:
            ext += [("cs5Label", "maskedPaths"),
                    ("cs5", ",".join(payload["locators"][:MAX_LISTED]))]
    elif event.kind == "run_partial":
        ext += [("cs3Label", "failures"), ("cs3", _counts(payload.get("failures", {})))]
    elif event.kind == "run_failed":
        ext += [("cs3Label", "error"), ("cs3", payload.get("error", ""))]
    elif event.kind == "schema_drift":
        tables = payload.get("tables", [])
        ext += [("cnt", len(tables)),
                ("cs3Label", "newTables"), ("cs3", len(payload.get("new_table_asset_ids", []))),
                ("cs6Label", "assetIds"),
                ("cs6", ",".join(t["asset_id"] for t in tables[:MAX_LISTED]))]
    header = "|".join(cef_header(part) for part in (
        "CEF:0", "Data Safeguard", "Privacy Classifier", _version(), event.kind,
        EVENT_NAMES.get(event.kind, event.kind), severity(event)))
    return header + "|" + " ".join(f"{key}={cef_value(value)}" for key, value in ext)


class SyslogSink:
    """RFC 5424 messages with a CEF body. TCP and TLS use octet-counting framing
    (RFC 6587); TLS checks the server certificate against the system store or a
    given CA file."""

    def __init__(self, host: str, port: int | None = None, transport: str = "tls",
                 ca_file: str | None = None, include_paths: bool = False,
                 facility: int = 16, timeout_seconds: float = 10.0):
        self.host, self.transport = host, transport
        self.port = port or {"udp": 514, "tcp": 601, "tls": 6514}[transport]
        self.include_paths, self.facility, self.timeout = include_paths, facility, timeout_seconds
        self.key = destination_key("syslog", transport, host, self.port)
        self._context = None
        if transport == "tls":
            try:
                self._context = ssl.create_default_context(cafile=ca_file)
            except (OSError, ssl.SSLError):
                raise AlertConfigError("syslog_ca_unreadable") from None

    def __repr__(self) -> str:
        return f"SyslogSink(transport={self.transport})"

    def format(self, event: ClaimedEvent, source: str) -> bytes:
        level = severity(event)
        syslog_severity = 3 if level >= 8 else 4 if level >= 5 else 5
        stamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        hostname = (socket.gethostname() or "-")[:255].replace(" ", "-")
        head = (f"<{self.facility * 8 + syslog_severity}>1 {stamp} {hostname} privacy-scan - "
                f"{event.kind} - ")
        return (head + cef_message(event, source)).encode("utf-8")

    def send(self, event: ClaimedEvent, source: str) -> bool:
        message = self.format(event, source)
        try:
            if self.transport == "udp":
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.sendto(message, (self.host, self.port))
                return True
            framed = f"{len(message)} ".encode() + message
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as raw:
                if self._context is None:
                    raw.sendall(framed)
                else:
                    with self._context.wrap_socket(raw, server_hostname=self.host) as conn:
                        conn.sendall(framed)
            return True
        except (OSError, ssl.SSLError):
            return False


# --- email (gap T19a) ----------------------------------------------------------------

class EmailSink:
    """Plain-text email through SMTP. STARTTLS (or implicit TLS) with a checked
    certificate; plain SMTP only to localhost (a local relay)."""

    def __init__(self, host: str, port: int, sender: str, recipients: list[str],
                 security: str = "starttls", username: str | None = None,
                 password: str | None = None, include_paths: bool = False,
                 timeout_seconds: float = 15.0):
        if security == "none" and host not in ("localhost", "127.0.0.1", "::1"):
            raise AlertConfigError("email_plaintext_not_allowed")
        self.host, self.port, self.sender, self.recipients = host, port, sender, recipients
        self.security, self.username, self._password = security, username, password
        self.include_paths, self.timeout = include_paths, timeout_seconds
        self.key = destination_key("email", host, port, sender, sorted(recipients))

    def __repr__(self) -> str:
        return f"EmailSink(security={self.security})"

    def message(self, event: ClaimedEvent, source: str) -> "EmailMessage":
        from email.message import EmailMessage

        payload = event.payload
        lines = [f"Source: {source}", f"Event: {EVENT_NAMES.get(event.kind, event.kind)}",
                 f"Run: {payload.get('run_id', '')}", f"Event id: {event.id}", ""]
        if event.kind == "new_findings":
            lines += [f"New findings: {payload.get('new_findings', 0)}",
                      f"By tier: {_counts(payload.get('by_tier', {})) or 'none'}",
                      f"By data type: {_counts(payload.get('by_entity', {})) or 'none'}",
                      f"Assets (ids): {', '.join(payload.get('asset_ids', [])[:MAX_LISTED])}"]
            if "locators" in payload:
                lines.append("Masked paths: " + ", ".join(payload["locators"][:MAX_LISTED]))
        elif event.kind == "run_partial":
            lines.append(f"Failures: {_counts(payload.get('failures', {}))}")
        elif event.kind == "run_failed":
            lines.append(f"Error: {payload.get('error', '')}")
        elif event.kind == "schema_drift":
            lines.append(f"Tables changed: {len(payload.get('tables', []))}; "
                         f"new tables: {len(payload.get('new_table_asset_ids', []))}")
        lines += ["", "No detected values are included. Findings are candidates for review."]
        msg = EmailMessage()
        msg["Subject"] = f"[Privacy Classifier] {source}: {EVENT_NAMES.get(event.kind, event.kind)}"
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)
        msg["Message-ID"] = f"<{event.id}@privacy-classifier>"  # same id on a resend
        msg.set_content("\n".join(lines))
        return msg

    def send(self, event: ClaimedEvent, source: str) -> bool:
        import smtplib

        context = ssl.create_default_context()
        try:
            client: smtplib.SMTP
            if self.security == "tls":
                client = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout,
                                          context=context)
            else:
                client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            with client:
                if self.security == "starttls":
                    client.starttls(context=context)
                if self.username:
                    client.login(self.username, self._password or "")
                refused = client.send_message(self.message(event, source))
            if refused:
                # Accepted for some recipients: counted as delivered, because a
                # resend would repeat it to everyone on every run (and to every
                # other destination) while a dead address keeps refusing. The
                # count is logged; the addresses are not. Every recipient refused
                # raises, and the alert stays pending.
                log.warning("alert email refused by some recipients",
                            extra={"event_id": event.id, "refused": len(refused)})
            return True
        except (smtplib.SMTPException, OSError, ssl.SSLError):
            return False


def _secret(path: str, code: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise AlertConfigError(code) from None


def build_sink(alert: Any) -> "SyslogSink | EmailSink | WebhookSink":
    """The destination for one `alerts:` entry of a job file."""
    if alert.kind == "syslog":
        return SyslogSink(alert.host, alert.port, alert.transport, ca_file=alert.ca_file,
                          include_paths=alert.include_paths)
    if alert.kind == "email":
        password = (_secret(alert.password_secret, "email_password_unreadable")
                    if alert.password_secret else None)
        return EmailSink(alert.smtp_host, alert.port, alert.sender, alert.recipients,
                         security=alert.security, username=alert.username, password=password,
                         include_paths=alert.include_paths)
    return WebhookSink.from_secret_file(alert.url_secret, include_paths=alert.include_paths)


def _for_sink(event: ClaimedEvent, sink: object) -> ClaimedEvent:
    if "locators" in event.payload and not getattr(sink, "include_paths", False):
        return replace(event, payload={k: v for k, v in event.payload.items() if k != "locators"})
    return event


def drain(store: Store, source_id: str, source: str, sinks: list[Any],
          claim_ttl_ms: int) -> dict[str, int]:
    """Deliver this source's pending events. Returns counts of sent and failed;
    failed events stay pending and are retried by the next run, sent only to the
    destinations that have not accepted them yet."""
    sent = failed = 0
    while True:
        batch = store.claim_events(claim_ttl_ms, source_id=source_id)
        if not batch:
            break
        progressed = False
        for event in batch:
            outgoing = compose_alert(store, event)
            if outgoing is None:
                if store.ack_event(event, "suppressed"):
                    progressed = True
                continue
            done, lost = set(event.delivered), False
            for sink in sinks:
                if sink.key in done or not sink.send(_for_sink(outgoing, sink), source):
                    continue
                if not store.record_delivery(event, sink.key):
                    lost = True  # the claim expired and was taken over
                    break
                done.add(sink.key)
            if lost:
                continue
            if all(sink.key in done for sink in sinks):
                if store.ack_event(event):
                    sent += 1
                    progressed = True
            else:
                store.release_event(event)
                failed += 1
                log.warning("alert delivery failed", extra={"event_id": event.id})
        if not progressed:
            break  # every delivery in this batch failed; retry next run
    return {"sent": sent, "failed": failed}
