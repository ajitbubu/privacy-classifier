# Rotating the fingerprint key

(The pseudonym key of the Hash and Pseudonymize redaction styles is a separate file; see the
last section.)

Detected values are never stored. Each finding stores a keyed hash (HMAC) of its value, so
the same value can be recognised on the next run. The key ring holds those keys.

## Key ring file
The file named by `PII_HMAC_KEYRING`. Mount it as a secret; never put keys in an
environment variable or the database.

```json
{"active": "k2", "keys": {"k1": "<64+ hex characters>", "k2": "<64+ hex characters>"}}
```

Key ids are 1 to 32 letters, digits, `_` or `-`. Each key is at least 32 bytes (64 hex
characters). Every key other than `active` is retired: still used to recognise old
findings, never to write new ones.

## Rotate
1. Generate a new key: `python -c "import secrets; print(secrets.token_hex(32))"`.
2. Add it to `keys` under a new id and set `active` to that id. Keep every old key.
3. Restart `privacy-scan serve`, the API and the worker so they load the new ring.

A finding stored under a retired key is recognised when its file is read again, and is then
rewritten to the active key. It is not reported as new and does not alert again, and a
reviewer's suppression stays with it.

Unchanged files are not read on every run, so old findings move to the new key gradually:
when a file changes, or at the job's periodic full rescan (`full_rescan_every`, default
every 7th run).

## Removing a retired key
Only when no stored finding uses it. Check in the store:

```sql
SELECT key_id, COUNT(*) FROM findings GROUP BY key_id;
```

Remove a key only when it no longer appears.

## If a key is lost or removed too early
This cannot be undone. Findings stored under that key can never be matched again:
- If the value is still in the file, it is reported as a new finding and alerts again.
- A suppression on the old finding no longer applies. List these for re-review with
  `GET /v1/sources/<job name>/suppressions` and look for `"orphaned": true`.

## `Key error:` at startup (exit code 2)
| Code | Meaning |
|---|---|
| `hmac_key_unavailable` | `PII_HMAC_KEYRING` is unset or the file is missing |
| `key_file_unreadable` | The file is not readable, or not valid JSON |
| `hmac_keyring_invalid` | The file is not `{"active": ..., "keys": {...}}` |
| `hmac_active_key_missing` | `active` does not name a key in `keys` |
| `hmac_key_id_invalid`, `hmac_key_invalid`, `hmac_key_too_short` | A key id or key value is malformed |

The scanner refuses to start rather than run without a key.

## Confirm
The first run after rotation shows `"new_findings": 0` for files that did not change.

## The pseudonym key (Hash and Pseudonymize styles)
The file named by `PII_PSEUDONYM_KEY_FILE` (gap T26a): 32 bytes, raw or as 64 hex characters,
readable by its owner only (`chmod 600`). Set it for both the API (Preview) and the worker
(redaction). Without it the two styles are not offered and are refused; a configured file that
is missing, readable by others or not 32 bytes stops the process at start
(`pseudonym_key_unreadable`, `pseudonym_key_insecure`, `pseudonym_key_invalid`).

Create one: `python -c "import secrets; print(secrets.token_hex(32))" > pseudonym.key && chmod 600 pseudonym.key`.

It is not the fingerprint key ring and must not be a copy of one of its keys: a redacted copy
must not be matchable against stored fingerprints.

There is no rotation. The same value gets the same code only under the same key; a new key
gives every value a new code, so copies redacted before and after cannot be joined. Anyone who
has the key can test whether a guessed value gives a code, so keep it as secret as the data.
