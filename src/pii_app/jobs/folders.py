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

import copy
import dataclasses
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from ..audit.keys import KeyRing
from ..extract.core import ALLOWED
from ..pipeline import Pipeline
from ..settings import Settings
from ..store.store import Store
from .jobs import Job, JobConfigError, RunnerConfig, run_job

log = logging.getLogger(__name__)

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


class FolderScans:
    """The upload worker's folder-source step: claim one requested or due folder source and
    run it. The worker calls it only when no upload scan or redaction is waiting (uploads
    first); a run in progress is not interrupted, and the worker's heartbeat goes on."""

    def __init__(self, store: Store, pipeline: Pipeline, keyring: KeyRing, settings: Settings,
                 heartbeat: Callable[[], None], config: RunnerConfig | None = None,
                 heartbeat_seconds: float = 10.0):
        self.store, self.pipeline, self.keyring, self.settings = store, pipeline, keyring, settings
        self.heartbeat, self.heartbeat_seconds = heartbeat, heartbeat_seconds
        self.config = config or RunnerConfig.from_env()
        self._with_ocr: Pipeline | None = None

    def _pipeline(self) -> Pipeline:
        """The worker's pipeline with the configured OCR engine: a folder scan extracts in
        this process, while an upload's child process builds its own. Built at first use."""
        if self._with_ocr is None:
            scoped = copy.copy(self.pipeline)
            if scoped.ocr_engine is None and self.settings.ocr:
                from ..providers import build_ocr_engine

                scoped.ocr_engine = build_ocr_engine(self.settings)
            self._with_ocr = scoped
        return self._with_ocr

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat_seconds):
            try:
                self.heartbeat()
            except Exception as exc:  # never the message: the run goes on regardless
                log.warning("worker heartbeat failed", extra={"error": type(exc).__name__})

    def run_once(self) -> bool:
        """Run one claimed folder source. Returns False when none was requested or due."""
        source = self.store.claim_folder_scan()
        if source is None:
            return False
        stop = threading.Event()
        beat = threading.Thread(target=self._beat, args=(stop,), daemon=True)
        beat.start()
        try:
            # Checked again: the folder may have become a link, or PII_SCAN_ROOTS changed.
            check_folder(source["root"], self.settings.scan_roots)
            # web W41: gives way to a queued upload between files; says who asked for it
            run_job(folder_job(source), store=self.store, pipeline=self._pipeline(),
                    keyring=self.keyring, settings=self.settings,
                    config=dataclasses.replace(self.config, yield_to_uploads=True),
                    started_by=source.get("requested_by"))
        except (FolderError, JobConfigError) as exc:
            log.warning("folder source not run", extra={"code": exc.code})
        finally:
            stop.set()
            beat.join()
        return True
