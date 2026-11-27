"""Encrypted on-disk storage for uploaded originals and redacted outputs (ui eng D6).

Layout: <data_dir>/<scan_id>/<object_id>, directories 0700, files 0600. Every
object is encrypted; plaintext never touches the disk, not even temporarily.

Format: the STREAM construction as used by Tink's AES-GCM-HKDF streaming AEAD.

    header  = MAGIC (5) | salt (32) | nonce_prefix (7)
    subkey  = HKDF-SHA256(master_key, salt, info = "pii-storage-v1|" + storage_key)
    chunk i = AES-256-GCM(subkey, nonce = nonce_prefix | i (4, big-endian) | last (1),
                          plaintext <= 64 KiB, aad = header)

Binding the storage key into the subkey stops two objects being swapped; the
counter stops reordering; the last-chunk flag stops truncation (dropping the
final chunk leaves a chunk that was sealed with last = 0). Every object has
exactly one last chunk, so an empty upload is one empty sealed chunk.

A process that parses an untrusted file (a parser child) never gets the master
key: it gets an ObjectAccess, which holds one object's subkey and path, so it
can read (or write) that object and decrypt nothing else.

Errors are codes, never paths or names (CLAUDE.md: never log filenames).
"""

import fcntl
import hashlib
import hmac
import io
import os
import re
import secrets
import shutil
import stat
import uuid
from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"PIIS1"
SALT_BYTES = 32
PREFIX_BYTES = 7
HEADER_BYTES = len(MAGIC) + SALT_BYTES + PREFIX_BYTES
CHUNK_BYTES = 64 * 1024
TAG_BYTES = 16
MAX_CHUNKS = 2**32 - 1

_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class StorageError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    size_bytes: int
    sha256: str  # of the plaintext


def load_key(path: str | None) -> bytes:
    """Read the 32-byte master key: raw bytes or 64 hex characters. The file
    must be readable by its owner only; anything else refuses to start."""
    if not path:
        raise StorageError("storage_key_missing")
    try:
        info = os.stat(path)
    except FileNotFoundError:
        raise StorageError("storage_key_missing") from None
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise StorageError("storage_key_insecure")
    data = Path(path).read_bytes()
    if len(data) == 32:
        return data
    try:
        key = bytes.fromhex(data.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError):
        raise StorageError("storage_key_invalid") from None
    if len(key) != 32:
        raise StorageError("storage_key_invalid")
    return key


@dataclass(frozen=True)
class ObjectAccess:
    """Access to one object without the master key: what a parser child is
    given. From EncryptedStorage.access (an existing object: read only) or
    new_access (an object still to be written: write once, then read)."""
    path: Path
    storage_key: str
    subkey: bytes = field(repr=False)
    salt: bytes | None = field(default=None, repr=False)  # only for a new object

    def open_reader(self) -> "DecryptingReader":
        return DecryptingReader(self.path, self.subkey)

    def read_all(self) -> bytes:
        with self.open_reader() as reader:
            return reader.read()

    def segment_check_key(self) -> bytes:
        """Key for keyed hashes of this object's extracted text (segment_digest).
        Derived from the subkey under its own label: never the encryption key."""
        return hmac.new(self.subkey, b"pii-segment-check-v1", hashlib.sha256).digest()

    def writer(self) -> "ObjectWriter":
        if self.salt is None:
            raise StorageError("storage_object_read_only")
        return ObjectWriter(self)


def segment_digest(check_key: bytes, locus: str, text: str) -> str:
    """Keyed hash of one segment's text, recorded at scan time so redaction can
    tell that the text it reads again (OCR, PDFium) is the text the scan read.
    Keyed: a short text (an ID number alone) can't be confirmed by guessing."""
    message = locus.encode("utf-8") + b"\x00" + text.encode("utf-8")
    return hmac.new(check_key, message, hashlib.sha256).hexdigest()


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    if index > MAX_CHUNKS:
        raise StorageError("storage_object_too_large")
    return prefix + index.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


# PRD U8: encrypted at rest
class EncryptedStorage:
    def __init__(self, root: str | Path, key: bytes):
        if len(key) != 32:
            raise StorageError("storage_key_invalid")
        self._key = key
        self.root = Path(root)
        if self.root.exists():
            if self.root.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise StorageError("storage_dir_insecure")
        else:
            self.root.mkdir(mode=0o700, parents=True)

    # --- keys and paths --------------------------------------------------------

    def _derive(self, salt: bytes, storage_key: str) -> bytes:
        hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                    info=b"pii-storage-v1|" + storage_key.encode("ascii"))
        return hkdf.derive(self._key)

    def _subkey(self, salt: bytes, storage_key: str) -> AESGCM:
        return AESGCM(self._derive(salt, storage_key))

    def access(self, storage_key: str) -> ObjectAccess:
        """Read access to one existing object, safe to hand to a parser child."""
        path = self._path(storage_key)
        try:
            with open(path, "rb") as handle:
                header = handle.read(HEADER_BYTES)
        except FileNotFoundError:
            raise StorageError("storage_object_missing") from None
        if len(header) != HEADER_BYTES or not header.startswith(MAGIC):
            raise StorageError("storage_object_corrupt")
        salt = header[len(MAGIC):len(MAGIC) + SALT_BYTES]
        return ObjectAccess(path, storage_key, self._derive(salt, storage_key))

    def new_access(self, scan_id: str) -> ObjectAccess:
        """Access to a new object of a scan: its key is chosen here, so the
        caller knows what to delete if the writer fails."""
        directory = self._scan_dir(scan_id)
        directory.mkdir(mode=0o700, exist_ok=True)
        storage_key = f"{scan_id}/{uuid.uuid4()}"
        salt = secrets.token_bytes(SALT_BYTES)
        return ObjectAccess(self._path(storage_key), storage_key,
                            self._derive(salt, storage_key), salt)

    def _scan_dir(self, scan_id: str) -> Path:
        if not _ID.match(scan_id):
            raise StorageError("storage_key_malformed")
        return self.root / scan_id

    def _path(self, storage_key: str) -> Path:
        parts = storage_key.split("/")
        if len(parts) != 2 or not all(_ID.match(p) for p in parts):
            raise StorageError("storage_key_malformed")
        return self.root / parts[0] / parts[1]

    # --- write -----------------------------------------------------------------

    def writer(self, scan_id: str) -> "ObjectWriter":
        return self.new_access(scan_id).writer()

    # --- read ------------------------------------------------------------------

    def read_chunks(self, storage_key: str) -> Generator[bytes, None, None]:
        """Yield plaintext chunks. Raises StorageError("storage_object_corrupt")
        on any tampering, reordering, truncation or wrong key, possibly after
        earlier chunks were yielded: callers must not treat partial output as
        complete unless the iterator finishes."""
        path = self._path(storage_key)
        try:
            handle = open(path, "rb")
        except FileNotFoundError:
            raise StorageError("storage_object_missing") from None
        with handle:
            header = handle.read(HEADER_BYTES)
            if len(header) != HEADER_BYTES or not header.startswith(MAGIC):
                raise StorageError("storage_object_corrupt")
            salt = header[len(MAGIC):len(MAGIC) + SALT_BYTES]
            prefix = header[len(MAGIC) + SALT_BYTES:]
            aead = self._subkey(salt, storage_key)
            sealed_size = CHUNK_BYTES + TAG_BYTES
            index = 0
            current = handle.read(sealed_size)
            while True:
                following = handle.read(sealed_size)
                last = not following
                if len(current) < TAG_BYTES or (not last and len(current) != sealed_size):
                    raise StorageError("storage_object_corrupt")
                try:
                    plain = aead.decrypt(_nonce(prefix, index, last), current, header)
                except InvalidTag:
                    raise StorageError("storage_object_corrupt") from None
                yield plain
                if last:
                    return
                current = following
                index += 1

    def read_all(self, storage_key: str) -> bytes:
        return b"".join(self.read_chunks(storage_key))

    def open_reader(self, storage_key: str) -> "DecryptingReader":
        """A seekable, read-only file object over the plaintext. Each read
        decrypts only the chunks it touches, so parsers that need random access
        (ZIP-based XLSX/DOCX, PDF) work on large objects without the whole
        plaintext in memory or on disk."""
        return self.access(storage_key).open_reader()

    # --- delete ----------------------------------------------------------------

    def delete_scan(self, scan_id: str) -> None:
        """Remove every object of a scan. Missing directories are not an error."""
        directory = self._scan_dir(scan_id)
        if directory.exists():
            shutil.rmtree(directory)

    def delete(self, storage_key: str) -> None:
        """Remove one object (e.g. a superseded redacted output). Missing is fine."""
        self._path(storage_key).unlink(missing_ok=True)

    def scan_ids(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and _ID.match(p.name))

    # --- web W20 (PRD U6): an object that arrives in pieces --------------------

    def begin_upload(self, scan_id: str) -> str:
        """Start an object whose plaintext arrives over several requests: its header is
        written to the object's .part file now, UploadAppender adds sealed blocks to it, and
        UploadAppender.finish gives it its name. Returns the object's storage key."""
        access = self.new_access(scan_id)
        assert access.salt is not None  # a new object's access always has one
        fd = os.open(_part_path(access.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, MAGIC + access.salt + secrets.token_bytes(PREFIX_BYTES))
            os.fsync(fd)
        finally:
            os.close(fd)
        return access.storage_key

    def _part_access(self, storage_key: str) -> ObjectAccess:
        path = self._path(storage_key)
        try:
            with open(_part_path(path), "rb") as handle:
                header = handle.read(HEADER_BYTES)
        except FileNotFoundError:
            raise StorageError("upload_part_missing") from None
        if len(header) != HEADER_BYTES or not header.startswith(MAGIC):
            raise StorageError("storage_object_corrupt")
        return ObjectAccess(path, storage_key,
                            self._derive(header[len(MAGIC):len(MAGIC) + SALT_BYTES], storage_key))

    def upload_appender(self, storage_key: str, size: int) -> "UploadAppender":
        return UploadAppender(self._part_access(storage_key), size)

    def upload_offset(self, storage_key: str, size: int) -> int:
        """Bytes of the object the server holds, so the sender resends from there."""
        try:
            sealed = _part_path(self._path(storage_key)).stat().st_size - HEADER_BYTES
        except FileNotFoundError:
            raise StorageError("upload_part_missing") from None
        return _committed(sealed, size)

    def discard_upload(self, storage_key: str) -> None:
        """Remove an object that will not be finished. Missing is fine."""
        _part_path(self._path(storage_key)).unlink(missing_ok=True)


class ObjectWriter:
    """Streams plaintext into one encrypted object. Use as a context manager;
    the object appears under its final name only after a clean exit, and a
    failed write leaves nothing behind."""

    def __init__(self, access: ObjectAccess):
        self.storage_key = access.storage_key
        self._final = access.path
        self._tmp = _part_path(self._final)
        self._prefix = secrets.token_bytes(PREFIX_BYTES)
        if access.salt is None:  # an ObjectAccess for reading only has no salt to write
            raise StorageError("storage_object_unwritable")
        self._header = MAGIC + access.salt + self._prefix
        self._aead = AESGCM(access.subkey)
        self._buffer = bytearray()
        self._index = 0
        self._size = 0
        self._digest = hashlib.sha256()
        self._fd: int | None = None
        self.result: StoredObject | None = None

    def __enter__(self) -> "ObjectWriter":
        self._fd = fd = os.open(self._tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, self._header)
        return self

    def write(self, data: bytes) -> None:
        self._size += len(data)
        self._digest.update(data)
        self._buffer += data
        # Keep at least one byte back so the final chunk is sealed with last = 1.
        while len(self._buffer) > CHUNK_BYTES:
            self._seal(bytes(self._buffer[:CHUNK_BYTES]), last=False)
            del self._buffer[:CHUNK_BYTES]

    def _seal(self, plain: bytes, last: bool) -> None:
        sealed = self._aead.encrypt(_nonce(self._prefix, self._index, last), plain, self._header)
        os.write(self._open_fd(), sealed)
        self._index += 1

    def _open_fd(self) -> int:
        if self._fd is None:
            raise StorageError("storage_writer_not_open")
        return self._fd

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: object) -> Literal[False]:
        failed = exc_type is not None
        try:
            if not failed:
                self._seal(bytes(self._buffer), last=True)
                os.fsync(self._open_fd())
        except BaseException:
            failed = True
            raise
        finally:
            os.close(self._open_fd())
            self._buffer.clear()
            if failed:
                self._tmp.unlink(missing_ok=True)
        if failed:
            return False
        os.replace(self._tmp, self._final)
        self.result = StoredObject(self.storage_key, self._size, self._digest.hexdigest())
        return False


def _part_path(path: Path) -> Path:
    """Where an object is written before it is whole: it appears under its own name only
    when complete."""
    return path.with_name(f".{path.name}.part")


_SEALED_BLOCK = CHUNK_BYTES + TAG_BYTES


def _sealed_length(offset: int, size: int) -> int:
    """Bytes after the header that hold the first `offset` plaintext bytes of an object
    of `size`: whole blocks, and the last (shorter) one once the object is complete."""
    if offset < size:
        return offset // CHUNK_BYTES * _SEALED_BLOCK
    blocks = max(1, -(-size // CHUNK_BYTES))
    return (blocks - 1) * _SEALED_BLOCK + size - (blocks - 1) * CHUNK_BYTES + TAG_BYTES


def _committed(sealed: int, size: int) -> int:
    """Plaintext bytes that `sealed` bytes after the header hold: the whole object once its
    last block is in, else whole blocks only (a block cut off mid-write counts for nothing)."""
    if sealed == _sealed_length(size, size):
        return size
    blocks = max(1, -(-size // CHUNK_BYTES))
    return min(sealed // _SEALED_BLOCK, blocks - 1) * CHUNK_BYTES


class UploadAppender:
    """Adds plaintext to an object begun with EncryptedStorage.begin_upload (web W20, PRD U6).
    Use as a context manager. One at a time: while one is open, another on the same object is
    refused (upload_busy). Opening it cuts off a block left half written by a broken request.
    Each whole 64 KiB block is sealed with its place in the object as it arrives, the object's
    last block marked last, so the result is exactly what ObjectWriter writes. Bytes of a
    block not yet whole when it closes are dropped, never written: `offset` says where the
    sender resumes."""

    def __init__(self, access: ObjectAccess, size: int):
        self.storage_key = access.storage_key
        self._final = access.path
        self._part = _part_path(access.path)
        self._subkey = access.subkey
        self.size = size
        self.offset = 0
        self._buffer = bytearray()
        self._fd: int | None = None

    def __enter__(self) -> "UploadAppender":
        try:
            fd = os.open(self._part, os.O_RDWR)
        except FileNotFoundError:
            raise StorageError("upload_part_missing") from None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise StorageError("upload_busy") from None
        header = os.pread(fd, HEADER_BYTES, 0)
        if len(header) != HEADER_BYTES or not header.startswith(MAGIC):
            os.close(fd)
            raise StorageError("storage_object_corrupt")
        self._fd = fd
        self._header = header
        self._prefix = header[len(MAGIC) + SALT_BYTES:]
        self._aead = AESGCM(self._subkey)
        self.offset = _committed(os.fstat(fd).st_size - HEADER_BYTES, self.size)
        end = HEADER_BYTES + _sealed_length(self.offset, self.size)
        os.ftruncate(fd, end)
        os.lseek(fd, end, os.SEEK_SET)
        return self

    def _open_fd(self) -> int:
        if self._fd is None:
            raise StorageError("storage_writer_not_open")
        return self._fd

    def write(self, data: bytes) -> None:
        if self.offset + len(self._buffer) + len(data) > self.size:
            raise StorageError("upload_exceeds_size")
        self._buffer += data
        while self._buffer and (len(self._buffer) >= CHUNK_BYTES
                                or self.offset + len(self._buffer) == self.size):
            block = bytes(self._buffer[:CHUNK_BYTES])
            last = self.offset + len(block) == self.size
            nonce = _nonce(self._prefix, self.offset // CHUNK_BYTES, last)
            os.write(self._open_fd(), self._aead.encrypt(nonce, block, self._header))
            del self._buffer[:len(block)]
            self.offset += len(block)

    def finish(self) -> StoredObject:
        """Name the complete object, after reading it back once: every block must open,
        and the bytes give its SHA-256 (the hash cannot be carried between requests)."""
        if self.offset != self.size:
            raise StorageError("upload_incomplete")
        os.fsync(self._open_fd())
        digest, length = hashlib.sha256(), 0
        with DecryptingReader(self._part, self._subkey) as reader:
            while piece := reader.read(1024 * 1024):
                digest.update(piece)
                length += len(piece)
        if length != self.size:
            raise StorageError("storage_object_corrupt")
        os.replace(self._part, self._final)
        return StoredObject(self.storage_key, self.size, digest.hexdigest())

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: object) -> Literal[False]:
        self._buffer.clear()
        fd = self._open_fd()
        self._fd = None
        try:
            os.fsync(fd)
        finally:
            os.close(fd)  # the lock goes with it
        return False


class DecryptingReader(io.RawIOBase):
    """Random access into one encrypted object. Chunk i sits at a fixed offset
    (every chunk but the last is CHUNK_BYTES of plaintext), so a seek decrypts
    only the chunk it lands in. Authentication is per chunk as when streaming:
    a tampered, reordered or truncated object raises storage_object_corrupt on
    the first read that touches the damage."""

    def __init__(self, path: Path, subkey: bytes):
        super().__init__()
        try:
            self._file = open(path, "rb")  # noqa: SIM115 - closed by close()
        except FileNotFoundError:
            raise StorageError("storage_object_missing") from None
        header = self._file.read(HEADER_BYTES)
        if len(header) != HEADER_BYTES or not header.startswith(MAGIC):
            self._file.close()
            raise StorageError("storage_object_corrupt")
        self._header = header
        self._prefix = header[len(MAGIC) + SALT_BYTES:]
        # A subkey derived for another header (the file was replaced since) fails
        # the first chunk's authentication: storage_object_corrupt.
        self._aead = AESGCM(subkey)
        sealed = os.fstat(self._file.fileno()).st_size - HEADER_BYTES
        step = CHUNK_BYTES + TAG_BYTES
        self._chunks = max(1, -(-sealed // step))
        last_sealed = sealed - (self._chunks - 1) * step
        if last_sealed < TAG_BYTES:
            self._file.close()
            raise StorageError("storage_object_corrupt")
        self._size = (self._chunks - 1) * CHUNK_BYTES + last_sealed - TAG_BYTES
        self._position = 0
        self._cached: tuple[int, bytes] | None = None

    @property
    def size(self) -> int:
        return self._size

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self._size}[whence]
        if base + offset < 0:
            raise ValueError("negative seek position")
        self._position = base + offset
        return self._position

    def _chunk(self, index: int) -> bytes:
        if self._cached and self._cached[0] == index:
            return self._cached[1]
        step = CHUNK_BYTES + TAG_BYTES
        self._file.seek(HEADER_BYTES + index * step)
        sealed = self._file.read(step)
        last = index == self._chunks - 1
        try:
            plain = self._aead.decrypt(_nonce(self._prefix, index, last), sealed, self._header)
        except InvalidTag:
            raise StorageError("storage_object_corrupt") from None
        self._cached = (index, plain)
        return plain

    def readinto(self, buffer: Any) -> int:
        """Fill the buffer across chunk boundaries (short only at the end):
        parsers such as zipfile expect read(n) to return n bytes when it can."""
        view = memoryview(buffer).cast("B")
        filled = 0
        while filled < len(view) and self._position < self._size:
            index, offset = divmod(self._position, CHUNK_BYTES)
            piece = self._chunk(index)[offset:offset + len(view) - filled]
            view[filled:filled + len(piece)] = piece
            filled += len(piece)
            self._position += len(piece)
        return filled

    def close(self) -> None:
        if not self.closed:
            self._file.close()
            self._cached = None
        super().close()
