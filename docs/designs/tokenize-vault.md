# Tokenize with a vault: design for security review

Status: **approved by the owner on 2026-11-18 ("build it as designed") and built** (gap T26c).
Written 2026-11-18. Operating it: [docs/runbooks/vault.md](../runbooks/vault.md).

Decisions as built, with the recommendations below: (1) built; (2) its own database,
`PII_VAULT_URL`; (3) one token per value; (4) a `detokenize` permission per named key, no
second approver; (5) a key file; (6) `PII_VAULT_RETENTION_DAYS` is required, and a row's
expiry is renewed each time its value is tokenized again; (7) scheduled SQL copies refuse
tokenize. Not built: the re-encryption command for a new key (rows record their key id).

## What is asked

The engine plan lists `tokenize` as a redaction action: each value is replaced by a token, the
original is kept in a vault, and the token can be turned back into the value by an explicit
call (`detokenize`).

This is the first feature that keeps original values after a scan. Today the product stores
none: findings hold keyed hashes, previews are computed on request and never stored, upload
files are encrypted and deleted after `PII_RETENTION_DAYS`, and the hash and pseudonymize
styles (T26a) cannot be reversed. A vault turns the product into a store of personal data
that outlives the files it came from. That is the reason for this review.

## How it differs from what exists

| Style | Output | Reversible | Same value, same output |
|---|---|---|---|
| Label, black out, asterisks, partial, generalize | a mask | no | no (partial and generalize keep a part) |
| Hash, pseudonymize (T26a) | keyed HMAC code | no; a key holder can test a guess | yes |
| **Tokenize (this design)** | `[EMAIL ADDRESS tok_7Q2M…]` | **yes, with the vault and its key** | yes, within one vault |

If joining records is all that is needed, pseudonymize already does it. Tokenize is only for
the case where someone must later get the original value back (for example a support case
that needs to contact the person).

## Threat model

Assets: the original values in the vault; the vault key; the tokens in redacted copies.

| Actor | Has | Must not get |
|---|---|---|
| Reader of a redacted copy | tokens | values; a way to test guesses against tokens |
| API caller with `viewer` or `reviewer` role | scan results, previews | any value from the vault |
| Operator with read access to the store database | store tables | values (ciphertext only, key elsewhere) |
| Thief of a database backup | vault table | values (ciphertext only) |
| Compromised parser child (it reads untrusted files) | one object's storage subkey | the vault key, other vault rows |
| Someone allowed to detokenize | one value per audited request | bulk export; values without a recorded reason |

Out of scope: a host compromise that reads the API process's memory (it already sees values in
Preview), and key custody beyond a file (see open question 5).

## Proposed design

### Keys

- A new key file, `PII_VAULT_KEY_FILE` (32 bytes, owner-only, same rules as the pseudonym key).
  It is not the storage key, the fingerprint key ring or the pseudonym key.
- Two subkeys by HKDF-SHA256 with distinct `info`: one encrypts values (AES-256-GCM), one
  makes the lookup index (HMAC-SHA256). Each vault row records the key id, so a new key can
  be added and old rows re-encrypted by a command.
- Without the key file the `tokenize` style is not offered (as hash and pseudonymize, T26b).

### Vault rows

One row per distinct (data type, normalized value):

| Column | Content |
|---|---|
| `token` | `tok_` + 26 base32 characters (128 random bits); never derived from the value |
| `entity` | data type |
| `lookup` | HMAC(index subkey, entity, normalized value): finds an existing token for the same value |
| `ciphertext`, `nonce` | AES-GCM of the original value; additional data = token and entity |
| `key_id`, `created_ms`, `expires_ms`, `origin` | key used; retention; scan id or job name |

Random tokens with a lookup index give "same value, same token" without letting anyone derive
a token from a guess: testing a guess needs the index subkey.

### Where the vault lives

Recommended: its own database (`PII_VAULT_URL`), not the store. The API, reports and the
scheduled scanner read the store; none of them needs the vault. The plan's v1 default is
SQLite behind a `Vault` interface; PostgreSQL works the same way.

### Who sees values while tokenizing

The redaction writer runs in a child process that parses the untrusted file. It must never
hold the vault key. Proposed flow:

1. The parent asks a parsing child for the values of the spans to be tokenized (as Preview
   already does: the parent receives source text from such a child, in memory).
2. The parent looks up or creates tokens in the vault and drops the values.
3. The parent gives the writer child a map of span to token text; the child writes tokens
   exactly as it writes labels. The verification re-scan accepts the token's shape
   (`MASK_SHAPES`, T38/T39) and nothing else.

Values cross the parent/child pipe on one machine and are never written to disk unencrypted
or logged.

### Detokenize

- `POST /v1/detokenize` with one token and a required reason (free text, stored). No bulk
  call, no wildcard, no search by value.
- A new permission, `detokenize`, granted per named API key in `PII_API_KEYS_FILE`. It is not
  implied by `admin`: most installations should have nobody with it.
- Every call is written to an audit table before the value is returned: who, when, token,
  reason, result. Failed calls too. The audit table holds no values.
- Rate limited per caller. The value is returned once in the response and never logged.
- CLI equivalent `privacy-scan detokenize --token` for operators on the host, audited the same.

### Retention and erasure

- Rows expire after `PII_VAULT_RETENTION_DAYS` (no default: the setting is required to turn
  the vault on). A sweep deletes expired rows; their tokens then return "not found".
- A data-subject erasure request deletes rows by lookup (the value's index HMAC, as
  `/v1/lookup` already matches by fingerprint), so the person's tokens become unresolvable
  everywhere at once.
- "Delete Scan Files Now" deletes the files, not the tokens: tokens are meant to outlive
  the files. The confirmation must say so.

### Failure rules

- Vault unreachable or key missing: the file is not redacted (`vault_unavailable`), never
  written with another style.
- A token that does not decrypt (wrong key, tampered row): detokenize fails and is audited.

## What it would take to build

The `Vault` interface and its SQLite/PostgreSQL implementation; keys and settings; the
parent-side value read; the `tokenize` style in the writers, Preview, the API and the web
pages; detokenize with its permission, audit table and rate limit; the retention sweep and
erasure; migrations. Tests: no value in logs or store tables (a test greps both), the parser
child never receives the key, wrong role refused and audited, expired and erased tokens
unresolvable, and the shape check refuses a value left where a token was claimed.

## Decisions for the reviewer

1. **Build it at all?** Pseudonymize covers joining. Build tokenize only if there is a real
   need to recover values. If not, record in the spec that v1 has no reversible tokens.
2. **Vault database:** separate (recommended) or a table in the store.
3. **Tokens per value or per occurrence:** per value (recommended, joins work) links every
   occurrence of a value across files; per occurrence does not, but joins are lost.
4. **Who may detokenize** and whether a second person must approve each request.
5. **Key custody:** a file (as the other keys today) or a KMS/HSM. A KMS would be new
   infrastructure for this product.
6. **Retention:** a required number of days, or tied to each scan's own retention.
7. **Scheduled transformed copies (T27):** may they use `tokenize`? That would put tokens
   for database rows in the vault on every scheduled run.

## Alternatives considered

- **Format-preserving encryption (FPE):** reversible without a vault, but the key alone
  reverses every value in every copy, and a leaked key cannot be limited to one row or
  one person. The plan keeps FPE as an interface only; this design does not change that.
- **Encrypted values inside the redacted copy:** every copy would carry recoverable data;
  rejected.
- **Deterministic tokens (HMAC of the value):** no lookup table needed, but anyone with the
  key can test a guess against a token, which a reader of copies should not be able to do.
