# Firebase sources

A scheduled job, or a source added in the web UI (Sources, Firebase, Set up), scans one Firebase
project with `source: {kind: firebase}` (gap T101). It covers four parts, each on by default:

| Part | Assets | Read as |
|---|---|---|
| Cloud Firestore (`firestore`) | one per collection ID, `firestore/<id>` | JSON documents, like MongoDB |
| Authentication users (`users`) | one, `auth/users` | the user accounts, as JSON documents |
| Cloud Storage files (`storage`) | one per file, `storage/<path>` | files, like S3 and Google Drive |
| Realtime Database (`realtime_database`) | one per top-level key, `rtdb/<key>` | that key's children, as JSON documents |

**Not yet run against a real project.** The connector follows Google's documented REST APIs
(Firestore v1, Identity Toolkit v1, Cloud Storage JSON v1, Realtime Database REST). It is tested
against a local fake built to the same shapes. Before relying on it, run it against a test project
([real-service-tests.md](real-service-tests.md), `PII_TEST_FIREBASE_*`).

## What you need

- **A service account with viewer roles only.** In the project's Google Cloud console, go to IAM
  and Admin, then Service Accounts. Create one for the scanner, create a JSON key for it, and
  grant it only the roles for the parts you scan:
  - Cloud Datastore Viewer (`roles/datastore.viewer`) for Firestore
  - Firebase Authentication Viewer (`roles/firebaseauth.viewer`) for users
  - Storage Object Viewer (`roles/storage.objectViewer`) on the bucket for files
  - Firebase Realtime Database Viewer (`roles/firebasedatabase.viewer`) for the Realtime Database

  The token asks only for the scopes of the parts chosen. The scanner never writes, but read-only
  is what the roles grant, so grant nothing more.
- **The key**: put the JSON key in a file only the scanner's user can read, or paste it in the
  panel, where it is kept encrypted under `PII_SOURCE_KEY_FILE`.
- **The project ID**: in the Firebase console, Project settings, General.
- **Outbound https from the scanner** to `oauth2.googleapis.com`, `firestore.googleapis.com`,
  `identitytoolkit.googleapis.com`, `storage.googleapis.com` and the database's host
  (`*.firebaseio.com` or `*.firebasedatabase.app`). There is no air-gapped mode.

## The job file

```yaml
version: 1
name: shop-app
source:
  kind: firebase
  project_id: shop-app-1234
  credentials_secret: /run/secrets/firebase-scanner-key.json
  # every part is on by default; turn off the ones you do not want
  realtime_database: false
  # database: (default)             # a named Firestore database's ID
  # database_url: https://shop-app-1234-default-rtdb.europe-west1.firebasedatabase.app
  # storage_bucket: shop-app-1234.appspot.com
  include: ["*"]                    # Firestore collection IDs and Realtime Database keys
  exclude: ["audit_*"]
  file_include: ["**"]              # Storage paths
  mode: sampled                     # sampled | full | metadata_only
  sample_rows: 1000
```

## What is read, and how

- **Firestore.** The scanner lists the top-level collections. It then checks the first few
  documents of each for subcollections, up to three levels down. Each collection ID is read as a
  collection group: every collection with that ID, at any depth. So `users/*/orders` and
  `shops/*/orders` are one asset, `firestore/orders`.
  - `sampled` reads the first `sample_rows` documents by ID. Firestore's automatic IDs are
    random, so these are a fair sample; IDs you set yourself may not be.
  - `full` reads every document and refuses a collection over the extraction limit, rather than
    cutting it short.
  - `metadata_only` keeps field paths only, never values.
  - Each document's fields become one JSON line. A finding's location is a field path
    (`*/contact/phone`), never a document ID. Bytes fields are left out and counted
    (`partial:binary_fields_skipped`). References to other documents are left out.
- **Users.** Accounts come from the Identity Toolkit admin API: email, phone, names, provider
  details and custom claims. **Password hashes and salts are never kept.** A sample has no known
  total, so it shows as `sampled:1000/1000+`.
- **Storage files.** Without `storage_bucket`, the scanner tries
  `<project>.firebasestorage.app`, then `<project>.appspot.com`. Each file's md5 and size are its
  change token: an unchanged file is not downloaded again. Types the scanner cannot read are
  counted, not listed.
- **Realtime Database.** Each top-level key is one asset. Each child is one JSON line; a plain
  value goes under its own key. `sampled` reads the first `sample_rows` children by key.
- Collections, users and database keys change in place, so every run reads them again. Files
  are skipped when unchanged.

A part the project has not set up is counted in the run's stats (`parts_not_set_up`), not an
error. If none of the chosen parts is set up, the source fails with `firebase_project_missing`.

## Error codes

| Code | Meaning | Fix |
|---|---|---|
| `firebase_credentials_unreadable` | The key file cannot be read | Check the path and its permissions |
| `firebase_credentials_invalid` | Not a service account's JSON key | Paste the whole key file |
| `firebase_auth_failed` | Google refused the key | The key was deleted or disabled: make a new one |
| `firebase_access_denied` | A part refused the service account | Grant that part's viewer role, or turn the part off |
| `firebase_project_missing` | None of the chosen parts exists | Check the project ID, bucket and database URL |
| `firebase_no_part_chosen` | Every part is off | Turn at least one on |
| `firebase_host_unexpected` | The database URL is not on a Firebase database host | Use the URL from the Realtime Database page |
| `firebase_endpoint_not_https` | An endpoint is not https | Use https |
| `firebase_unreachable` | No connection to Google | Allow outbound https to the hosts above |
| `firebase_throttled` | Google kept answering 429 | Run later, or lower `sample_rows` |
| `firebase_list_failed` | An answer the scanner did not expect | Report it with the run's ID |

For a single asset: `permission_denied`, `asset_vanished`, `throttled`,
`collection_read_failed`, `file_size_limit` and `collection_too_large` (full mode past the
extraction limit).
