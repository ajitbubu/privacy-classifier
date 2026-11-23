"""Connector contract and locator masking.

Locators (paths, keys, table names) are stored and shown to operators, so
personal data inside them is masked before it leaves the runner:
"HR/Aadhaar_123456789012.pdf" -> "HR/Aadhaar_[IN_AADHAAR#3f2a9c1b].pdf".
The tag is a keyed-hash prefix, so the same value masks the same way across
runs without being recoverable from the store.
"""

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..detectors.detect import RuleDetector
from ..schema import Anchor, Fingerprint, Segment


class AssetReadError(Exception):
    """One asset could not be read. The code is fixed text, never a path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class SourceError(Exception):
    """The whole source is unusable (missing root, auth failure)."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class AssetRef:
    locator: str  # raw, relative to the source; mask before storing
    filename: str  # basename used for type detection
    digest: str  # cheap change token (size + mtime, or remote etag)
    metadata: dict[str, Any] = field(default_factory=dict)


class Connector(Protocol):
    kind: str

    def list_assets(self) -> Iterator[AssetRef]: ...

    def read(self, ref: AssetRef) -> bytes: ...


_detector = RuleDetector()


def mask_locator(locator: str, fingerprint: Callable[[str, str], Fingerprint]) -> str:
    """Replace detected personal data in a locator with [ENTITY#tag]."""
    segment = Segment(id="locator", text=locator, method="locator", anchor=Anchor(path=""))
    spans: list[tuple[int, int, str]] = []
    for detection in sorted(_detector.detect(segment), key=lambda d: (d.start, -d.end)):
        if spans and detection.start < spans[-1][1]:
            continue  # overlapping detection; keep the earlier, longer one
        spans.append((detection.start, detection.end, detection.entity))

    masked, position = [], 0
    for start, end, entity in spans:
        tag = fingerprint(entity, locator[start:end]).digest[:8]
        masked.append(locator[position:start])
        masked.append(f"[{entity}#{tag}]")
        position = end
    masked.append(locator[position:])
    return "".join(masked)


class Selection:
    """A remote source's include/exclude patterns plus the supported-type check
    (the filesystem connector's rules, for object keys and remote paths)."""

    def __init__(self, include: list[str] | None, exclude: list[str] | None):
        self.include = include or ["**"]
        self.exclude = exclude or []

    def _matches(self, relative: str, patterns: list[str]) -> bool:
        import fnmatch
        from pathlib import PurePosixPath

        return any(fnmatch.fnmatch(relative, p) or PurePosixPath(relative).match(p)
                   for p in patterns)

    def wanted(self, relative: str, stats: dict[str, int]) -> bool:
        from pathlib import PurePosixPath

        from ..extract.core import ALLOWED

        if not self._matches(relative, self.include) or self._matches(relative, self.exclude):
            return False
        if PurePosixPath(relative).suffix.lower() not in ALLOWED:
            stats["skipped_unsupported"] = stats.get("skipped_unsupported", 0) + 1
            return False
        return True


# web W24: credentials saved in the UI are decrypted into memory for one test or run and
# handed to the connector as a reference, so they never reach a file. A reference that is
# not held (any more) fails like a missing file; it never falls back to a file of that name.
MEMORY_PREFIX = "memory:"
_MEMORY: dict[str, str] = {}


@contextmanager
def secrets_in_memory(values: dict[str, str]) -> Iterator[dict[str, str]]:
    """References (MEMORY_PREFIX + a random token) for these values, held until the block
    ends: {name: reference}. read_secret returns the value for its reference."""
    refs = {name: MEMORY_PREFIX + secrets.token_hex(16) for name in values}
    for name, ref in refs.items():
        _MEMORY[ref] = values[name]
    try:
        yield refs
    finally:
        for ref in refs.values():
            _MEMORY.pop(ref, None)


def replace_secret(ref: str, value: str) -> bool:
    """web W43d: a credential the provider replaced (a rotated refresh token), written back to
    its in-memory reference so the saved source can keep it; a mounted secret file is never
    rewritten. True when it was kept."""
    if ref.startswith(MEMORY_PREFIX) and ref in _MEMORY and value:
        _MEMORY[ref] = value
        return True
    return False


def memory_secret(ref: str) -> str | None:
    """web W43d: an in-memory reference's value now, or None."""
    return _MEMORY.get(ref) if ref.startswith(MEMORY_PREFIX) else None


def read_secret(path: str, code: str) -> str:
    """A credential from a mounted secret file, or held in memory (web W24); the error never
    names the file."""
    from pathlib import Path

    if path.startswith(MEMORY_PREFIX):
        if path not in _MEMORY:
            raise SourceError(code)
        return _MEMORY[path].strip()
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise SourceError(code) from None
