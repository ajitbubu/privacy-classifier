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
- There is no key rotation command yet: each row records its key id, but a new key cannot read
  old rows. Changing the key means old tokens stop resolving.
