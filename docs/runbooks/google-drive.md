# Google Drive sources

A scheduled job can scan the files in a Google Drive folder or shared drive with
`source: {kind: gdrive}` (gap T55). Each file is an asset, as in a folder job:
- unchanged files are not downloaded again;
- Google Docs, Sheets and Slides are exported (DOCX, XLSX, PDF) and scanned like those files.

Written from the code and its tests against a fake of Google's API. It has not yet been
run against a real drive (that test is T58).

## What you need

- **Outbound https from the scanner** to `oauth2.googleapis.com` and `www.googleapis.com`.
  An air-gapped site cannot use this source.
- **A Google Cloud project** with the Google Drive API enabled.
- **A service account** in that project, with a JSON key. Put the key file where only the
  scanner's user can read it, mounted as a secret. It is a credential: rotate it as you
  would a password.
- **Access for the service account.** Choose one:
  - **Share what to scan with it** (simplest). Share the folder with the service account's
    email as a Viewer, or add it to the shared drive as a Viewer. The job's `folder_id` is
    the last part of the folder's URL (`https://drive.google.com/drive/folders/<id>`). For a
    shared drive, set `drive_id` instead.
  - **Domain-wide delegation** (Google Workspace). A Workspace admin grants the service
    account's client ID the scope `https://www.googleapis.com/auth/drive.readonly` under
    Security, API controls, Domain-wide delegation. Then set `subject` to the user whose
    Drive to scan. `folder_id: root` is their My Drive.

The scanner asks only for `drive.readonly`: it cannot change or delete a file.

## Signing in as a person instead (web W43c)

In the web UI, Sources, Google Drive, Set up also offers **OAuth 2.0 · sign in with Google**:
no service account; scans read the folder as the person who signed in.

- In a Google Cloud project with the Drive API enabled: an **OAuth client ID** of type *Web
  application*, with the panel's **Registered callback URL** (this app's address followed by
  `/oauth/callback`) in its Authorized redirect URIs.
- On the OAuth consent screen, the scopes the panel lists: `openid`, `email` and
  `https://www.googleapis.com/auth/drive.readonly`. drive.readonly is a restricted scope: an
  *Internal* app (your Workspace's users only) needs no Google review; an *External* one does,
  and while it is in *Testing* its refresh tokens end after 7 days.
- Give the client ID and secret (typed, or a secret on the server), then **Sign In with
  Google**: Google's page opens in a window of its own and asks for consent (that is what makes
  Google give a lasting refresh token). The panel then shows who signed in; Test Connection,
  then Save.
- The refresh token is kept on the server, encrypted with the source's other credentials; it
  never reaches the browser. If it is revoked (the user's account settings, an admin, or six
  months without use), scans fail with `gdrive_auth_failed`: **Sign In to Google Again**.
- A job file cannot sign in: it uses a service account, below.

## The job file

```yaml
version: 1
name: team-drive
source:
  kind: gdrive
  credentials_secret: /run/secrets/gdrive-service-account.json
  folder_id: 1AbCdEfGhIjKlMnOpQrStUvWxYz     # or "root"; or set drive_id for a shared drive
  # drive_id: 0AbCdEfGhIjKlUk9PVA
  # subject: someone@example.com             # domain-wide delegation only
  include: ["**"]
  exclude: ["Archive/**"]
interval_minutes: 1440
```

Then `privacy-scan sources test --job team-drive.yaml`. It lists the files and downloads one.

## How it reads

- **Subfolders** are read too. A folder reached twice (Drive lets a folder have more than one
  parent) is read once. Shortcuts are never followed.
- **Google files** are exported, and their extension added to the name: `Budget` becomes
  `Budget.xlsx`. Forms, Drawings, Sites and other Google types are counted as unsupported.
- **Names:**
  - a "/" in a name becomes "_";
  - Drive allows two files with one name in one folder, so the second one (by id) is listed
    as `name~<start of its id>.ext`;
  - paths and names are masked before they are stored, as for any source.
- **Unchanged files** (by checksum and size, or a Google file's version) are skipped on
  later runs.
- Files in the trash are not listed.

### Changes between full runs (gap T117 S9c)

Off unless the job asks. With

```yaml
changes: delta
changes_every_minutes: 60
```

`serve` reads only what changed every 60 minutes, from Drive's changes feed, between the full
runs (`interval_minutes`, still the reconciliation); `privacy-scan run --job job.yaml --changes`
runs one now. The first full run takes the starting point (Drive's page token and the folders'
ids; never names). A file deleted, trashed or moved out of the folder is marked gone at that
changes run; a renamed or moved folder's files are listed again, a trashed one's are gone. Each
folder whose files changed is listed once, so a second file of the same name is named as a full
run names it. If Drive refuses the starting point (`gdrive_changes_expired`), changes wait for the
next full run. Sharing (permission) changes are not tracked. The account needs nothing more than
`drive.readonly`.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `gdrive_endpoint_not_https` | `api_url` or `token_url` is not https | Leave them at Google's defaults |
| `gdrive_credentials_unreadable` | The key file is missing or unreadable | Mount the secret; check its owner |
| `gdrive_credentials_invalid` | The file is not a service account JSON key | Download a new JSON key for the service account |
| `gdrive_auth_failed` | The key was deleted or disabled, delegation was not granted for `subject`, or the server's clock is far off | Check the key and the delegation; sync the clock (NTP) |
| `gdrive_unreachable` | No route to Google (proxy, firewall, DNS) | Allow outbound https to the two hosts |
| `gdrive_access_denied` | The Drive API is not enabled in the project, or the account may not list the folder | Enable the API; share the folder with the account |
| `gdrive_folder_missing` | Wrong `folder_id` or `drive_id`, or not shared with the account | Check the id from the folder's URL and its sharing |
| `gdrive_throttled`, `throttled` | Google stayed busy (429/503) after the retries | Run again later |
| `permission_denied` | One file cannot be downloaded: no download permission, or a Google file too large to export (Google's limit is 10 MB) | Share it, or exclude it |
| `file_size_limit` | The file is over the extraction limit | Exclude it, or split it |
| `asset_vanished` | A file listed earlier was deleted or moved | Nothing, if it was on purpose |
| `gdrive_changes_expired` | A changes run's starting point is no longer taken by Drive, or the HMAC key changed | Nothing: changes wait for the next full run |
| `gdrive_changes_failed` | Drive answered the changes feed in a shape it should not | Run again; the next full run takes a new starting point |

Errors never carry the key, the token, file names or ids.

## Limits

- Google's "rate limit exceeded" answers come as 403 and are not retried: that file is
  `permission_denied` for that run. The next run reads it again.
- No change watch: `watch: true` does not apply (`changes: delta` above reads Drive's feed
  instead).
- Comments, revisions and a file's older versions are not scanned.
