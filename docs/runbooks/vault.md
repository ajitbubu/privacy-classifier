# The tokenize vault

The `tokenize` redaction style replaces a value with `[TYPE tok_...]` and keeps the original,
encrypted, in the vault. Only people with the `detokenize` permission can get a value back,
one recorded request at a time. Design: [docs/designs/tokenize-vault.md](../designs/tokenize-vault.md)
(gap T26c).

The vault holds personal data that outlives the scanned files. Turn it on only if someone
really needs values back; pseudonymize (`PII_PSEUDONYM_KEY_FILE`) already lets records be
joined without a way back.

## Turn it on

Set all three for both the API and the worker, then restart them. Set together or not at all;
anything else stops the process at start.

| Setting | What |
|---|---|
| `PII_VAULT_KEY_FILE` | 32 bytes (raw or 64 hex characters), owner-only. Create: `python -c "import secrets; print(secrets.token_hex(32))" > vault.key && chmod 600 vault.key`. Not the storage key, the fingerprint key ring or the pseudonym key. |
| `PII_VAULT_URL` | A database of its own (SQLAlchemy URL), not the store. The API, reports and the scheduled scanner never read it. Its tables are created on first start. |
| `PII_VAULT_RETENTION_DAYS` | Rows are deleted this many days after their last use (the worker sweeps every few minutes). |

Without them the style is not offered (`/v1/limits`) and is refused (`vault_not_configured`);
a worker without the vault leaves the file unredacted (`vault_unavailable`). Images and PDFs
get black boxes, so no token is made for them. Scheduled SQL copies (`privacy-scan transform`)
refuse tokenize.

A copy's tokens reach the vault only once the copy has passed its re-scan, all in one
transaction: a refused file leaves no rows. Folder copies (`privacy-scan redact`) save them
just before the copy is written, so a write that fails or is interrupted can leave rows (they
expire), never a copy whose tokens were not saved; uploads save them once the stored copy is
verified. If the vault changed in between (another process stored a value under another
token, a row was erased or swept), the file is made once more with the vault's tokens as
they are; refused again, no copy is kept and the file is reported as `vault_token_conflict`
(counted, for folder copies). Approve or run again for that file.

An erasure (`privacy-scan vault erase`) is never undone by a file that was being copied when
it ran. An erasure waits for any copy saving its tokens at that moment, and a file whose
tokens were chosen before an erasure of a value of the same data type adds no values of that
type: no copy is kept and the file is not retried (`vault_value_erased`). This holds per
file, from when that file's tokens are chosen: in an upload or folder run already under way,
files that reach the vault after the erasure are tokenized as usual, and store the erased
value again if they hold it. The audit keeps the data type, not the value, so an erasure
refuses new values of that type in every file in flight. Erase the value from the sources
too, and run or approve again only what still should be copied.

## Who may detokenize

A permission on a named key in `PII_API_KEYS_FILE`, separate from roles: no role, admin
included, implies it. Give it to as few people as possible.

```json
{"<sha256 of the key>": {"actor": "dpo", "role": "viewer", "permissions": ["detokenize"]}}
```

All keys of one person must list the same permissions.

## Get a value back

- API: `POST /v1/detokenize` with `{"token": "tok_...", "reason": "support case 12"}`. One token
  per request; a reason is required.
- On the host: `privacy-scan detokenize --token tok_... --reason "support case 12"` (recorded as
  `cli:<user>`).

Every request is written to the vault's `vault_audit` table before anything is returned,
failures too: who, when, which token, the reason, the result. The audit holds no values.
Requests are limited to 30 an hour per person (`rate_limited`). The value appears in the
response only; it is never logged.

## Erase a person's value

A data-subject erasure request deletes the value's row, so every token for it stops resolving:

- API (admin): `POST /v1/vault/erase` with `{"entity": "EMAIL", "value": "...", "reason": "..."}`.
- On the host: `echo -n "<value>" | privacy-scan vault erase --entity EMAIL --reason "..."`
  (the value is read from standard input, never from an argument, so it stays out of shell
  history).

Both are audited. "Delete Scan Files Now" deletes files, not tokens.

## Upkeep

- `privacy-scan vault sweep` deletes expired rows now (the worker also does it).
- Back up the vault database and its key separately, and protect both as the personal data
  they are. Losing the key makes every token unresolvable.

## Rotate the key

1. Make a new key, readable by its owner only: `openssl rand -hex 32 > vault-new.key &&
   chmod 600 vault-new.key`.
2. Stop the API and the worker. The vault records which key is active (`vault_meta`), and the
   rotation changes it in the same transaction, so a process still on the old key is refused
   (`vault_key_mismatch`, HTTP 503 from detokenize) rather than making rows the new key cannot
   read; stopping them first avoids those failures.
3. Back up the vault database.
4. `privacy-scan vault rotate-key --new-key-file vault-new.key --reason "<why>"`, with
   PII_VAULT_KEY_FILE still naming the current key. Every row is decrypted and encrypted again
   under the new key in one transaction, a page of rows at a time; tokens do not change, so every redacted copy still
   resolves. It prints the row count and the new key id. It refuses, changing nothing, when
   the current key does not read a row (`vault_key_mismatch`), when the new key is the same
   (`vault_key_unchanged`), or when the new key file is readable by others.
5. Point PII_VAULT_KEY_FILE at the new key and start the API and the worker.
6. Destroy the old key once no backup that needs it is kept.

The rotation is in the audit table (`rotate`). Not built: a second approver for detokenize.
