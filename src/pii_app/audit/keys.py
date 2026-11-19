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

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
from pathlib import Path

from ..schema import Fingerprint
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


def load_pseudonym_key(path: str | None) -> PseudonymKey | None:
    """gap T26a: the key in PII_PSEUDONYM_KEY_FILE, 32 raw bytes or 64 hex characters, in a
    file only its owner can read. None when no file is configured: the two styles that
    need it are then refused. A configured file that is missing or wrong refuses to start."""
    if not path:
        return None
    try:
        info = os.stat(path)
        if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise KeyConfigError("pseudonym_key_insecure")
        data = Path(path).read_bytes()
    except OSError:
        raise KeyConfigError("pseudonym_key_unreadable") from None
    if len(data) != 32:
        try:
            data = bytes.fromhex(data.decode("ascii").strip())
        except (UnicodeDecodeError, ValueError):
            raise KeyConfigError("pseudonym_key_invalid") from None
    if len(data) != 32:
        raise KeyConfigError("pseudonym_key_invalid")
    return PseudonymKey(data)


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
    asset_id: str, structural_path: str, entity: str, fingerprint: Fingerprint
) -> tuple[str, str, str, str, str]:
    """The identity of one finding across runs, in IDENTITY_COLUMNS order."""
    return (
        asset_id,
        structural_path,
        entity,
        fingerprint.normalization_version,
        fingerprint.digest,
    )


# What a named key may do. Each role includes the ones before it:
#   viewer    read scans, results, previews, reports and redacted copies
#   reviewer  also upload and run scans (and discard a draft), decide, approve, suppress
#   admin     also data-subject lookup, custom data types, saved policies,
#             deleting a scan's files
# A key with no role may do everything, as before roles existed.
ROLES = ("viewer", "reviewer", "admin")


def _api_key_entries(path: str) -> list[tuple[str, str, str | None]]:
    """(sha256 hex, actor, role or None) for each entry. An entry's value is the
    actor's name, or {"actor": name, "role": role}. Invalid content fails
    startup explicitly."""
    data = _read_json(path, "api_keys_file_unavailable")
    if not isinstance(data, dict) or not data:
        raise KeyConfigError("api_keys_file_invalid")
    entries = []
    for digest, value in data.items():
        if not isinstance(digest, str) or not _SHA256_HEX.match(digest):
            raise KeyConfigError("api_keys_file_invalid")
        actor, role = value, None
        if isinstance(value, dict):
            if set(value) != {"actor", "role"} or value["role"] not in ROLES:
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
