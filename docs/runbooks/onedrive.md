# OneDrive sources

A scheduled job can scan one user's OneDrive for Business with `source: {kind: onedrive}`
(gap T60). It reads the drive as a SharePoint Online job reads a library: the same app
registration, the same listing and the same rules (connectors/sharepoint.py). Each file is
an asset, as in a folder job, and unchanged files are not downloaded again.

Written from the code and its tests against a fake of Microsoft Graph. It has not yet been
run against a real tenant (that test is T58).

## What you need

- **Outbound https from the scanner** to `login.microsoftonline.com` and
  `graph.microsoft.com`. An air-gapped site cannot use this source.
- **An app registration** in Microsoft Entra ID. The one a SharePoint Online job uses will do.
- **The Microsoft Graph application permission `Files.Read.All`**, with admin consent.
  It lets the app read every user's OneDrive, so guard its secret accordingly; the scanner
  itself reads only the user the job names.
- **A client secret** for the app, in a file only the scanner's user can read, mounted as a
  secret. It is a credential: rotate it as you would a password.
- **The user's sign-in name** (`alex@contoso.com`) or object ID. The user must have signed in
  to OneDrive once and have a licence that includes it, or there is no drive to read.

The app needs read permission only: the scanner never writes to a drive.

## Signing in as a person instead (web W43c)

In the web UI, OneDrive and SharePoint Online both offer a second way in: **OAuth 2.0 · sign in
with Microsoft (delegated)**. Scans then read as the person who signed in, with their access,
instead of the app's application permission, which reaches every user's drive and every site.

- In the app registration: a **Web** platform with the panel's **Registered callback URL**
  (this app's address followed by `/oauth/callback`) as a redirect URI, and the Microsoft Graph
  **delegated** permissions the panel lists (`offline_access User.Read Files.Read.All`, and
  `Sites.Read.All` for SharePoint) with admin consent.
- Give the tenant ID, client ID and client secret (typed, or a secret on the server), then
  **Sign In with Microsoft**: Microsoft's page opens in a window of its own. The panel then
  shows who signed in; Test Connection, then Save.
- The refresh token is kept on the server, encrypted with the source's other credentials; it
  never reaches the browser.
- If the user leaves, loses access, or the token is revoked or expires, scans fail with
  `onedrive_auth_failed` (or `sharepoint_auth_failed`): open the source and **Sign In to
  Microsoft Again**. Microsoft's refresh tokens end after a period without use (90 days by
  default, or as your Conditional Access policies say). Each scan gets a new refresh token from
  Microsoft and keeps it with the source (web W43d), so a source scanned at least that often
  stays signed in.
- A sign-in is held in the API process's memory for thirty minutes: with more than one API
  process, keep a sign-in on one (sticky sessions), or sign in again.

A job file cannot sign in: it uses the client credentials below.

## The job file

```yaml
version: 1
name: alex-onedrive
source:
  kind: onedrive
  tenant_id: contoso.onmicrosoft.com      # or the tenant's GUID
  client_id: 00000000-0000-0000-0000-000000000000
  client_secret_secret: /run/secrets/graph-client-secret
  user: alex@contoso.com
  folder: ""                              # a folder in the drive, or "" for all of it
  include: ["**"]
  exclude: ["Archive/**"]
interval_minutes: 1440
```

Then `privacy-scan sources test --job alex-onedrive.yaml`. It lists the files and downloads one.

In the web UI: Sources, OneDrive, Set up. The client secret is saved encrypted
(`PII_SOURCE_KEY_FILE`); a change of tenant or client ID needs it again.

## How it reads

The same as SharePoint Online: subfolders are read, unchanged files (by change token) are
skipped, throttling (429/503) waits for Retry-After up to 5 tries, and a file's download link
is followed without the token. Paths and names are masked before they are stored.

### Changes between full runs (gap T117 S9c)

Off unless the job asks. With

```yaml
changes: delta
changes_every_minutes: 60
```

`serve` reads only what changed every 60 minutes, from Graph's delta feed, between the full runs
(`interval_minutes`, still the reconciliation); `privacy-scan run --job job.yaml --changes` runs
one now. The first full run takes the starting point. A file deleted or moved out of the folder
is marked gone at that changes run; a renamed or moved folder's files are listed again. If Graph
says the starting point is too old (`onedrive_changes_expired`), changes wait for the next full
run. Sharing (permission) changes are not tracked. The same applies to SharePoint Online.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `onedrive_endpoint_not_https` | `graph_url` or `authority` is not https | Leave them at Microsoft's defaults |
| `onedrive_secret_unreadable` | The client secret file is missing or unreadable | Mount the secret; check its owner |
| `onedrive_auth_failed` | Wrong tenant, client ID or secret, or the secret expired | Check the app registration; create a new secret |
| `onedrive_unreachable` | No route to Microsoft (proxy, firewall, DNS) | Allow outbound https to the two hosts |
| `onedrive_access_denied` | The app lacks `Files.Read.All`, or admin consent was not granted | Grant the permission and consent |
| `onedrive_user_missing` | The user name is wrong, or the user has no OneDrive (never signed in, no licence) | Check the name; have the user open OneDrive once |
| `onedrive_folder_missing` | The job's `folder` does not exist in the drive | Check the folder path |
| `onedrive_throttled` | Graph stayed busy after 5 tries | Run less often |
| `onedrive_list_failed` | Graph answered the listing with another error | Run again; if it persists, check Microsoft's service status |

Errors never carry the secret, the token, file names or the user's name.

## Limits

- One user per source. For several users, add one source each.
- Files shared with the user but kept in someone else's drive are not read (they belong to
  that drive).
- No change watch: `watch: true` does not apply.
- Versions and the recycle bin are not scanned.
