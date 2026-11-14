"""Connector contract and locator masking.

Locators (paths, keys, table names) are stored and shown to operators, so
personal data inside them is masked before it leaves the runner:
"HR/Aadhaar_123456789012.pdf" -> "HR/Aadhaar_[IN_AADHAAR#3f2a9c1b].pdf".
The tag is a keyed-hash prefix, so the same value masks the same way across
runs without being recoverable from the store.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Protocol

from ..detect import RuleDetector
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
    metadata: dict = field(default_factory=dict)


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
