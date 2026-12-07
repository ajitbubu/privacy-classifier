"""Log files (gap T144; infra T9, R16, F7; the scale plan's §4.9 and S10): a folder of log files
on this machine or a mounted share, each read from where its last read ended.

A log grows at its end. Each file's checkpoint is kept with its findings, in the one transaction
of each part a run commits: the file's identity (device and inode), how many bytes are read (up
to the last complete line) and keyed digests of its first 4 KiB, of the 4 KiB before that
offset and of every byte up to it, never the bytes. The next read starts at the offset when the same file still holds the
same bytes there, and what earlier reads found is carried forward (store.record_asset carried).
A file replaced, truncated or rotated under its name (another identity, fewer bytes, other bytes
at its start or before the offset) is read again from its start, and its last part retires what
it no longer holds. A line still being written (no newline yet) waits for the next read; the
object's coverage says so (partial:log_line_incomplete). A run killed part way resumes at the
last part it committed (gap T143). Rotated names (app.log.1, app.log-20261206, access_log) are
read as logs (a job may take only live files or only rotated ones, gap T145: live traffic and
the backfill as two jobs, each holding its own source); a gzip archive (.gz) is a final file, read whole, and a read killed part way
decompresses it again up to the offset without reading those bytes again. Each line goes through
the extraction of its type: text (.log, .txt) or JSON lines (.jsonl, with field paths).
"""

import gzip
import hashlib
import math
import os
import re
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

from ..extract import core
from ..extract.archive import MAX_RATIO
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, Part, Parts
from .fs import FsConnector

LOG_SUFFIXES = (".log", ".txt", ".jsonl")
# A rotation's suffix: app.log.1, app.log-20261206, app.log.2026-12-06, app.log-2026-12-06T10
_ROTATION = re.compile(r"[._-](?:\d{1,6}|\d{8}(?:[T_-]?\d{2,6})?"
                       r"|\d{4}-\d{2}-\d{2}(?:[T_-]?\d{2}(?:[:-]?\d{2}){0,2})?)$")
EDGE = 4096  # the bytes at a log's start and before its offset that the checkpoint's digests cover
PART_BYTES = 1024 * 1024  # a part's lines: about a tenth of one read's 10 MiB, as FileParts'
BLOCK = 64 * 1024


def log_name(name: str) -> tuple[str, bool] | None:
    """(the name a log file is read as, whether it is gzip-compressed), or None when it is not a
    log: app.log.1 -> app.log; access_log-20261206.gz -> access_log.log, compressed."""
    compressed = name.lower().endswith(".gz")
    stem = name[:-3] if compressed else name
    for _ in range(2):
        if Path(stem).suffix.lower() in LOG_SUFFIXES:
            return stem, compressed
        if stem.lower().endswith("_log"):  # Apache's access_log and error_log
            return f"{stem}.log", compressed
        stripped = _ROTATION.sub("", stem)
        if stripped == stem:
            return None
        stem = stripped
    return None


class LogsConnector(FsConnector):
    """A folder of log files (fs.py's rules: inside the root, no symlink followed). build_connector
    gives it the key ring's mac, for the checkpoint's digests."""
    kind = "logs"

    def __init__(self, root: str, include: list[str] | None = None,
                 exclude: list[str] | None = None, files: str = "all"):
        super().__init__(root, include=include, exclude=exclude)
        # gap T145: live files (app.log), rotated ones (app.log.1, app.log.2.gz), or both
        self.files = files
        self.mac: Callable[[str, str], str] | None = None
        self.key_id: str | None = None

    def _ref(self, root: Path, path: Path) -> AssetRef | None:
        relative = path.relative_to(root).as_posix()
        if not self._selected(relative):
            return None
        named = log_name(path.name)
        if named is None:
            self.stats["skipped_unsupported"] += 1
            return None
        name, compressed = named
        live = (name, compressed) == (path.name, False)
        if self.files != "all" and live != (self.files == "live"):
            return None  # the other job's (gap T145): not this one's, never counted
        stat = path.stat(follow_symlinks=False)
        return AssetRef(
            locator=relative, filename=name, digest=f"{stat.st_size}:{stat.st_mtime_ns}",
            metadata={"size_bytes": stat.st_size, "modified_ms": stat.st_mtime_ns // 1_000_000,
                      "suffix": Path(name).suffix.lower(), "log_compressed": compressed})


class LogParts(Parts):
    """One log file's new lines, a part at a time, from its checkpoint (the asset's last read)
    when the file still holds what was read, else from its start. appended says which, after
    the first part: what the last read found is then carried forward."""
    counted = ("log_bytes_read", "log_lines_read")

    def __init__(self, connector: Any, ref: AssetRef, checkpoint: dict[str, Any] | None):
        self.connector, self.ref, self.checkpoint = connector, ref, checkpoint
        self.compressed = bool(ref.metadata.get("log_compressed"))
        self.size = int(ref.metadata.get("size_bytes") or 0)
        self.appended = False
        self.start = 0
        self.pending = 0  # bytes of a line still being written, left for the next read
        self._head = b""
        self._tail = b""
        self._prefix = hashlib.sha256()  # every byte up to the offset, for the checkpoint

    @property
    def expected(self) -> int:
        return max(1, math.ceil(max(0, self.size - self.start) / PART_BYTES))

    def coverage(self) -> str:
        return "partial:log_line_incomplete" if self.pending else "full"

    def metadata(self) -> dict[str, Any]:
        return {"log_read_from": self.start, "log_pending_bytes": self.pending}

    def _logical(self, raw: BinaryIO) -> BinaryIO:
        """The log's bytes from its start: a gzip archive decompressed as it is read."""
        raw.seek(0)
        return gzip.GzipFile(fileobj=raw, mode="rb") if self.compressed else raw  # type: ignore[return-value]

    def _mac(self, purpose: str, data: bytes) -> str:
        assert self.connector.mac is not None
        return str(self.connector.mac(purpose, data.hex()))

    def _resume(self, raw: BinaryIO, identity: str, size: int) -> BinaryIO:
        """The log positioned where this read starts: at the checkpoint's offset when the file
        holds there what the last read read, else at its start."""
        checkpoint = self.checkpoint
        stream = self._logical(raw)
        if (not checkpoint or self.connector.mac is None
                or checkpoint.get("identity") != identity
                or checkpoint.get("key_id") != self.connector.key_id):
            return stream
        offset = int(checkpoint["offset"])
        # truncated; a gzip archive is a final file: any change, read from its start
        changed = checkpoint.get("disk_size") != size if self.compressed else size < offset
        if changed:
            return stream
        head, tail, seen, prefix = b"", b"", 0, hashlib.sha256()
        while seen < offset:
            block = self._read(stream, min(BLOCK, offset - seen), size, seen)
            if not block:
                return self._logical(raw)
            if len(head) < EDGE:
                head += block[:EDGE - len(head)]
            tail = (tail + block)[-EDGE:]
            prefix.update(block)
            seen += len(block)
        # the whole prefix too: a rewrite between the first and last 4 KiB changes neither edge
        # (a checkpoint from before it has the edges only)
        if (self._mac("log-head", head) != checkpoint.get("head")
                or self._mac("log-edge", tail) != checkpoint.get("edge")
                or ("prefix" in checkpoint
                    and self._mac("log-prefix", prefix.digest()) != checkpoint["prefix"])):
            return self._logical(raw)  # other bytes than were read: replaced, then grown again
        self.appended, self.start, self._head, self._tail = True, offset, head, tail
        self._prefix = prefix
        return stream

    def _read(self, stream: BinaryIO, n: int, disk_size: int, done: int) -> bytes:
        try:
            block = stream.read(n)
        except (OSError, EOFError, zlib.error) as exc:
            if self.compressed:
                raise ScanError("log_archive_unreadable") from exc
            raise AssetReadError("read_failed") from exc
        if self.compressed and done + len(block) > max(1, disk_size) * MAX_RATIO:
            raise ScanError("log_ratio_limit")  # web K4's limit, as a ZIP member's
        return block

    def _windows(self, stream: BinaryIO, disk_size: int) -> Iterator[bytes]:
        """Whole lines, about PART_BYTES at a time; a line longer than that whole, up to one
        read's limit. A plain log's last line without a newline is left (pending); a gzip
        archive is final, so its last line is read."""
        buffer, done = b"", self.start
        while True:
            block = self._read(stream, BLOCK, disk_size, done)
            if not block:
                break
            done += len(block)
            buffer += block
            while len(buffer) >= PART_BYTES:
                cut = buffer.rfind(b"\n", 0, PART_BYTES) + 1 or buffer.find(b"\n", PART_BYTES) + 1
                if not cut and len(buffer) <= core.MAX_BYTES:
                    break  # one long line: read on to its end
                if not cut or cut > core.MAX_BYTES:
                    raise ScanError("log_record_too_long")  # past one read's limit, never cut
                yield buffer[:cut]
                buffer = buffer[cut:]
        cut = len(buffer) if self.compressed else buffer.rfind(b"\n") + 1
        if len(buffer[:cut]) > core.MAX_BYTES:
            raise ScanError("log_record_too_long")
        if cut:
            yield buffer[:cut]
        self.pending = len(buffer) - cut

    def _documents(self, data: bytes) -> list[Document]:
        if not data.strip():
            return []  # blank lines: read, nothing to look at
        return list(core.extract_documents(data, self.ref.filename, ocr=False))

    def _extra(self, identity: str, offset: int, size: int, read: int,
               lines: int) -> dict[str, Any]:
        extra: dict[str, Any] = {"log_bytes_read": read, "log_lines_read": lines}
        if self.connector.mac is not None:  # a run's read (the review export keeps none)
            extra["log"] = {"identity": identity, "offset": offset, "disk_size": size,
                            "key_id": self.connector.key_id,
                            "head": self._mac("log-head", self._head),
                            "edge": self._mac("log-edge", self._tail),
                            "prefix": self._mac("log-prefix", self._prefix.copy().digest())}
        return extra

    def __iter__(self) -> Iterator[Part]:
        with self.connector.open(self.ref) as raw:
            stat = os.fstat(raw.fileno())
            identity = f"{stat.st_dev}:{stat.st_ino}"
            stream = self._resume(raw, identity, stat.st_size)
            offset, number = self.start, 0
            documents: list[Document] = []
            read = lines = 0
            for window in self._windows(stream, stat.st_size):
                documents += self._documents(window)
                read += len(window)
                lines += window.count(b"\n")
                if len(self._head) < EDGE:
                    self._head += window[:EDGE - len(self._head)]
                self._tail = (self._tail + window[-EDGE:])[-EDGE:]
                self._prefix.update(window)
                if read >= PART_BYTES:
                    number += 1
                    offset += read
                    yield Part(number, documents,
                               self._extra(identity, offset, stat.st_size, read, lines), False)
                    documents, read, lines = [], 0, 0
            number += 1
            offset += read
            yield Part(number, documents,
                       self._extra(identity, offset, stat.st_size, read, lines), True)
