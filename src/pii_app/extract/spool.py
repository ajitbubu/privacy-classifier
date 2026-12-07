"""An encrypted, seekable spool for a remote file too large for memory (gap T116; the scale plan's
S6, infra R9, R39).

A scheduled run reads a file over MAX_BYTES of a type the streaming extractor takes
(extract_stream) through a spool: the connector's byte stream is written here sealed with
AES-GCM (store/storage.py's streaming format) under a key made for this one file and held
only in memory, then read back through a seekable decrypting reader. Plaintext never touches
disk, and a spool left by a crash cannot be read by anyone: its key died with the process. The
spool's directory is 0700 and removed when the file is done.

The stream must give exactly the size the listing recorded: fewer or more bytes fail the file
(asset_size_changed), never a cut-short read.

The spool is written under PII_SPOOL_DIR when set (made 0700 if missing), else the system's
temporary folder. A file can be gigabytes: in a container whose /tmp is memory (deploy/compose.yaml
mounts it as tmpfs), the spool belongs on a disk (deploy/compose.yaml sets it on the store's
volume). A spool that cannot be written (the folder missing or not writable, the disk full)
fails the file as spool_unavailable, never the run.
"""

import os
import secrets
import shutil
import tempfile
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any, cast

from ..schema import ScanError
from ..store.storage import DecryptingReader, EncryptedStorage, StoredObject


@contextmanager
def spooled(chunks: Iterable[bytes], size: int, limit: int,
            directory: str | None = None) -> Iterator[DecryptingReader]:
    """A seekable reader over `chunks`, spooled encrypted. `size` is the size the listing
    recorded; more than `limit` bytes is refused before anything is read (file_size_limit)."""
    if size > limit:
        raise ScanError("file_size_limit")
    directory = directory or os.getenv("PII_SPOOL_DIR") or None  # gap T116
    try:
        if directory is not None:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        root = tempfile.mkdtemp(prefix="pii-spool-", dir=directory)  # 0700
    except OSError:
        raise ScanError("spool_unavailable") from None
    reader: Any = None
    try:
        written = 0
        try:  # the disk full, or the folder gone: this file fails, not the run
            storage = EncryptedStorage(f"{root}/objects", secrets.token_bytes(32))
            with storage.writer(str(uuid.uuid4())) as writer:
                for chunk in _from_source(chunks):
                    written += len(chunk)
                    if written > size:  # the file grew since it was listed: read it next run
                        raise ScanError("asset_size_changed")
                    writer.write(chunk)
        except _SourceFailed as failed:
            raise failed.error from None  # the connector's own error, as it raised it
        except OSError:
            raise ScanError("spool_unavailable") from None
        if written != size:
            raise ScanError("asset_size_changed")
        reader = storage.open_reader(cast(StoredObject, writer.result).storage_key)
        yield reader
    finally:
        if reader is not None:
            reader.close()
        shutil.rmtree(root, ignore_errors=True)


class _SourceFailed(Exception):
    """An OSError of the connector's stream, kept apart from the spool's own."""

    def __init__(self, error: OSError):
        super().__init__()
        self.error = error


def _from_source(chunks: Iterable[bytes]) -> Iterator[bytes]:
    try:
        yield from chunks
    except OSError as exc:
        raise _SourceFailed(exc) from None
