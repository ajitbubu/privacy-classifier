# Highspot sources

A scheduled job, or a source added in the web UI (Sources, Highspot, Set up), scans the files in
a Highspot instance's spots with `source: {kind: highspot}` (gap T100): decks, documents, PDFs
and the other types the scanner reads, each read as a file.

**Not yet run against a real instance.** Highspot publishes no public API reference. This
connector follows the requests of a working open-source client (Onyx's Highspot connector) and
is tested against a local fake built to the same shapes. Before relying on it, run it against a
test instance ([real-service-tests.md](real-service-tests.md), `PII_TEST_HIGHSPOT_*`). If
Highspot answers in a shape the connector does not know, the source fails with
`highspot_list_failed`: it never reports an empty scan.

## What you need

- **API access enabled** for your instance. Highspot support turns it on; it may be part of a
  paid plan. Without it, listing fails with `highspot_forbidden`.
- **The API user**: the scanner reads as the Highspot user whose key it uses. Give that user
  view access to the spots to scan, and nothing more; what it cannot see or download is not
  read.
- **The API URL, key and secret**: signed in as that user, Settings, Developer, Basics (generate
  a key and secret if there are none). The API URL is your instance's host, such as
  `https://api-su2.highspot.com/v1.0`. Put the secret in a file only the scanner's user can
  read, or in the panel (kept encrypted under `PII_SOURCE_KEY_FILE`).
- **Outbound https from the scanner to the API host**, and to Highspot's file storage if
  downloads redirect there.

## The job file

```yaml
version: 1
name: content
source:
  kind: highspot
  api_url: https://api-su2.highspot.com/v1.0
  client_key: <api-key>
  client_secret_secret: /run/secrets/highspot.secret
  include: ["*"]        # spot titles
  exclude: []
```

Then `privacy-scan sources test --job content.yaml`.

## How it reads

- **Spots**: those the API user may view, matched by title with `include`/`exclude`. Titles
  are used for matching only; locators carry ids: `spots/<spot id>/<item id>/<file name>`.
- **Items**: an item is read when it holds a file the user may download, of a type the
  extractors read. Web links and items without a file (`items_without_file`), items the user may
  not download (`items_not_downloadable`) and other types (video, audio) are counted, not read.
  An item in several spots is read once.
- **Unchanged items are skipped**: the change token is the item's `date_updated`.
- **Downloads** go to the API host with the key and secret. If Highspot redirects a download to
  file storage, it is followed once, without them, to https only.
- API use: the spot list, each spot's item list (100 a page), an item's details when the list
  leaves them out, and one download per new or changed item. Answers of 429 are waited out.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `highspot_auth_failed` | Wrong key or secret, or regenerated | Enter the current key and secret |
| `highspot_forbidden` | API access not enabled or not licensed for the instance | Ask Highspot support to enable API access |
| `highspot_secret_unreadable` | The secret file is missing or unreadable | Mount the secret; check its owner |
| `highspot_host_unexpected` | `api_url` is not on a highspot.com host | Use the API URL from Settings, Developer, Basics |
| `highspot_endpoint_not_https` | `api_url` is not https | Use https |
| `highspot_unreachable` | No route to the API host | Allow outbound https to it |
| `highspot_list_failed` | Spots or items could not be listed, or the answer was not in the shape the connector knows | Run `sources test`; if it repeats, report it with the instance's API version |
| `permission_denied` | The user may not download one item | Grant access, or ignore it |
| `asset_vanished` | An item was deleted | Nothing, if on purpose |
| `file_size_limit` | A file is over the extraction limit | Nothing; it is reported, not read |
| `read_failed` | A download failed, or redirected to plain http | Run again; report it if it repeats |
| `throttled` | Highspot stayed busy after the retries | Run again later |

Errors never carry the key, the secret, titles or values.

## Limits

- Web links are not followed; an item's title and description are not scanned, only its file.
- No change watch: `watch: true` does not apply.
