"""Folders on the scanning machine, for the web UI's folder picker and folder sources (gap T59).

A folder source is read where it is, by jobs.run_job, as a `kind: fs` job is. The picker
lists one folder at a time: its subfolders by name and how many files of a supported type
it holds, never a file's name or content.

- Any folder the server process can read, or only those under PII_SCAN_ROOTS when set.
- Links are never listed or followed, and a path with a link in it is refused: the folder
  connector does not follow them either (connectors/fs.py).
- Only absolute paths without `..`.
- Errors are fixed codes (FolderError); paths are never logged.
"""

import os
from pathlib import Path, PurePosixPath
from typing import Any

from ..extract.core import ALLOWED
from .jobs import Job

MAX_FOLDERS = 500  # subfolders shown at once; the rest are counted as not shown
MAX_ENTRIES = 20_000  # entries looked at in one folder: a huge folder is not walked whole


class FolderError(Exception):
    """A fixed code, never a path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _inside(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == root or path.startswith(root.rstrip(os.sep) + os.sep) for root in roots)


def check_folder(path: str, roots: tuple[str, ...]) -> str:
    """The folder at path (absolute, normalized), or FolderError: folder_path_invalid,
    folder_is_link, folder_not_found, folder_outside_roots."""
    if not path or "\x00" in path or not os.path.isabs(path) or ".." in PurePosixPath(path).parts:
        raise FolderError("folder_path_invalid")
    folder = os.path.normpath(path)
    if os.path.realpath(folder) != folder:
        raise FolderError("folder_is_link")  # a link somewhere on the way
    if not os.path.isdir(folder):
        raise FolderError("folder_not_found")
    if roots and not _inside(folder, roots):
        raise FolderError("folder_outside_roots")
    return folder


def browse(path: str | None, roots: tuple[str, ...]) -> dict[str, Any]:
    """One folder's subfolders and its count of supported files. Without a path: the
    starting points (PII_SCAN_ROOTS, or the filesystem root)."""
    if path is None:
        starts = roots or (os.sep,)
        return {"path": None, "parent": None, "supported_files": 0, "truncated": False,
                "folders": [{"name": root, "path": root} for root in starts]}
    folder = check_folder(path, roots)
    names: list[str] = []
    files, looked, truncated = 0, 0, False
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                looked += 1
                if looked > MAX_ENTRIES:
                    truncated = True
                    break
                # follow_symlinks=False: a link is neither a folder nor a file here
                if entry.is_dir(follow_symlinks=False):
                    if len(names) >= MAX_FOLDERS:
                        truncated = True
                    else:
                        names.append(entry.name)
                elif entry.is_file(follow_symlinks=False) \
                        and Path(entry.name).suffix.lower() in ALLOWED:
                    files += 1
    except OSError:
        raise FolderError("folder_not_readable") from None
    top = folder == os.sep or (roots and folder in roots)
    return {"path": folder, "parent": None if top else os.path.dirname(folder),
            "supported_files": files, "truncated": truncated,
            "folders": [{"name": name, "path": os.path.join(folder, name)}
                        for name in sorted(names, key=str.lower)]}


def folder_job(source: dict[str, Any]) -> Job:
    """The job a folder source runs: a `kind: fs` job over its folder, every supported file."""
    return Job.model_validate({"version": 1, "name": source["name"],
                               "interval_minutes": source["interval_minutes"],
                               "source": {"kind": "fs", "root": source["root"]}})


def __getattr__(name: str) -> Any:
    """FolderScans is jobs/saved.SavedScans since web W24 (it runs saved sources of every
    kind, folder sources among them)."""
    if name == "FolderScans":
        from .saved import SavedScans

        return SavedScans
    raise AttributeError(name)
