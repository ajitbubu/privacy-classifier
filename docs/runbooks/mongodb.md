# MongoDB sources

A scheduled job can scan the collections of a MongoDB deployment with
`source: {kind: mongodb}` (gap T56). Each collection is one asset. Each document is read
as a line of JSON, as a `.jsonl` file is, so a finding's location is a field path
(`*/contact/email`), never a document's id.

Tested against MongoDB 7 in Docker (`tests/integration/test_mongodb_connector.py`).

## What you need

- **The `mongodb` extra** (pymongo): `pip install -e ".[mongodb]"`, or the image built with
  `--build-arg EXTRAS="gliner2 postgres mongodb"`.
- **A user with the `read` role**, on the databases to scan and nothing more. MongoDB has no
  read-only connection setting, so the user's role is what keeps the scanner from writing.
  For example:
  ```js
  use admin
  db.createUser({user: "scanner", pwd: passwordPrompt(),
                 roles: [{role: "read", db: "crm"}, {role: "read", db: "hr"}]})
  ```
- **The connection URL in a file** only the scanner's user can read, mounted as a secret. It
  holds the password, for example
  `mongodb://scanner:<password>@db1.internal:27017,db2.internal:27017/?replicaSet=rs0&authSource=admin&tls=true`.
  Use `tls=true` unless the network is your own. Reads prefer a secondary when there is one.

## The job file

```yaml
version: 1
name: crm-mongo
source:
  kind: mongodb
  url_secret: /run/secrets/mongodb.url
  databases: [crm, hr]            # default: every database the user can list but admin, local, config
  include: ["*"]                  # collection or database.collection patterns
  exclude: ["*.audit_*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
interval_minutes: 1440
```

Then run `privacy-scan sources test --job crm-mongo.yaml`. It lists the collections and
reads one document.

## How it reads

- **sampled:** `sample_rows` random documents from MongoDB's `$sample` stage. A collection
  with no more documents than that is read whole. The total is MongoDB's quick estimate,
  so the coverage reads `sampled:1000/~250000`.
- **full:** every document. A collection whose documents come to more than the extraction
  limit is refused (`collection_too_large`), never cut short. Use `sampled` for it.
- **metadata_only:** field paths only, from a sample (candidates by name, never findings).
  No value is kept.
- **Value types:** ObjectIds, dates, decimals and UUIDs are read as text. Binary values (files
  stored in a document, BinData) are left out and counted, and that collection is then
  `partial:binary_fields_skipped`.
- **What isn't listed:** views, `system.*` collections, and the `admin`, `local` and `config`
  databases.
- **Every run reads every collection again,** because documents change in place.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `mongodb_driver_missing` | The `mongodb` extra is not installed | Install it, or use the image built with it |
| `mongodb_url_secret_unreadable` | The URL file is missing or unreadable | Mount the secret; check its owner |
| `mongodb_url_invalid` | The file does not hold a valid MongoDB URL | Check the URL's form (`mongodb://` or `mongodb+srv://`) |
| `mongodb_unreachable` | No server answered within 10 s (host, port, firewall, TLS, replica set name) | Check each; the code never says which, because the driver's message holds the host |
| `mongodb_auth_failed` | Wrong user or password, or the wrong `authSource` | Check the URL's credentials and `authSource` |
| `mongodb_forbidden` | The user may not list a database named in `databases` | Grant `read` on it, or remove it from the job |
| `mongodb_list_failed` | The databases or collections could not be listed | Run `sources test` |
| `permission_denied` | One collection could not be read | Grant `read`, or exclude it |
| `collection_read_failed` | One collection's read failed (a cursor killed, a timeout) | Run again; exclude it if it repeats |
| `collection_too_large` | A full read would be over the extraction limit | Use `mode: sampled` for it |

Errors never carry the URL, a host, a user or a value.

## Limits

- No schema drift alerts. Documents have no fixed columns, and a sample's fields vary from
  run to run, so comparing them would raise false alerts.
- No retention rules by field.
- No change watch: `watch: true` does not apply.
