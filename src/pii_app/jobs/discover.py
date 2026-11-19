"""Find folders that no job scans (gap C3).

Given a parent folder (a share root) and the job files in use, list the
parent's immediate folders and say which of them no job covers:

  covered     a job's source root is this folder, or contains it
  partly      a job scans something inside this folder, but not all of it
  unscanned   no job reaches it

Only names are read: no file is opened, nothing below the first level is
listed, symlinks are not followed, and nothing is stored or scanned. A job's
include/exclude patterns are not considered: "covered" means a job's root
reaches the folder, not that every file in it is selected.

Reported names are masked like locators, because a folder name can hold
personal data. With a template, a job file is written for each unscanned
folder (opt-in): named after the template and a hash of the path, never after
the folder; never overwriting a file; never run from here.
"""

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..connectors.base import SourceError, mask_locator
from ..schema import Fingerprint
from .jobs import Job


@dataclass(frozen=True)
class Folder:
    id: str  # short hash of the resolved path: ties a report line to a job file
    name: str  # masked
    path: Path  # resolved; never printed
    state: str  # covered | partly | unscanned


def discover(parent: str, jobs: list[Job],
             fingerprint: Callable[[str, str], Fingerprint]) -> tuple[list[Folder], int]:
    """The parent's immediate folders with their state, and how many symlinks
    were skipped."""
    try:
        root = Path(parent).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        raise SourceError("source_root_missing") from None
    if not root.is_dir():
        raise SourceError("source_root_missing")
    roots = [Path(job.source.root).resolve() for job in jobs if job.source.kind == "fs"]
    try:
        entries = sorted(os.scandir(root), key=lambda entry: entry.name)
    except OSError:
        raise SourceError("source_root_unreadable") from None

    folders, symlinks = [], 0
    for entry in entries:
        if entry.is_symlink():
            symlinks += 1
            continue
        if not entry.is_dir(follow_symlinks=False):
            continue
        path = Path(entry.path)
        if any(job_root == path or job_root in path.parents for job_root in roots):
            state = "covered"
        elif any(path in job_root.parents for job_root in roots):
            state = "partly"
        else:
            state = "unscanned"
        folders.append(Folder(
            id=hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:8],
            name=mask_locator(entry.name, fingerprint), path=path, state=state))
    return folders, symlinks


def write_jobs(folders: list[Folder], template: Job, out_dir: Path) -> tuple[list[str], list[str]]:
    """Write a job file for each unscanned folder. Returns (created, already
    there) file names. An existing file is left exactly as it is."""
    out_dir.mkdir(parents=True, exist_ok=True)
    created, existing = [], []
    for folder in folders:
        if folder.state != "unscanned":
            continue
        name = f"{template.name[:91]}-{folder.id}"
        job = Job.model_validate({
            **template.model_dump(mode="json", exclude_none=True), "name": name,
            "source": {**template.source.model_dump(mode="json"), "root": str(folder.path)}})
        target = out_dir / f"{name}.yaml"
        try:
            with open(target, "x", encoding="utf-8") as handle:
                yaml.safe_dump(job.model_dump(mode="json", exclude_none=True), handle,
                               sort_keys=False)
            created.append(target.name)
        except FileExistsError:
            existing.append(target.name)
    return created, existing
