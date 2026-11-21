"""Filesystem connector: a local directory or a mounted share (SMB/NFS).

Symlinks are never followed and every path is checked to stay inside the root,
so a link cannot point the scanner at files outside the configured source.
Files with unsupported types are counted, not silently ignored.
"""

import fnmatch
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from ..extract.core import ALLOWED, MAX_BYTES
from .base import AssetReadError, AssetRef, SourceError


class FsConnector:
    kind = "fs"

    def __init__(self, root: str, include: list[str] | None = None,
                 exclude: list[str] | None = None, record_patterns: list[str] | None = None,
                 max_file_bytes: int | None = None):
        self.root = Path(root)
        self.max_file_bytes = max_file_bytes  # gap T51d: the job's own limit, if any
        # COBOL layouts for record_patterns, by index (jobs.build_connector sets them)
        self.layouts: list[Any] = []
        # Patterns of fixed-width record files, each decoded with the copybook at the
        # same index of the job's `copybooks` (mainframe.py); listed whatever their type.
        self.record_patterns = record_patterns or []
        self.include = include or ["**"]
        self.exclude = exclude or []
        self.stats = {"skipped_unsupported": 0, "skipped_symlink": 0, "skipped_unreadable_dir": 0}

    def _resolved_root(self) -> Path:
        try:
            root = self.root.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError):
            raise SourceError("source_root_missing") from None
        if not root.is_dir():
            raise SourceError("source_root_missing")
        return root

    def _selected(self, relative: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(
                fnmatch.fnmatch(relative, pattern)
                or PurePosixPath(relative).match(pattern)
                for pattern in patterns
            )

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        root = self._resolved_root()
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
            except OSError:
                self.stats["skipped_unreadable_dir"] += 1
                continue
            for entry in entries:
                if entry.is_symlink():
                    self.stats["skipped_symlink"] += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                ref = self._ref(root, Path(entry.path))
                if ref is not None:
                    yield ref

    def _ref(self, root: Path, path: Path) -> AssetRef | None:
        """The asset for one regular file under root, or None when the job does
        not select it or its type is not supported (counted)."""
        relative = path.relative_to(root).as_posix()
        if not self._selected(relative):
            return None
        layout = next((i for i, pattern in enumerate(self.record_patterns)
                       if fnmatch.fnmatch(relative, pattern)
                       or PurePosixPath(relative).match(pattern)), None)
        if layout is None and path.suffix.lower() not in ALLOWED:
            self.stats["skipped_unsupported"] += 1
            return None
        stat = path.stat(follow_symlinks=False)
        return AssetRef(
            locator=relative,
            filename=path.name,
            digest=f"{stat.st_size}:{stat.st_mtime_ns}",
            metadata={
                "size_bytes": stat.st_size,
                "modified_ms": stat.st_mtime_ns // 1_000_000,
                "suffix": path.suffix.lower(),
                **({"copybook": layout} if layout is not None else {}),
            },
        )

    def refs_for(self, relatives: list[str]) -> list[AssetRef]:
        """Assets for these paths (relative to the root), under the rules of
        list_assets: inside the root, no symlink anywhere on the way, a regular
        file, selected by the job, a supported type. A path that no longer
        exists is left out: the next full listing notices that it is gone."""
        root = self._resolved_root()
        refs = []
        for relative in relatives:
            path = root / relative
            try:
                inside = path.parent.resolve(strict=True)
                if inside != root and root not in inside.parents:
                    continue
                # resolve() followed any link in the folders above: refuse if it did.
                if inside != path.parent or path.is_symlink():
                    self.stats["skipped_symlink"] += 1
                    continue
                if not path.is_file():
                    continue
                ref = self._ref(root, path)
            except OSError:
                continue
            if ref is not None:
                refs.append(ref)
        return refs

    def read(self, ref: AssetRef) -> bytes:
        with self.open(ref) as handle:
            # Read one byte past the limit so oversize files fail explicitly.
            return handle.read(MAX_BYTES + 1)

    def open(self, ref: AssetRef) -> BinaryIO:
        """The asset as a binary file object, for readers that take a file a piece at a time
        (mainframe record files: extract/mainframe.py Layout.stream). Same checks as read."""
        root = self._resolved_root()
        path = root / ref.locator
        try:
            if path.is_symlink():
                raise AssetReadError("symlink_not_followed")
            resolved = path.resolve(strict=True)
            if root not in resolved.parents:
                raise AssetReadError("path_outside_root")
            if self.max_file_bytes is not None and resolved.stat().st_size > self.max_file_bytes:
                raise AssetReadError("file_size_limit")  # not read: the job's limit (gap T51d)
            return open(resolved, "rb")
        except FileNotFoundError:
            raise AssetReadError("asset_vanished") from None
        except PermissionError:
            raise AssetReadError("permission_denied") from None
        except IsADirectoryError:
            raise AssetReadError("not_a_file") from None
        except OSError:
            raise AssetReadError("read_failed") from None
