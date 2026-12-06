"""A large file read in parts (gap T116; the scale plan's S6, infra T5, R8, R9, R39).

A file over MAX_BYTES of a type the streaming extractor takes (extract_stream: TXT, MD, LOG,
JSONL, CSV, XLSX, PDF, and a ZIP's members) is read instead of refused, up to STREAM_MAX_BYTES:
a local file in place, a remote one through the encrypted spool (extract/spool.py) fed by the
connector's stream(ref). Its documents are committed a part at a time (jobs._scan_parts, gap
T115), at most about PART_CHARS characters of text a part, so neither the file's text nor its
findings are ever held whole. Other types, and larger files, still fail with file_size_limit.
"""

import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..connectors.base import AssetRef, Part, Parts
from ..extract import core
from ..extract.properties import READERS as CREATED_READERS
from ..extract.properties import created_ms
from ..extract.spool import spooled
from ..schema import Document
from ..settings import Settings

PART_CHARS = 1_000_000  # a part's text: about a tenth of one read's 10 MiB, as PART_BYTES


def streams(connector: Any, ref: AssetRef) -> bool:
    """Whether a run reads this file in parts: past one read's limit, of a streamed type, from a
    connector that opens its files in place (fs) or streams them (S3, SFTP)."""
    return (int(ref.metadata.get("size_bytes") or 0) > core.MAX_BYTES
            and Path(ref.filename).suffix.lower() in core.STREAMED | {".zip"}
            and (hasattr(connector, "open") or hasattr(connector, "stream")))


class FileParts(Parts):
    """gap T116: one large file's documents, a part at a time. A remote file is downloaded once
    into the spool, so its parts are one version of it (a snapshot); a local file is read as it
    is while the parts go."""
    refused = "file_size_limit"

    def __init__(self, connector: Any, ref: AssetRef, settings: Settings, ocr_engine: Any):
        self.connector, self.ref, self.settings, self.ocr_engine = connector, ref, settings, ocr_engine
        self.size = int(ref.metadata["size_bytes"])
        self.local = hasattr(connector, "open")
        self.snapshot = not self.local
        self.records_created = Path(ref.filename).suffix.lower() in CREATED_READERS
        self.created: int | None = None

    @property
    def expected(self) -> int:
        return max(1, math.ceil(self.size / PART_CHARS))  # an estimate: about a character a byte

    def coverage(self) -> str:
        return "full"

    def metadata(self) -> dict[str, Any]:
        # gap T137: the date a PDF or XLSX records, for the doc_created clock, as one read keeps it
        return {"read_streamed": True, **({"created_ms": self.created} if self.records_created
                                          else {})}

    def created_ms(self) -> int | None:
        """gap T137: only the date the file records (an unchanged file read before it was kept):
        the file opened as a read opens it, its text never extracted."""
        with self._opened() as (handle, _size):
            return created_ms(handle, self.ref.filename)

    @contextmanager
    def _opened(self) -> Iterator[tuple[Any, int]]:
        if self.local:
            with self.connector.open(self.ref) as handle:
                yield handle, os.fstat(handle.fileno()).st_size
        else:
            with spooled(self.connector.stream(self.ref), self.size,
                         core.STREAM_MAX_BYTES) as reader:
                yield reader, self.size

    def __iter__(self) -> Iterator[Part]:
        settings = self.settings
        with self._opened() as (handle, size):
            if self.records_created:  # gap T137: before the text; the handle is left at its start
                self.created = created_ms(handle, self.ref.filename)
            batch: list[Document] = []
            chars = number = 0
            for document in core.extract_stream(
                    handle, self.ref.filename, size, ocr=settings.ocr,
                    force_pdf_ocr=settings.force_pdf_ocr, ocr_lang=settings.ocr_lang,
                    ocr_engine=self.ocr_engine):
                if batch and chars >= PART_CHARS:  # a next document exists: this part is not last
                    number += 1
                    yield Part(number, batch, {}, False)
                    batch, chars = [], 0
                batch.append(document)
                chars += sum(len(segment.text) for segment in document.segments)
            # The extractor ended without an error (a file with no text raises): the last part.
            yield Part(number + 1, batch, {}, True)
