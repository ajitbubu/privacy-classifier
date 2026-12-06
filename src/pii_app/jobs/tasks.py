"""The task ledger's sealed references (gap T114; the scale plan's S4a).

A read task must keep its object's raw reference (locator, file name, change token, metadata)
until a worker reads it, and a raw locator can hold personal data: the store has only ever kept
masked ones. So the ledger keeps it sealed with AES-GCM under PII_LEDGER_KEY_FILE, its own key,
bound to the run and the task, and a keyed digest of the locator for a run's one-task-per-object
rule. The masked locator is kept beside it for display only. Codes, never values, in errors.
"""

import hashlib
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..audit.keys import LedgerKey
from ..connectors.base import AssetRef

_VERSION = b"\x01"


class LedgerError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _aad(run_id: str, task_id: str) -> bytes:
    return f"pii-task:v1:{run_id}:{task_id}".encode()


def object_key(key: LedgerKey, run_id: str, locator: str) -> str:
    """A run's key for one object: equal for the same raw locator, revealing nothing of it."""
    return hmac.new(bytes(key), f"{run_id}\0{locator}".encode(), hashlib.sha256).hexdigest()


def seal_ref(key: LedgerKey, run_id: str, task_id: str, ref: AssetRef) -> bytes:
    """The raw reference, sealed for this run's task (ledger_ref_unsealable for metadata that
    is not JSON)."""
    try:
        data = json.dumps({"locator": ref.locator, "filename": ref.filename,
                           "digest": ref.digest, "metadata": ref.metadata},
                          separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError):
        raise LedgerError("ledger_ref_unsealable") from None
    nonce = os.urandom(12)
    return _VERSION + nonce + AESGCM(bytes(key)).encrypt(nonce, data, _aad(run_id, task_id))


def unseal_ref(key: LedgerKey, run_id: str, task_id: str, blob: bytes) -> AssetRef:
    """The raw reference back, only for the run and task it was sealed for."""
    if not blob.startswith(_VERSION) or len(blob) < 29:
        raise LedgerError("ledger_ref_unreadable")
    try:
        data = AESGCM(bytes(key)).decrypt(blob[1:13], blob[13:], _aad(run_id, task_id))
    except InvalidTag:  # another key, run or task
        raise LedgerError("ledger_ref_unreadable") from None
    raw = json.loads(data)
    return AssetRef(raw["locator"], raw["filename"], raw["digest"], raw["metadata"])
