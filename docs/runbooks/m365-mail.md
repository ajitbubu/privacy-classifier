# Microsoft 365 Mail sources

A scheduled job can scan the mailboxes it lists with `source: {kind: m365mail}` (gap T63). It
reads only those mailboxes. Each message is an asset, read whole and scanned as an `.eml` file
is:

- headers;
- text and HTML bodies;
- attachments of the supported types (PDF, Office files, CSV, images with OCR...), one level
  deep. An attached message or an unsupported type is listed as skipped, never silently left
  out.

The app signs in as SharePoint Online's does ([onedrive.md](onedrive.md) has the shared
details).

In the web UI it can also sign in as a person (web W44): **OAuth 2.0 · sign in with Microsoft
(delegated)**, with the delegated scopes `offline_access User.Read Mail.Read Mail.Read.Shared`.
Scans then read only the listed mailboxes that person may open: their own, and shared mailboxes
they have Read access to; any other listed mailbox fails with `m365mail_access_denied`. The
steps and the refresh token's handling are OneDrive's ([onedrive.md](onedrive.md), "Signing in
as a person instead"). App registration with client credentials stays the way to scan many
mailboxes.

Written from the code and its tests against a fake of Microsoft Graph. It has not yet been run
against a real tenant (that test is T58).

## What you need

- **Outbound https from the scanner** to `login.microsoftonline.com` and `graph.microsoft.com`.
- **An app registration** in Microsoft Entra ID, with the Microsoft Graph **application**
  permission **Mail.Read** and admin consent, and a client secret.
- **Narrow the app to the listed mailboxes.** Mail.Read reaches every mailbox in the tenant;
  the scanner reads only the ones the source lists, but the app itself could read the rest.
  In Exchange Online PowerShell, put the mailboxes in a mail-enabled security group, then:
  ```powershell
  New-ApplicationAccessPolicy -AppId <client-id> -PolicyScopeGroupId scanned-mailboxes@contoso.com `
    -AccessRight RestrictAccess -Description "Privacy scanner: these mailboxes only"
  Test-ApplicationAccessPolicy -Identity hr@contoso.com -AppId <client-id>
  ```
  A mailbox outside the policy then fails with `m365mail_access_denied`.
- **The client secret** in a file only the scanner's user can read, mounted as a secret, or
  saved in the web UI (typed, or a secret on the server).

## The job file

```yaml
version: 1
name: hr-mail
source:
  kind: m365mail
  tenant_id: contoso.onmicrosoft.com
  client_id: 00000000-0000-0000-0000-000000000000
  client_secret_secret: /run/secrets/graph-client-secret
  mailboxes: [hr@contoso.com, payroll@contoso.com]
  since_days: 365                 # optional: only messages received in the last year
interval_minutes: 1440
```

Then `privacy-scan sources test --job hr-mail.yaml`. It lists the messages and reads one.

In the web UI: Sources, Microsoft 365 Mail, Set up.

## How it reads

- **Every folder** of each listed mailbox is read, Deleted Items included. Paging follows
  Graph's next links, which must stay on Graph.
- **Unchanged messages** (by their change key) are skipped on later runs.
- **A message over the extraction limit** (attachments included) is refused with
  `file_size_limit`, never cut short.
- **Locators** are the mailbox and the message's ID, masked before they are stored. Subjects
  and senders are never locators.
- **Throttling** (429/503) waits for Retry-After, up to 5 tries per request; a wait past 60 s
  is never slept: the message is recorded throttled and read next run (gap T117).

### Changes between full runs (gap T117 S9c)

Off unless the job asks. With

```yaml
changes: delta
changes_every_minutes: 60
```

every run lists mail through Graph's delta feeds (the mailbox's folders, then each folder's
messages), and `serve` reads only what changed every 60 minutes between the full runs
(`interval_minutes`, still the reconciliation); `privacy-scan run --job job.yaml --changes` runs
one now. The first full run takes the starting point. A message deleted or moved out of a folder
is marked gone at that changes run (a moved message comes back under its new folder with a new
ID); a deleted folder's messages are gone with it. The starting point keeps folder IDs and
Graph's links with the mailbox replaced by a placeholder: never addresses. If Graph says it is
too old (`m365mail_changes_expired`), changes wait for the next full run.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `m365mail_endpoint_not_https` | `graph_url` or `authority` is not https | Leave them at Microsoft's defaults |
| `m365mail_secret_unreadable` | The client secret file is missing or unreadable | Mount the secret; check its owner |
| `m365mail_auth_failed` | Wrong tenant, client ID or secret, or the secret expired | Check the app registration; create a new secret |
| `m365mail_unreachable` | No route to Microsoft (proxy, firewall, DNS) | Allow outbound https to the two hosts |
| `m365mail_access_denied` | No Mail.Read (or no admin consent), or the mailbox is outside the app's access policy | Grant it, or add the mailbox to the policy's group |
| `m365mail_mailbox_missing` | A listed address is not a mailbox in the tenant | Check the address |
| `m365mail_throttled` | Graph stayed busy after 5 tries | Run less often, or set `since_days` |
| `m365mail_list_failed` | Graph answered the listing with another error, or a next link left Graph | Run again; if it persists, check Microsoft's service status |
| `m365mail_changes_expired` | A changes run's starting point is too old for Graph, or the HMAC key changed | Nothing: changes wait for the next full run |
| `permission_denied`, `asset_vanished` | One message: no longer readable, or deleted since it was listed | Nothing, if on purpose |
| `file_size_limit` | One message over the extraction limit | Expected for very large attachments |

Errors never carry the secret, the token, addresses or subjects.

## Limits

- Only the listed mailboxes. Shared mailboxes are listed like any other, by their address.
- Archive mailboxes, calendar items and Teams chats are not read.
- No change watch: `watch: true` does not apply (`changes: delta` above reads Graph's feed instead).
- A job file signs in with the app's client credentials only.
