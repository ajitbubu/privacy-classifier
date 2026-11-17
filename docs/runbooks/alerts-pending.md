# Alerts were not delivered

## What you see
`privacy-scan run` exits 4, and its summary shows `"alerts": {"sent": 0, "failed": 1,
"pending": 1}` (numbers vary).

## Why
Alerts are written to the store in the same transaction that finishes the run, then
delivered to the job's webhook. An alert is marked sent only after the webhook answered
with a 2xx status. Anything else (an error status, a timeout, no connection) leaves it
pending. Nothing is dropped.

## What to do
1. Check the webhook receiver. The URL is in the file named by `url_secret` in the job
   file; it may contain a token, so do not paste it into a ticket.
2. `privacy-scan sources test --job job.yaml` confirms the secret file is readable. It does
   not send anything.
3. Run the job again once the receiver is back. Pending alerts are delivered at the start
   and at the end of every run of that job, oldest first.

## Syslog and email destinations
- **Syslog** (`kind: syslog`): a TCP or TLS alert counts as sent once the message is written;
  UDP once the datagram leaves (no acknowledgement exists, so UDP can lose alerts silently:
  prefer `transport: tls`). TLS checks the SIEM's certificate against the system store or
  `ca_file`; a certificate it cannot verify leaves the alert pending.
- **Email** (`kind: email`): sent once the SMTP server accepts it. STARTTLS (default) or TLS is
  required; a server that offers neither leaves the alert pending. `security: none` is
  accepted only for a relay on localhost.
- Every destination of a job must accept an alert before it is marked sent, so one failing
  destination makes the others receive it again on the next try.
- SIEM rules: the message is CEF (`CEF:0|Data Safeguard|Privacy Classifier|...`); the
  event id is `externalId`, the job name `cs1`, the run `cs2`. Severity: 8 for new
  Restricted findings, 7 for a failed run, 5 for other new findings or a partial run, 4 for
  schema drift.

## What the receiver must handle
- Delivery is at least once. A crash after sending but before the acknowledgement sends the
  same alert again. De-duplicate on `event_id` (also sent as the `Idempotency-Key` header).
- A "new findings" alert is rebuilt when it is sent. If a reviewer suppressed some of its
  findings while it was pending, they are left out; if all were suppressed, nothing is sent.

## Confirm
The next run exits 0 and shows `"pending": 0`.

## If an alert is claimed but never sent
A process that died mid-delivery leaves its alerts claimed. They become deliverable again
after `PII_ALERT_CLAIM_TTL_SECONDS` (default 300).
