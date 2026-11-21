"""Model checksum manifest: the SHA-256 of every file in a model directory.

Written once, at provisioning, and kept apart from the model directory (so
whoever can change the model cannot also change what it is checked against).
With a manifest configured, the model directory is checked before the model
loads: a changed, missing or added file fails explicitly, and nothing is loaded.
Without one the directory is not checked, as before.

Only model file names and digests are read or reported; never document data.
"""

import hashlib
import json
import re
from pathlib import Path

from ..schema import ScanError

ALGORITHM = "sha256"
_HEX = re.compile(r"^[0-9a-f]{64}$")
# gap T52c: the revision the directory was provisioned at (a Hugging Face commit, a tag).
REVISION = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_CHUNK = 1024 * 1024


def digest_directory(directory: str | Path) -> dict[str, str]:
    """{relative posix path: sha256 hex} of every file under the directory."""
    root = Path(directory)
    if not root.is_dir():
        raise ScanError("model_directory_unavailable")
    entries = sorted(root.rglob("*"))
    # rglob does not enter a linked folder: its files would be loaded but never
    # checked. Linked files are fine (read through the link, as the loader does).
    if any(p.is_symlink() and p.is_dir() for p in entries):
        raise ScanError("model_directory_has_linked_folder")
    digests = {}
    for path in (p for p in entries if p.is_file()):
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
        digests[path.relative_to(root).as_posix()] = digest.hexdigest()
    if not digests:
        raise ScanError("model_directory_empty")
    return digests


def write_manifest(directory: str | Path, out: str | Path, revision: str | None = None) -> int:
    """Write the manifest of a model directory; return the number of files. revision: what
    the directory was provisioned at, recorded with the files (gap T52c)."""
    if revision is not None and not REVISION.match(revision):
        raise ScanError("model_revision_invalid")
    files = digest_directory(directory)
    content = {"algorithm": ALGORITHM, "files": files,
               **({"revision": revision} if revision else {})}
    Path(out).write_text(json.dumps(content, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return len(files)


def manifest_revision(path: str | Path) -> str | None:
    """The revision a manifest records, or None (none recorded, or the file is unreadable:
    verify() reports that when the model loads)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    revision = data.get("revision") if isinstance(data, dict) else None
    return revision if isinstance(revision, str) and REVISION.match(revision) else None


def load_manifest(path: str | Path) -> dict[str, str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise ScanError("model_manifest_unavailable") from None
    except ValueError:
        raise ScanError("model_manifest_invalid") from None
    files = data.get("files") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("algorithm") != ALGORITHM
            or not isinstance(files, dict) or not files
            or not all(isinstance(name, str) and isinstance(digest, str) and _HEX.match(digest)
                       for name, digest in files.items())):
        raise ScanError("model_manifest_invalid")
    return files


def differences(directory: str | Path, manifest: str | Path) -> dict[str, list[str]]:
    """Model files that differ from the manifest: changed, missing, added."""
    expected, actual = load_manifest(manifest), digest_directory(directory)
    return {
        "changed": sorted(n for n in expected.keys() & actual.keys() if expected[n] != actual[n]),
        "missing": sorted(expected.keys() - actual.keys()),
        "added": sorted(actual.keys() - expected.keys()),
    }


def verify(directory: str | Path, manifest: str | Path) -> None:
    """Raise unless the directory holds exactly the manifest's files."""
    if directory is None:  # a manifest for a model that has no path configured
        raise ScanError("model_manifest_without_model_path")
    if any(differences(directory, manifest).values()):
        raise ScanError("model_files_differ_from_manifest")
