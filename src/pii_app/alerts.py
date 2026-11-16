"""Alert delivery from the store's outbox.

Delivery is at-least-once: an event is acked only after every sink accepted it,
and a crash after sending but before the ack resends it. Receivers de-duplicate
on event_id. Payloads carry counts and ids, never detected values. Webhook URLs
can hold tokens, so they are never logged or included in errors.

Each event is composed immediately before it is sent (diff.compose_alert), so
a finding suppressed while its alert was pending is left out; an alert with
nothing left to report is closed as "suppressed" without being sent.
"""

import json
import logging
import urllib.error
import urllib.request
from pathlib import Path

from .diff import compose_alert
from .store import ClaimedEvent, Store

log = logging.getLogger(__name__)


class AlertConfigError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class WebhookSink:
    def __init__(self, url: str, timeout_seconds: float = 10.0):
        if not url.startswith(("https://", "http://")):
            raise AlertConfigError("webhook_url_invalid")
        self._url = url
        self.timeout_seconds = timeout_seconds

    def __repr__(self) -> str:
        return "WebhookSink(url=<secret>)"

    @classmethod
    def from_secret_file(cls, path: str) -> "WebhookSink":
        try:
            url = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            raise AlertConfigError("webhook_secret_unreadable") from None
        return cls(url)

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
                return 200 <= response.status < 300
        except (urllib.error.URLError, TimeoutError, OSError):
            return False


def drain(store: Store, source_id: str, source: str, sinks: list[WebhookSink],
          claim_ttl_ms: int) -> dict[str, int]:
    """Deliver this source's pending events. Returns counts of sent and failed;
    failed events stay pending and are retried by the next run."""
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
            if all(sink.send(outgoing, source) for sink in sinks):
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
