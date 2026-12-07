"""A document's own creation date, for the `doc_created` retention clock (TODOS: doc_created
retention clock; gap W5, A5): a PDF's /CreationDate, or the dcterms:created core property of a
DOCX or XLSX file.

Untrusted metadata: whoever wrote the file chose the date. A date that cannot be read, or is
missing, is None (the rule reports clock_unavailable); this module never raises on a bad file,
because extraction refuses that file on its own. Only the date leaves this module.
"""

import io
import re
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from typing import IO

CORE_PART = "docProps/core.xml"
MAX_CORE_BYTES = 64 * 1024  # core.xml is a few hundred bytes; a bigger one is not read
_CREATED = "{http://purl.org/dc/terms/}created"
# D:YYYY[MM[DD[HH[mm[SS]]]]][Z|+HH'mm'|-HH'mm'] (PDF 1.7, 7.9.4); the apostrophes are optional.
_PDF_DATE = re.compile(
    r"^D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?"
    r"(?:(Z)|([+-])(\d{2})'?(\d{2})?'?)?\s*$"
)


def pdf_date_ms(value: str) -> int | None:
    match = _PDF_DATE.match(value.strip())
    if match is None:
        return None
    year, month, day, hour, minute, second, zulu, sign, off_h, off_m = match.groups()
    try:
        offset = timedelta(0)
        if sign:
            offset = timedelta(hours=int(off_h), minutes=int(off_m or 0))
            offset = -offset if sign == "-" else offset
        moment = datetime(int(year), int(month or 1), int(day or 1), int(hour or 0),
                          int(minute or 0), int(second or 0), tzinfo=timezone(offset))
    except ValueError:
        return None
    return int(moment.timestamp() * 1000)


def iso_date_ms(value: str) -> int | None:
    try:
        moment = datetime.fromisoformat(value.strip())  # takes a trailing Z (Python 3.11+)
    except ValueError:
        return None
    moment = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return int(moment.timestamp() * 1000)


def _pdf_created(data: IO[bytes]) -> int | None:
    from pypdf import PdfReader

    reader = PdfReader(data)
    info = reader.trailer.get("/Info")
    value = info.get_object().get("/CreationDate") if info is not None else None
    return pdf_date_ms(str(value)) if value is not None else None


def _ooxml_created(data: IO[bytes]) -> int | None:
    from defusedxml import ElementTree

    with zipfile.ZipFile(data) as archive:
        try:
            entry = archive.getinfo(CORE_PART)
        except KeyError:
            return None
        if entry.file_size > MAX_CORE_BYTES or entry.flag_bits & 1:
            return None
        root = ElementTree.fromstring(archive.read(entry))
    created = root.find(_CREATED)
    return iso_date_ms(created.text) if created is not None and created.text else None


READERS = {".pdf": _pdf_created, ".docx": _ooxml_created, ".xlsx": _ooxml_created}


def created_ms(data: bytes | IO[bytes], filename: str) -> int | None:
    """The creation date the file records, as epoch ms, or None. data: the file's bytes, or
    (gap T137) a seekable file, as a file read in parts has it (a local file, the encrypted
    spool); it is left at its start for the extractor."""
    reader = READERS.get("." + filename.rsplit(".", 1)[-1].lower() if "." in filename else "")
    if reader is None:
        return None
    handle = io.BytesIO(data) if isinstance(data, bytes) else data
    try:
        return reader(handle)
    except Exception:  # untrusted metadata: unreadable is "no clock", the scan decides the rest
        return None
    finally:
        if handle is not data:
            handle.close()
        else:
            handle.seek(0)
