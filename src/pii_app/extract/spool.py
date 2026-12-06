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
"""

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
    root = tempfile.mkdtemp(prefix="pii-spool-", dir=directory)  # 0700
    reader: Any = None
    try:
        storage = EncryptedStorage(f"{root}/objects", secrets.token_bytes(32))
        written = 0
        with storage.writer(str(uuid.uuid4())) as writer:
            for chunk in chunks:
                written += len(chunk)
                if written > size:  # the file grew since it was listed: read it next run
                    raise ScanError("asset_size_changed")
                writer.write(chunk)
        if written != size:
            raise ScanError("asset_size_changed")
        reader = storage.open_reader(cast(StoredObject, writer.result).storage_key)
        yield reader
    finally:
        if reader is not None:
            reader.close()
        shutil.rmtree(root, ignore_errors=True)
