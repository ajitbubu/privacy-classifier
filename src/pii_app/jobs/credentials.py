"""A ledger run's rotating OAuth credentials, shared by its workers through the store (gap T117
S9b; the scale plan's S9b, infra R13; the keeper connectors/tokens.py describes).

The current access token and refresh token are kept in the store's run_credentials row, sealed
with AES-GCM under PII_LEDGER_KEY_FILE and bound to the run and the credential; the row is found
by a keyed digest, never by the credential's name. A worker refreshes only while it holds the row's
lock (SELECT ... FOR UPDATE), and only when the row still has no working token, so the workers
of a run refresh one at a time, each from the newest refresh token, and a refresh another worker
already made is used, not repeated. The row goes when the run ends (store._close_ledger_run).
"""

import hashlib
import hmac
import os
from collections.abc import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..audit.keys import LedgerKey
from ..connectors.base import SourceError
from ..connectors.tokens import Grant
from ..store.store import Store

EARLY_MS = 60_000  # an access token ending within a minute is refreshed first
_VERSION = b"\x01"


class SharedTokens:
    """One worker's keeper for one ledger run."""

    def __init__(self, store: Store, key: LedgerKey, run_id: str):
        self.store, self.key, self.run_id = store, key, run_id

    def _identity(self, name: str) -> str:
        return hmac.new(bytes(self.key), f"credential\0{self.run_id}\0{name}".encode(),
                        hashlib.sha256).hexdigest()

    def _aad(self, name: str, part: str) -> bytes:
        return f"pii-credential:v1:{self.run_id}:{name}:{part}".encode()

    def _seal(self, name: str, part: str, value: str) -> bytes:
        nonce = os.urandom(12)
        return _VERSION + nonce + AESGCM(bytes(self.key)).encrypt(
            nonce, value.encode(), self._aad(name, part))

    def _unseal(self, name: str, part: str, blob: bytes | None) -> str | None:
        if blob is None:
            return None
        try:
            return AESGCM(bytes(self.key)).decrypt(
                blob[1:13], blob[13:], self._aad(name, part)).decode()
        except (InvalidTag, ValueError):
            raise SourceError("credential_unreadable") from None

    def _working(self, row: object, name: str, refused: str | None) -> str | None:
        if row is None or getattr(row, "access_sealed", None) is None:
            return None
        if int(getattr(row, "access_expires_ms")) - EARLY_MS <= int(self.store.clock()):
            return None
        access = self._unseal(name, "access", getattr(row, "access_sealed"))
        return None if access == refused else access

    def access_token(self, name: str, refresh: Callable[[str | None], Grant],
                     refused: str | None = None) -> str:
        identity = self._identity(name)
        access = self._working(self.store.run_credential(identity), name, refused)
        if access is not None:
            return access
        with self.store.locked_run_credential(identity, self.run_id) as hold:
            access = self._working(hold.row, name, refused)
            if access is not None:  # another worker refreshed it while this one waited
                return access
            newest = self._unseal(name, "refresh", hold.row.refresh_sealed)
            grant = refresh(newest)
            kept = grant.refresh or newest
            hold.new = (self._seal(name, "access", grant.access),
                        int(self.store.clock()) + int(grant.expires_in * 1000),
                        self._seal(name, "refresh", kept) if kept else None)
            return grant.access
