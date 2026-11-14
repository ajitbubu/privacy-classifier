"""Filesystem connector: a local directory or a mounted share (SMB/NFS).

Symlinks are never followed and every path is checked to stay inside the root,
so a link cannot point the scanner at files outside the configured source.
Files with unsupported types are counted, not silently ignored.
"""

import fnmatch
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from ..extract import ALLOWED, MAX_BYTES
from .base import AssetReadError, AssetRef, SourceError


class FsConnector:
    kind = "fs"

    def __init__(self, root: str, include: list[str] | None = None,
                 exclude: list[str] | None = None):
        self.root = Path(root)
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
        def matches(patterns):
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
                relative = Path(entry.path).relative_to(root).as_posix()
                if not self._selected(relative):
                    continue
                if Path(entry.name).suffix.lower() not in ALLOWED:
                    self.stats["skipped_unsupported"] += 1
                    continue
                stat = entry.stat(follow_symlinks=False)
                yield AssetRef(
                    locator=relative,
                    filename=entry.name,
                    digest=f"{stat.st_size}:{stat.st_mtime_ns}",
                    metadata={
                        "size_bytes": stat.st_size,
                        "modified_ms": stat.st_mtime_ns // 1_000_000,
                        "suffix": Path(entry.name).suffix.lower(),
                    },
                )

    def read(self, ref: AssetRef) -> bytes:
        root = self._resolved_root()
        path = root / ref.locator
        try:
            if path.is_symlink():
                raise AssetReadError("symlink_not_followed")
            resolved = path.resolve(strict=True)
            if root not in resolved.parents:
                raise AssetReadError("path_outside_root")
            with open(resolved, "rb") as handle:
                # Read one byte past the limit so oversize files fail explicitly.
                return handle.read(MAX_BYTES + 1)
        except FileNotFoundError:
            raise AssetReadError("asset_vanished") from None
        except PermissionError:
            raise AssetReadError("permission_denied") from None
        except IsADirectoryError:
            raise AssetReadError("not_a_file") from None
        except OSError:
            raise AssetReadError("read_failed") from None
