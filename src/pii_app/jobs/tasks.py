"""The task ledger's sealed references (gap T114; the scale plan's S4a).

A read task must keep its object's raw reference (locator, file name, change token, metadata)
until a worker reads it, and a raw locator can hold personal data: the store has only ever kept
masked ones. So the ledger keeps it sealed with AES-GCM under PII_LEDGER_KEY_FILE, its own key,
bound to the run and the task, and a keyed digest of the locator for a run's one-task-per-object
rule. The masked locator is kept beside it for display only. Codes, never values, in errors.
"""

import base64
import hashlib
import hmac
import json
import math
import os
import uuid
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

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


def seal_partition_ref(key: LedgerKey, run_id: str, partition_id: str, ref: AssetRef,
                       descriptor: dict[str, Any]) -> tuple[bytes, str]:
    """Seal a provider partition descriptor and return its stable plaintext digest.

    The digest lets plan admission recognize a retry even though AES-GCM uses a fresh nonce.
    The provider scope and the asset reference remain encrypted in storage.
    """
    try:
        data = json.dumps({"ref": {"locator": ref.locator, "filename": ref.filename,
                                   "digest": ref.digest, "metadata": ref.metadata},
                           "descriptor": descriptor}, sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode()
    except (TypeError, ValueError):
        raise LedgerError("ledger_partition_ref_unsealable") from None
    digest = hmac.new(bytes(key), b"pii-partition-ref-digest:v1:" + data,
                      hashlib.sha256).hexdigest()
    nonce = os.urandom(12)
    aad = f"pii-partition:v1:{run_id}:{partition_id}".encode()
    blob = _VERSION + nonce + AESGCM(bytes(key)).encrypt(nonce, data, aad)
    return blob, digest


def unseal_partition_ref(key: LedgerKey, run_id: str, partition_id: str,
                         blob: bytes) -> tuple[AssetRef, dict[str, Any]]:
    """Open one partition descriptor only for its own run and stable partition ID."""
    if not blob.startswith(_VERSION) or len(blob) < 29:
        raise LedgerError("ledger_partition_ref_unreadable")
    aad = f"pii-partition:v1:{run_id}:{partition_id}".encode()
    try:
        data = AESGCM(bytes(key)).decrypt(blob[1:13], blob[13:], aad)
        raw = json.loads(data)
        ref, descriptor = raw["ref"], raw["descriptor"]
        if (not isinstance(ref, dict) or set(ref) != {"locator", "filename", "digest", "metadata"}
                or not all(isinstance(ref[field], str) for field in
                           ("locator", "filename", "digest"))
                or not isinstance(ref["metadata"], dict) or not isinstance(descriptor, dict)):
            raise ValueError
        return AssetRef(ref["locator"], ref["filename"], ref["digest"], ref["metadata"]), \
            descriptor
    except (InvalidTag, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError, KeyError):
        raise LedgerError("ledger_partition_ref_unreadable") from None


def seal_partition_checkpoint(key: LedgerKey, run_id: str, partition_id: str,
                              checkpoint: str) -> bytes:
    """Encrypt a provider cursor under a partition-specific context."""
    if not isinstance(checkpoint, str):
        raise LedgerError("ledger_partition_checkpoint_unsealable")
    nonce = os.urandom(12)
    aad = f"pii-partition-checkpoint:v1:{run_id}:{partition_id}".encode()
    return _VERSION + nonce + AESGCM(bytes(key)).encrypt(nonce, checkpoint.encode(), aad)


def unseal_partition_checkpoint(key: LedgerKey, run_id: str, partition_id: str,
                                blob: bytes | None) -> str | None:
    """Open a saved provider cursor only for the matching run and partition."""
    if blob is None:
        return None
    if not blob.startswith(_VERSION) or len(blob) < 29:
        raise LedgerError("ledger_partition_checkpoint_unreadable")
    aad = f"pii-partition-checkpoint:v1:{run_id}:{partition_id}".encode()
    try:
        return AESGCM(bytes(key)).decrypt(blob[1:13], blob[13:], aad).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError):
        raise LedgerError("ledger_partition_checkpoint_unreadable") from None


def seal_checkpoint(key: LedgerKey, context: str, cursor: str) -> str:
    """Seal a provider continuation value for an asset read (never store cursor URLs in clear)."""
    nonce = os.urandom(12)
    blob = _VERSION + nonce + AESGCM(bytes(key)).encrypt(
        nonce, cursor.encode("utf-8"), f"pii-asset-checkpoint:v1:{context}".encode())
    return blob.hex()


def unseal_checkpoint(key: LedgerKey, context: str, blob: str) -> str:
    """Open a cursor only for the exact source, asset, digest and scan configuration."""
    try:
        raw = bytes.fromhex(blob)
        if not raw.startswith(_VERSION) or len(raw) < 30:
            raise ValueError
        return AESGCM(bytes(key)).decrypt(
            raw[1:13], raw[13:], f"pii-asset-checkpoint:v1:{context}".encode()).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError, ValueError):
        raise LedgerError("ledger_checkpoint_unreadable") from None


def seal_keyset_checkpoint(key: LedgerKey, context: str, columns: tuple[str, ...],
                           values: tuple[Any, ...], total: int) -> str:
    """Seal a SQL key tuple and its ordering/count contract without losing Python value types."""
    try:
        encoded = json.dumps({"columns": list(columns), "values": [_key_value(value)
                                                                  for value in values],
                              "total": total}, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        raise LedgerError("ledger_checkpoint_unsealable") from None
    return seal_checkpoint(key, context, encoded)


def unseal_keyset_checkpoint(key: LedgerKey, context: str, blob: str
                             ) -> tuple[tuple[str, ...], tuple[Any, ...], int]:
    """Open a keyset resume state for the exact source, asset digest and scan configuration."""
    try:
        state = json.loads(unseal_checkpoint(key, context, blob))
        if (not isinstance(state, dict) or set(state) != {"columns", "values", "total"}
                or not isinstance(state["columns"], list)
                or not all(isinstance(column, str) for column in state["columns"])
                or not isinstance(state["values"], list)
                or not isinstance(state["total"], int) or isinstance(state["total"], bool)):
            raise ValueError
        values = tuple(_unkey_value(value) for value in state["values"])
        columns = tuple(state["columns"])
        if len(columns) != len(values):
            raise ValueError
        return columns, values, state["total"]
    except (LedgerError, TypeError, ValueError, KeyError):
        raise LedgerError("ledger_checkpoint_unreadable") from None


def _key_value(value: Any) -> dict[str, Any]:
    if value is None:
        return {"t": "null", "v": None}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return {"t": "int", "v": value}
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError
        return {"t": "float", "v": value}
    if isinstance(value, str):
        return {"t": "str", "v": value}
    if isinstance(value, Decimal):
        if not value.is_finite():  # sap R13: as a float, a NaN or infinite key is refused
            raise ValueError
        return {"t": "decimal", "v": str(value)}
    if isinstance(value, datetime):
        return {"t": "datetime", "v": value.isoformat()}
    if isinstance(value, date):
        return {"t": "date", "v": value.isoformat()}
    if isinstance(value, time):
        return {"t": "time", "v": value.isoformat()}
    if isinstance(value, uuid.UUID):
        return {"t": "uuid", "v": str(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"t": "bytes", "v": base64.b64encode(bytes(value)).decode("ascii")}
    raise TypeError


def _unkey_value(item: Any) -> Any:
    if not isinstance(item, dict) or set(item) != {"t", "v"}:
        raise ValueError
    kind, value = item["t"], item["v"]
    if kind == "null" and value is None:
        return None
    if kind == "bool" and isinstance(value, bool):
        return value
    if kind == "int" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if kind == "float" and isinstance(value, (float, int)) and not isinstance(value, bool):
        result = float(value)
        if math.isfinite(result):
            return result
    if kind == "str" and isinstance(value, str):
        return value
    if kind == "decimal" and isinstance(value, str):
        # sap R13: a value Decimal cannot read raises InvalidOperation (an ArithmeticError,
        # not a ValueError); it is an unreadable checkpoint, never a crash
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError from None
        if number.is_finite():
            return number
    if kind == "datetime" and isinstance(value, str):
        return datetime.fromisoformat(value)
    if kind == "date" and isinstance(value, str):
        return date.fromisoformat(value)
    if kind == "time" and isinstance(value, str):
        return time.fromisoformat(value)
    if kind == "uuid" and isinstance(value, str):
        return uuid.UUID(value)
    if kind == "bytes" and isinstance(value, str):
        return base64.b64decode(value, validate=True)
    raise ValueError
