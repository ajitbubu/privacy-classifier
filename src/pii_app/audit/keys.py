"""Key custody: the HMAC key ring for value fingerprints, finding identity,
and named API keys.

Key ring file (a mounted secret, never an env var or the database):

    {"active": "k2", "keys": {"k1": "<hex secret>", "k2": "<hex secret>"}}

Every key other than the active one is retired. Retired keys stay in the ring
while stored rows still reference them: each fingerprint also carries digests
under every retired key, so rows written before a rotation are still matched
and can be rewritten to the active key (no re-alerts after rotation). Remove a
retired key only when nothing references it; a lost key cannot be recovered and
its suppressions must be re-reviewed.

API keys file (also a mounted secret) maps the SHA-256 hex of each key to the
actor it identifies:

    {"<sha256 hex of key>": "alex"}

Secrets are never logged, printed or included in exception messages.
"""

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from ..schema import Fingerprint, RecordIdentity
from .normalize import NORMALIZATION_VERSION, normalize

MIN_KEY_BYTES = 32
_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")

# The columns that identify one finding across runs. Detector and key_id are
# deliberately absent: two detectors agreeing, or a key rotation, must not make
# the same value look new. Store indexes and diff both use this one definition.
IDENTITY_COLUMNS = (
    "asset_id",
    "structural_path",
    "entity",
    "normalization_version",
    "value_digest",
    "record_identity_digest",
)


class KeyConfigError(Exception):
    """Key material is missing or invalid. The message is a fixed code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class PseudonymKey(bytes):
    """The key of the hash and pseudonymize redaction styles (gap T26a). Never printed."""

    def __repr__(self) -> str:
        return "PseudonymKey(<hidden>)"

    __str__ = __repr__


def _secret_key(path: str, name: str) -> bytes:
    """32 raw bytes or 64 hex characters, in a file only its owner can read. Codes are
    <name>_key_insecure, _unreadable, _invalid."""
    try:
        info = os.stat(path)
        if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise KeyConfigError(f"{name}_key_insecure")
        data = Path(path).read_bytes()
    except OSError:
        raise KeyConfigError(f"{name}_key_unreadable") from None
    if len(data) != 32:
        try:
            data = bytes.fromhex(data.decode("ascii").strip())
        except (UnicodeDecodeError, ValueError):
            raise KeyConfigError(f"{name}_key_invalid") from None
    if len(data) != 32:
        raise KeyConfigError(f"{name}_key_invalid")
    return data


def load_pseudonym_key(path: str | None) -> PseudonymKey | None:
    """gap T26a: the key in PII_PSEUDONYM_KEY_FILE, 32 raw bytes or 64 hex characters, in a
    file only its owner can read. None when no file is configured: the two styles that
    need it are then refused. A configured file that is missing or wrong refuses to start."""
    if not path:
        return None
    return PseudonymKey(_secret_key(path, "pseudonym"))


class VaultKey(bytes):
    """The tokenize vault's key (gap T26c). Never printed."""

    def __repr__(self) -> str:
        return "VaultKey(<hidden>)"

    __str__ = __repr__


def load_vault_key(path: str) -> VaultKey:
    """gap T26c: the key in PII_VAULT_KEY_FILE (same rules as the pseudonym key). It is
    not the storage key, the fingerprint key ring or the pseudonym key."""
    return VaultKey(_secret_key(path, "vault"))


class SourceKey(bytes):
    """The key of source credentials saved in the web UI (web W24). Never printed."""

    def __repr__(self) -> str:
        return "SourceKey(<hidden>)"

    __str__ = __repr__


def load_source_key(path: str | None) -> SourceKey | None:
    """web W24: the key in PII_SOURCE_KEY_FILE (same rules as the pseudonym key). Not the
    storage key, the fingerprint key ring, the pseudonym key or the vault key. None when no
    file is configured: sources that need credentials are then refused."""
    if not path:
        return None
    return SourceKey(_secret_key(path, "source"))


class LedgerKey(bytes):
    """The task ledger's key (gap T114): raw object paths kept for workers. Never printed."""

    def __repr__(self) -> str:
        return "LedgerKey(<hidden>)"

    __str__ = __repr__


def load_ledger_key(path: str | None) -> LedgerKey | None:
    """gap T114: the key in PII_LEDGER_KEY_FILE (same rules as the pseudonym key). Not the
    storage key, the fingerprint key ring, the pseudonym, vault or source key. None when no
    file is configured: ledger mode is then refused."""
    if not path:
        return None
    return LedgerKey(_secret_key(path, "ledger"))


def _read_json(path: str | None, missing_code: str) -> object:
    if not path:
        raise KeyConfigError(missing_code)
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeyConfigError(missing_code) from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise KeyConfigError("key_file_unreadable") from None


class KeyRing:
    def __init__(self, active: str, keys: dict[str, bytes]):
        self.active = active
        self._keys = keys

    def __repr__(self) -> str:  # never expose key material
        return f"KeyRing(active={self.active!r}, key_ids={sorted(self._keys)!r})"

    @property
    def retired(self) -> list[str]:
        return sorted(key_id for key_id in self._keys if key_id != self.active)

    def _digest(self, key_id: str, entity: str, normalized: str) -> str:
        message = "\x00".join((NORMALIZATION_VERSION, entity, normalized)).encode("utf-8")
        return hmac.new(self._keys[key_id], message, hashlib.sha256).hexdigest()

    def mac(self, purpose: str, text: str) -> str:
        """gap T117 S9c: a keyed digest of text for one purpose under the active key (a folder's
        name in a change checkpoint), never the text."""
        message = "\x00".join(("mac:v1", purpose, text)).encode("utf-8")
        return hmac.new(self._keys[self.active], message, hashlib.sha256).hexdigest()

    def fingerprint(self, entity: str, value: str) -> Fingerprint:
        """Fingerprint a raw detected value under the active key and every
        retired key. The value is normalized first and is not retained."""
        normalized = normalize(entity, value)
        return Fingerprint(
            key_id=self.active,
            normalization_version=NORMALIZATION_VERSION,
            digest=self._digest(self.active, entity, normalized),
            retired={
                key_id: self._digest(key_id, entity, normalized) for key_id in self.retired
            },
        )

    def record_identity(self, purpose: str,
                        values: list[tuple[str, object]]) -> RecordIdentity:
        """Pseudonymize stable source key values; raw keys never leave this call."""
        encoded = json.dumps([[name, _identity_value(value)] for name, value in values],
                             separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        prefix = "\x00".join(("record:v1", purpose, encoded)).encode("utf-8")
        digests = {key_id: hmac.new(key, prefix, hashlib.sha256).hexdigest()
                   for key_id, key in self._keys.items()}
        return RecordIdentity(key_id=self.active, digest=digests[self.active],
                              retired={key_id: digest for key_id, digest in digests.items()
                                       if key_id != self.active})


def _identity_value(value: object) -> list[str | None]:
    """Encode a supported key scalar with its type so `1`, `1.0`, and `"1"` differ."""
    if value is None:
        return ["null", None]
    if isinstance(value, bool):
        return ["bool", "true" if value else "false"]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("record_identity_value_unsupported")
        return ["float", value.hex()]
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("record_identity_value_unsupported")
        return ["decimal", str(value)]
    if isinstance(value, datetime):
        return ["datetime", value.isoformat()]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, time):
        return ["time", value.isoformat()]
    if isinstance(value, UUID):
        return ["uuid", str(value)]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return ["bytes", base64.b64encode(bytes(value)).decode("ascii")]
    raise ValueError("record_identity_value_unsupported")


def load_keyring(path: str | None) -> KeyRing:
    data = _read_json(path, "hmac_key_unavailable")
    if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
        raise KeyConfigError("hmac_keyring_invalid")

    active = data.get("active")
    keys: dict[str, bytes] = {}
    for key_id, secret_hex in data["keys"].items():
        if not isinstance(key_id, str) or not _KEY_ID.match(key_id):
            raise KeyConfigError("hmac_key_id_invalid")
        try:
            secret = bytes.fromhex(secret_hex)
        except (TypeError, ValueError):
            raise KeyConfigError("hmac_key_invalid") from None
        if len(secret) < MIN_KEY_BYTES:
            raise KeyConfigError("hmac_key_too_short")
        keys[key_id] = secret

    if not isinstance(active, str) or active not in keys:
        raise KeyConfigError("hmac_active_key_missing")
    return KeyRing(active, keys)


def finding_identity(
    asset_id: str, structural_path: str, entity: str, fingerprint: Fingerprint,
    record_identity: RecordIdentity | None = None,
) -> tuple[str, str, str, str, str, str]:
    """The identity of one finding across runs, in IDENTITY_COLUMNS order."""
    return (
        asset_id,
        structural_path,
        entity,
        fingerprint.normalization_version,
        fingerprint.digest,
        record_identity.digest if record_identity is not None else "",
    )


# What a named key may do. Each role includes the ones before it:
#   viewer    read scans, results, previews, reports and redacted copies
#   reviewer  also upload and run scans (and discard a draft), decide, approve, suppress
#   admin     also data-subject lookup, custom data types, saved policies,
#             deleting a scan's files
# A key with no role may do everything, as before roles existed.
ROLES = ("viewer", "reviewer", "admin")


# gap T26c: permissions a key may carry beyond its role. Not implied by any role.
PERMISSIONS = ("detokenize",)


def _api_key_entries(path: str) -> list[tuple[str, str, str | None]]:
    """(sha256 hex, actor, role or None) for each entry. An entry's value is the
    actor's name, or {"actor": name, "role": role} with an optional "permissions" list
    (see api_key_permissions). Invalid content fails startup explicitly."""
    data = _read_json(path, "api_keys_file_unavailable")
    if not isinstance(data, dict) or not data:
        raise KeyConfigError("api_keys_file_invalid")
    entries = []
    for digest, value in data.items():
        if not isinstance(digest, str) or not _SHA256_HEX.match(digest):
            raise KeyConfigError("api_keys_file_invalid")
        actor, role = value, None
        if isinstance(value, dict):
            if (not {"actor", "role"} <= set(value) <= {"actor", "role", "permissions"}
                    or value["role"] not in ROLES):
                raise KeyConfigError("api_keys_file_invalid")
            permissions = value.get("permissions", [])
            if (not isinstance(permissions, list)
                    or not all(item in PERMISSIONS for item in permissions)):
                raise KeyConfigError("api_keys_file_invalid")
            actor, role = value["actor"], value["role"]
        if not isinstance(actor, str) or not actor.strip():
            raise KeyConfigError("api_keys_file_invalid")
        entries.append((digest, actor, role))
    roles = {role is None for _digest, _actor, role in entries}
    if roles == {True, False}:
        # A file that uses roles gives one to every key: a forgotten role must not
        # quietly mean "may do everything" (2026-11-16 /review of PR #2).
        raise KeyConfigError("api_keys_role_missing")
    return entries


def load_api_keys(path: str) -> dict[str, str]:
    """Return {sha256 hex: actor}. Invalid content fails startup explicitly."""
    return {digest: actor for digest, actor, _role in _api_key_entries(path)}


def load_api_roles(path: str) -> dict[str, str]:
    """Return {actor: role} for the actors that have one. A role belongs to the
    person, not the key: two keys of one actor that disagree (or only one of
    which has a role) are invalid."""
    seen: dict[str, str | None] = {}
    for _digest, actor, role in _api_key_entries(path):
        if seen.setdefault(actor, role) != role:
            raise KeyConfigError("api_keys_file_invalid")
    return {actor: role for actor, role in seen.items() if role is not None}


def load_api_permissions(path: str) -> dict[str, frozenset[str]]:
    """gap T26c: {actor: permissions} for actors given any. Like a role, a permission
    belongs to the person: two keys of one actor must list the same ones."""
    data = _read_json(path, "api_keys_file_unavailable")
    _api_key_entries(path)  # validates the whole file first
    if not isinstance(data, dict):  # _api_key_entries refused anything else already
        raise KeyConfigError("api_keys_file_invalid")
    seen: dict[str, frozenset[str]] = {}
    permissions: frozenset[str]
    for value in data.values():
        if not isinstance(value, dict):
            actor, permissions = value, frozenset()
        else:
            actor, permissions = value["actor"], frozenset(value.get("permissions", []))
        if seen.setdefault(actor, permissions) != permissions:
            raise KeyConfigError("api_keys_file_invalid")
    return {actor: permissions for actor, permissions in seen.items() if permissions}


def api_key_actor(api_keys: dict[str, str], presented: str | None) -> str | None:
    """Return the actor for a presented key, or None. Compares against every
    entry so timing does not reveal which entry matched."""
    if not presented:
        return None
    digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
    actor = None
    for stored, name in api_keys.items():
        if secrets.compare_digest(stored, digest):
            actor = name
    return actor
