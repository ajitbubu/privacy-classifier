"""The tokenize vault (gap T26c; engine plan R-POL-4; design docs/designs/tokenize-vault.md,
approved 2026-11-18).

The `tokenize` redaction style replaces a value with `[TYPE tok_...]` and keeps the original
here, encrypted, so that someone with the `detokenize` permission can get it back, one
audited request at a time.

- Its own database (PII_VAULT_URL) and key (PII_VAULT_KEY_FILE): not the store, the storage
  key, the fingerprint key ring or the pseudonym key. Two subkeys by HKDF-SHA256: one
  encrypts values (AES-256-GCM, additional data = token and data type), one makes the
  lookup index (HMAC-SHA256 of the data type and the normalized value).
- One random token per (data type, value): `tok_` + 26 base32 characters (128 random bits),
  never derived from the value. The lookup index finds the token for a value seen before,
  so the same value gets the same token; testing a guess needs the index subkey.
- Rows expire PII_VAULT_RETENTION_DAYS after their last use; the sweep deletes them. A data
  subject's rows are deleted by value (erase).
- Every detokenize and erase is written to the audit table before anything is returned,
  failures too. The audit table holds no values. Detokenize is rate limited per caller.

Nothing here logs a value or a token.
"""

import base64
import hashlib
import hmac
import secrets
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..audit.normalize import normalize
from ..schema import ScanError

if TYPE_CHECKING:
    from ..settings import Settings

DAY_MS = 86_400_000
RATE_LIMIT = 30  # detokenize calls per caller
RATE_WINDOW_S = 3600.0
TOKEN_PREFIX = "tok_"
_IN_CHUNK = 500  # lookups per IN (...) query, under every database's parameter limit

metadata = sa.MetaData()
tokens = sa.Table(
    "vault_tokens", metadata,
    sa.Column("token", sa.String(40), primary_key=True),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("lookup", sa.String(64), nullable=False, unique=True),
    sa.Column("nonce", sa.LargeBinary(12), nullable=False),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    sa.Column("key_id", sa.String(16), nullable=False),
    sa.Column("origin", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("expires_ms", sa.BigInteger, nullable=False, index=True),
)
# gap T52d (/review of PR #8): the key the rows are under. Every use checks it, and a rotation
# changes it in its own transaction, so a process still holding the old key is refused
# (vault_key_mismatch) instead of minting rows under it or missing every lookup.
meta = sa.Table(
    "vault_meta", metadata,
    sa.Column("name", sa.String(40), primary_key=True),
    sa.Column("value", sa.String(64), nullable=False),
)
ROTATE_PAGE = 500  # rows decrypted and re-encrypted at a time
audit = sa.Table(
    "vault_audit", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("action", sa.String(20), nullable=False),  # detokenize | erase | rotate
    sa.Column("token", sa.String(40), nullable=True),
    sa.Column("entity", sa.String(100), nullable=True),
    sa.Column("reason", sa.String(500), nullable=False),
    sa.Column("result", sa.String(40), nullable=False),
)


class VaultError(Exception):
    """A fixed code; never a value or a token."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _subkey(key: bytes, purpose: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=f"pii-vault-v1|{purpose}".encode()).derive(bytes(key))


def _identity(entity: str, value: str) -> str:
    try:
        return normalize(entity, value)
    except ScanError:  # a merged span's type may have no rule for this text
        return " ".join(value.split())


def _serialized_sqlite(engine: sa.Engine, busy_timeout_ms: int) -> None:
    """/review of PR #10: on SQLite every vault transaction is a real one that takes the
    write lock at BEGIN (as the store does), so a commit's reads, an erase, a sweep and a
    rotation never interleave: pysqlite's default would run the reads outside the
    transaction. PostgreSQL gets the same order from the key row's lock (_active_key)."""

    @sa.event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None  # SQLAlchemy emits BEGIN below
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        cursor.close()

    @sa.event.listens_for(engine, "begin")
    def _on_begin(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


class Vault:
    def __init__(self, url: str, key: bytes, retention_days: int,
                 clock: Callable[[], float] = time.time, busy_timeout_ms: int = 30_000):
        if retention_days < 1:
            raise VaultError("vault_retention_required")
        self._key = bytes(key)  # gap T52d: to tell a rotation's new key from this one
        self._encrypt = AESGCM(_subkey(key, "enc"))
        self._index = _subkey(key, "index")
        self.key_id = hashlib.sha256(_subkey(key, "id")).hexdigest()[:16]
        self.retention_ms = retention_days * DAY_MS
        self._clock = clock
        self._calls: dict[str, deque[float]] = {}
        try:
            self.engine = sa.create_engine(url, poolclass=sa.pool.NullPool,
                                           hide_parameters=True)  # never a value in an error
            if self.engine.dialect.name == "sqlite":
                _serialized_sqlite(self.engine, busy_timeout_ms)
            metadata.create_all(self.engine)
            self._record_key()
        except (ImportError, sa.exc.NoSuchModuleError):
            raise VaultError("vault_driver_missing") from None
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None  # the message may hold the URL

    def __repr__(self) -> str:
        return "Vault(<hidden>)"

    def close(self) -> None:
        self.engine.dispose()

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _active_key(self, conn: sa.Connection, lock: bool = False) -> str:
        """The key id the vault's rows are under, read with a row lock: shared for a use,
        exclusive for a rotation, an erasure or a sweep, so none of those commits across a
        batch's commit or another use (PostgreSQL; on SQLite every transaction takes the
        write lock at BEGIN: _serialized_sqlite)."""
        query = sa.select(meta.c.value).where(meta.c.name == "key_id")
        found = conn.execute(query.with_for_update(read=not lock)).scalar_one_or_none()
        if found is None:
            raise VaultError("vault_key_mismatch")  # written at start; never removed
        return str(found)

    def _record_key(self) -> None:
        """The active key id, on a vault's first start: the key its rows are under (a vault
        from before this row), else this one. Another process may write it first."""
        try:
            with self.engine.begin() as conn:
                if conn.execute(sa.select(meta.c.value).where(meta.c.name == "key_id")
                                ).scalar_one_or_none() is None:
                    held = conn.execute(sa.select(tokens.c.key_id).limit(1)).scalar_one_or_none()
                    conn.execute(meta.insert().values(name="key_id", value=held or self.key_id))
        except sa.exc.IntegrityError:
            pass

    def _check_key(self, conn: sa.Connection, exclusive: bool = False) -> None:
        if self._active_key(conn, lock=exclusive) != self.key_id:
            raise VaultError("vault_key_mismatch")

    def _lookup(self, entity: str, value: str) -> str:
        message = f"{entity}\x00{_identity(entity, value)}".encode("utf-8")
        return hmac.new(self._index, message, hashlib.sha256).hexdigest()

    def _seal(self, entity: str, value: str) -> tuple[str, bytes, bytes]:
        """A new random token, and the value encrypted under it: (token, nonce, ciphertext)."""
        token = TOKEN_PREFIX + base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=")
        nonce = secrets.token_bytes(12)
        return token, nonce, self._encrypt.encrypt(nonce, value.encode("utf-8"),
                                                   f"{token}|{entity}".encode())

    def batch(self) -> "TokenBatch":
        """The only way to make tokens: a copy's tokens, written only when the copy is
        accepted (TokenBatch; /review of PR #10 removed the write-at-once tokenize)."""
        return TokenBatch(self)

    def _record(self, conn: sa.Connection, actor: str, action: str, token: str | None, entity: str | None,
                reason: str, result: str) -> None:
        conn.execute(audit.insert().values(created_ms=self._now_ms(), actor=actor[:200],
                                           action=action, token=token, entity=entity,
                                           reason=reason[:500], result=result))

    def _rate_limited(self, actor: str) -> bool:
        now = self._clock()
        calls = self._calls.setdefault(actor, deque())
        while calls and now - calls[0] > RATE_WINDOW_S:
            calls.popleft()
        if len(calls) >= RATE_LIMIT:
            return True
        calls.append(now)
        return False

    def detokenize(self, token: str, actor: str, reason: str) -> str:
        """The value behind one token. The request is audited before anything is returned,
        whatever the result. Raises VaultError: reason_required, rate_limited,
        token_not_found, token_unreadable, vault_key_mismatch (this process's key is not the
        vault's: rotated since it started)."""
        reason = (reason or "").strip()
        if not reason:
            raise VaultError("reason_required")
        token = token if isinstance(token, str) and token.startswith(TOKEN_PREFIX) else ""
        try:
            with self.engine.begin() as conn:
                if self._rate_limited(actor):
                    self._record(conn, actor, "detokenize", token or None, None, reason,
                                 "rate_limited")
                    result, value = "rate_limited", None
                elif self._active_key(conn) != self.key_id:
                    self._record(conn, actor, "detokenize", token or None, None, reason,
                                 "vault_key_mismatch")
                    result, value = "vault_key_mismatch", None
                else:
                    row = conn.execute(sa.select(tokens).where(tokens.c.token == token)).first()
                    value, result = None, "token_not_found"
                    if row is not None and row.expires_ms > self._now_ms():
                        try:
                            value = self._encrypt.decrypt(
                                row.nonce, row.ciphertext,
                                f"{row.token}|{row.entity}".encode()).decode("utf-8")
                            result = "ok"
                        except (InvalidTag, UnicodeDecodeError):
                            result = "token_unreadable"
                    self._record(conn, actor, "detokenize", token or None,
                                 row.entity if row is not None else None, reason, result)
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None
        if value is None:
            raise VaultError(result)
        return value

    def erase(self, entity: str, value: str, actor: str, reason: str) -> int:
        """Delete this value's row (a data subject's erasure request); audited. Returns
        how many rows went (0 or 1). Its tokens then resolve to nothing, everywhere."""
        reason = (reason or "").strip()
        if not reason:
            raise VaultError("reason_required")
        lookup = self._lookup(entity, value)
        try:
            with self.engine.begin() as conn:
                # with another key the lookup would find nothing; exclusive (/review of PR #10):
                # an erasure waits for a batch's commit in progress, and one that starts after
                # it sees this erasure in the audit (vault_value_erased)
                self._check_key(conn, exclusive=True)
                deleted = conn.execute(tokens.delete().where(tokens.c.lookup == lookup)).rowcount
                self._record(conn, actor, "erase", None, entity, reason,
                             "erased" if deleted else "not_found")
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None
        return deleted

    def rotate(self, new_key: bytes, actor: str, reason: str) -> tuple[int, str]:
        """gap T52d: re-encrypt every row under a new key, in one transaction: each value is
        decrypted with this vault's key, encrypted under the new one with a fresh nonce, and
        indexed with the new index subkey. Tokens do not change, so redacted copies still
        resolve. Refuses, changing nothing, when a row is under another key or does not
        decrypt (vault_key_mismatch), or when the new key is this one. Audited. The active
        key id changes in the same transaction, so a process still on the old key is refused
        from then on; stop the API and the worker, then point PII_VAULT_KEY_FILE at the new
        key. Rows are re-encrypted a page at a time. Returns (rows, the new key id)."""
        reason = (reason or "").strip()
        if not reason:
            raise VaultError("reason_required")
        if hmac.compare_digest(_subkey(new_key, "id"), _subkey(self._key, "id")):
            raise VaultError("vault_key_unchanged")
        encrypt, index = AESGCM(_subkey(new_key, "enc")), _subkey(new_key, "index")
        key_id = hashlib.sha256(_subkey(new_key, "id")).hexdigest()[:16]
        try:
            with self.engine.begin() as conn:
                if self._active_key(conn, lock=True) != self.key_id:
                    raise VaultError("vault_key_mismatch")
                count, last = 0, ""
                while rows := conn.execute(sa.select(tokens).where(tokens.c.token > last)
                                           .order_by(tokens.c.token).limit(ROTATE_PAGE)).all():
                    last = rows[-1].token
                    updates = []
                    for row in rows:
                        data = f"{row.token}|{row.entity}".encode()
                        if row.key_id != self.key_id:
                            raise VaultError("vault_key_mismatch")
                        try:
                            value = self._encrypt.decrypt(row.nonce, row.ciphertext, data)
                        except InvalidTag:
                            raise VaultError("vault_key_mismatch") from None
                        nonce = secrets.token_bytes(12)
                        lookup = hmac.new(index, f"{row.entity}\x00{_identity(row.entity, value.decode('utf-8'))}"
                                          .encode("utf-8"), hashlib.sha256).hexdigest()
                        updates.append({"b_token": row.token, "nonce": nonce, "lookup": lookup,
                                        "ciphertext": encrypt.encrypt(nonce, value, data),
                                        "key_id": key_id})
                        del value
                    conn.execute(tokens.update().where(tokens.c.token == sa.bindparam("b_token"))
                                 .values(nonce=sa.bindparam("nonce"),
                                         lookup=sa.bindparam("lookup"),
                                         ciphertext=sa.bindparam("ciphertext"),
                                         key_id=sa.bindparam("key_id")), updates)
                    count += len(rows)
                conn.execute(meta.update().where(meta.c.name == "key_id").values(value=key_id))
                self._record(conn, actor, "rotate", None, None, reason, f"rotated:{count}")
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None
        return count, key_id

    def sweep(self) -> int:
        """Delete rows past their expiry; returns how many."""
        try:
            with self.engine.begin() as conn:
                self._active_key(conn, lock=True)  # never across a batch's commit (deadlock)
                return conn.execute(tokens.delete()
                                    .where(tokens.c.expires_ms <= self._now_ms())).rowcount
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None


class _Reserved(NamedTuple):
    token: str
    entity: str
    nonce: bytes | None  # None: the token was in the vault when reserved
    ciphertext: bytes | None


class TokenBatch:
    """The tokens of one copy, kept in memory until the copy is accepted, then written in one
    transaction (/review of PR #8, TODOS: folder tokenize). A copy refused after its tokens
    were chosen leaves nothing in the vault. Deleting rows on refusal instead is not safe: by
    then another process may have been given the same token (one token per value).

    token() reads only: the value's token when the vault has one, else a new one, sealed now
    and stored by commit(). The same value gets the same token within the batch. commit()
    renews the rows already there and adds the new ones; if the vault changed in between (the
    row was erased or swept, or another process added the value under another token) nothing
    is written and it raises vault_token_conflict, so the copy holding these tokens must go.

    /review of PR #10: commit() refuses to add a value when an erase of its data type was
    audited after the batch's first token() (vault_value_erased), so a copy that started
    before an erasure cannot put the erased value back. It is never retried on its own:
    someone approves the copy again, knowing. The audit holds the data type, not the value,
    so an erase of another value of that type refuses too. It locks rows in
    sorted order, so two batches sharing values cannot deadlock, and a renewal that finds its
    row gone (erased or swept since the read) is a conflict, never a silent success."""

    def __init__(self, vault: Vault):
        self._vault = vault
        self._held: dict[str, _Reserved] = {}  # by lookup
        self._audit_mark: int | None = None  # the newest audit row when the batch began

    def __len__(self) -> int:
        return len(self._held)

    def token(self, entity: str, value: str) -> str:
        vault, lookup = self._vault, self._vault._lookup(entity, value)
        if lookup in self._held:
            return self._held[lookup].token
        try:
            with vault.engine.connect() as conn:
                vault._check_key(conn)
                if self._audit_mark is None:
                    self._audit_mark = conn.execute(sa.select(sa.func.max(audit.c.id))
                                                    ).scalar_one_or_none() or 0
                found = conn.execute(sa.select(tokens.c.token).where(tokens.c.lookup == lookup)
                                     ).scalar_one_or_none()
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None
        if found is not None:
            self._held[lookup] = _Reserved(found, entity, None, None)
        else:
            token, nonce, ciphertext = vault._seal(entity, value)
            self._held[lookup] = _Reserved(token, entity, nonce, ciphertext)
        return self._held[lookup].token

    def commit(self, origin: str) -> None:
        """Write the batch in one transaction, or nothing (vault_value_erased,
        vault_token_conflict, vault_unavailable, vault_key_mismatch). An empty batch does not touch the vault."""
        if not self._held:
            return
        vault, now = self._vault, self._vault._now_ms()
        expires = now + vault.retention_ms
        lookups = sorted(self._held)
        try:
            with vault.engine.begin() as conn:
                vault._check_key(conn)
                found: dict[str, str] = {}
                for start in range(0, len(lookups), _IN_CHUNK):  # one read, not one per value
                    found.update((row.lookup, row.token) for row in conn.execute(
                        sa.select(tokens.c.lookup, tokens.c.token)
                        .where(tokens.c.lookup.in_(lookups[start:start + _IN_CHUNK]))))
                absent = [lookup for lookup in lookups if lookup not in found]
                if absent and conn.execute(
                        sa.select(audit.c.id).where(audit.c.id > (self._audit_mark or 0))
                        .where(audit.c.action == "erase")
                        .where(audit.c.entity.in_({self._held[lookup].entity
                                                   for lookup in absent}))
                        .limit(1)).first() is not None:
                    raise VaultError("vault_value_erased")  # an erasure since the batch began
                if any(found.get(lookup, item.token) != item.token
                       or (lookup not in found and item.ciphertext is None)
                       for lookup, item in self._held.items()):
                    raise VaultError("vault_token_conflict")  # swept or raced
                for lookup in lookups:  # sorted: the same lock order in every batch
                    item = self._held[lookup]
                    if lookup in found:
                        renewed = conn.execute(tokens.update().where(tokens.c.token == item.token)
                                               .values(expires_ms=expires)).rowcount
                        if renewed != 1:  # gone since the read
                            raise VaultError("vault_token_conflict")
                    else:
                        conn.execute(tokens.insert().values(
                            token=item.token, entity=item.entity, lookup=lookup,
                            nonce=item.nonce, ciphertext=item.ciphertext, key_id=vault.key_id,
                            origin=origin[:200], created_ms=now, expires_ms=expires))
        except sa.exc.IntegrityError:  # another writer added the value at the same moment
            raise VaultError("vault_token_conflict") from None
        except sa.exc.SQLAlchemyError:
            raise VaultError("vault_unavailable") from None


def build_vault(settings: "Settings") -> Vault | None:
    """The vault the settings describe, or None when it is off (gap T26c)."""
    if not settings.vault_url:
        return None
    from ..audit.keys import load_vault_key

    # load_settings sets all three or none; a Settings built by hand might not.
    if settings.vault_key_file is None or settings.vault_retention_days is None:
        raise VaultError("vault_settings_incomplete")
    return Vault(settings.vault_url, load_vault_key(settings.vault_key_file),
                 settings.vault_retention_days)
