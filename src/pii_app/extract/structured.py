"""Semi-structured formats: JSON, JSONL, YAML, XML and email (.eml).

Each object (or element) with scalar fields becomes one segment of
"key: value" lines, like a table row, so labels sit next to their values. Every
line gets a field span named by its path pattern with list indexes replaced by
"*" (customers/*/email), so a finding's location never contains a row number.

Keys can themselves be personal data ({"alex@example.com": 3}). A key that is
not a plain identifier is written into the text without a label span (so it is
detected like any value) and appears in paths only as "{key}". No raw key text
reaches anchors, field names or stored locations.

Node counts are capped (YAML aliases can expand a small file into a huge
graph); exceeding the cap fails explicitly.
"""

import email
import email.policy
import json
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import Any

MAX_NODES = 200_000
_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_. -]{0,63}$")


class StructureError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def key_name(key: object) -> str:
    """Path-safe name for a key: itself when it is a plain identifier without
    long digit runs, otherwise the placeholder {key}."""
    text = str(key)
    if _PLAIN_KEY.match(text) and not re.search(r"\d{4}", text) and "@" not in text:
        return text
    return "{key}"


def _scalar(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (str, int)):
        return str(value)
    return str(value)  # dates from YAML and similar


class _Builder:
    """Collect "key: value" lines for one object with label and field spans."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.label_spans: list[tuple[int, int]] = []
        self.field_spans: list[tuple[int, int, str]] = []
        self.position = 0
        self.targets: list[Any] = []

    def add(self, key: str | None, value: str, field: str, label: bool,
            target: Any = None) -> None:
        # target: where this line's text lives in the parsed document, for the
        # redaction writer (redact.redact_json); extraction ignores it.
        self.targets.append(target)
        prefix = f"{key}: " if key is not None else ""
        if prefix and label:
            self.label_spans.append((self.position, self.position + len(prefix)))
        line = prefix + value
        self.lines.append(line)
        self.field_spans.append((self.position, self.position + len(line), field))
        self.position += len(line) + 1

    def spec(self, path: str, structure: str) -> dict[str, Any] | None:
        if not self.lines:
            return None
        return {"text": "\n".join(self.lines), "path": path, "label_spans": self.label_spans,
                "field_spans": self.field_spans, "structure": structure,
                "targets": self.targets}


def _join(*parts: str) -> str:
    return "/".join(part for part in parts if part != "")


def tree_segments(root: Any, structure: str, anchor_prefix: str = "",
                  pattern_prefix: str = "") -> Iterator[dict[str, Any]]:
    """Yield segment specs for a parsed JSON/YAML value."""
    budget = [MAX_NODES]
    stack = [(root, anchor_prefix, pattern_prefix)]
    while stack:
        node, anchor, pattern = stack.pop()
        budget[0] -= 1
        if budget[0] < 0:
            raise StructureError("structured_node_limit")
        builder = _Builder()
        children = []

        if isinstance(node, dict):
            for key, value in node.items():
                name = key_name(key)
                plain = name != "{key}"
                field = _join(pattern, name)
                if isinstance(value, (dict, list)):
                    if isinstance(value, list) and all(
                        not isinstance(item, (dict, list)) for item in value
                    ):
                        for index, item in enumerate(value):
                            budget[0] -= 1
                            text = _scalar(item)
                            if text is not None:
                                builder.add(str(key), text, _join(field, "*"), plain,
                                            {"value": (value, index), "key": (node, key)})
                    else:
                        children.append((value, _join(anchor, name), field))
                    if not plain:  # detect the key itself
                        builder.add(None, str(key), field, False, {"key": (node, key)})
                    continue
                text = _scalar(value)
                if text is not None:
                    # A non-plain key gets no label span, so it is detected too.
                    builder.add(str(key), text, field, plain,
                                {"value": (node, key), "key": (node, key)})
                elif not plain:
                    builder.add(None, str(key), field, False, {"key": (node, key)})
        elif isinstance(node, list):
            for index, item in enumerate(node):
                if isinstance(item, (dict, list)):
                    children.append((item, _join(anchor, str(index)), _join(pattern, "*")))
                else:
                    budget[0] -= 1
                    text = _scalar(item)
                    if text is not None:
                        builder.add(None, text, _join(pattern, "*"), False,
                                    {"value": (node, index)})
        else:
            text = _scalar(node)
            if text is not None:
                builder.add(None, text, pattern or "value", False, {"value": (None, None)})

        spec = builder.spec(_join(structure, anchor) or structure, structure)
        if spec:
            yield spec
        stack.extend(reversed(children))


def json_segments(text: str) -> Iterator[dict[str, Any]]:
    try:
        value = json.loads(text)
    except RecursionError:
        raise StructureError("json_too_deep") from None
    except json.JSONDecodeError:
        raise StructureError("json_invalid") from None
    yield from tree_segments(value, "json")


def jsonl_records(text: str) -> Iterator[tuple[int, list[dict[str, Any]]]]:
    """Yield (line_number, segment specs) per record; blank lines are skipped."""
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            raise StructureError("jsonl_invalid_line") from None
        yield number, list(tree_segments(value, "jsonl", anchor_prefix=str(number),
                                         pattern_prefix="*"))


def yaml_segments(text: str) -> Iterator[dict[str, Any]]:
    import yaml

    try:
        documents = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        raise StructureError("yaml_invalid") from None
    for index, document in enumerate(documents):
        prefix = str(index) if len(documents) > 1 else ""
        yield from tree_segments(document, "yaml", anchor_prefix=prefix,
                                 pattern_prefix="*" if prefix else "")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else "node"


def xml_parse(data: bytes) -> Any:
    """Parse untrusted XML safely (no entities, no external references)."""
    from defusedxml import ElementTree
    from defusedxml.common import DefusedXmlException

    try:
        return ElementTree.fromstring(data)
    except DefusedXmlException:
        raise StructureError("xml_unsafe_construct") from None
    except ElementTree.ParseError:
        raise StructureError("xml_invalid") from None


def xml_segments(data: bytes) -> Iterator[dict[str, Any]]:
    yield from xml_walk(xml_parse(data))


def xml_walk(root: Any) -> Iterator[dict[str, Any]]:
    """Segment specs for a parsed XML tree. Every text node is scanned: element
    text, attribute values, and the text after a child in mixed content. Each
    line's target names the attribute or text node it came from (redact.py)."""
    budget = MAX_NODES
    stack = [(root, key_name(_local(root.tag)), key_name(_local(root.tag)))]
    while stack:
        element, anchor, pattern = stack.pop()
        builder = _Builder()
        for attr, value in element.attrib.items():
            name = key_name(_local(attr))
            builder.add("@" + _local(attr), value, _join(pattern, "@" + name), name != "{key}",
                        {"value": ("attr", element, attr)})
        if element.text and element.text.strip() and len(element):
            builder.add(None, element.text.strip(), pattern, False,
                        {"value": ("text", element, None)})
        counts: dict[str, int] = {}
        children = []
        for child in element:
            budget -= 1
            if budget < 0:
                raise StructureError("structured_node_limit")
            tag = _local(child.tag)
            name = key_name(tag)
            counts[name] = counts.get(name, 0) + 1
            field = _join(pattern, name)
            if len(child) or child.attrib:
                children.append((child, _join(anchor, f"{name}[{counts[name]}]"), field))
            elif child.text and child.text.strip():
                builder.add(tag, child.text.strip(), field, name != "{key}",
                            {"value": ("text", child, None)})
            if child.tail and child.tail.strip():  # mixed content: text after a child
                builder.add(None, child.tail.strip(), pattern, False,
                            {"value": ("tail", child, None)})
        # A leaf in the stack is the root or has attributes: its text is its own.
        if not len(element) and element.text and element.text.strip():
            builder.add(None, element.text.strip(), pattern, False,
                        {"value": ("text", element, None)})
        spec = builder.spec(_join("xml", anchor), "xml")
        if spec:
            yield spec
        stack.extend(reversed(children))


class _HtmlText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


EML_HEADERS = ("From", "To", "Cc", "Bcc", "Reply-To", "Subject", "Date")


def eml_message(data: bytes) -> Any:
    try:
        return email.message_from_bytes(data, policy=email.policy.default)
    except Exception:  # the email package raises many parse error types
        raise StructureError("eml_invalid") from None


def eml_walk(message: Any) -> Iterator[tuple[str, Any, Any]]:
    """The leaf parts of an email in order, as (kind, part, value): kind is
    "text" or "html" (value: the text that is scanned), "attachment" (value:
    (filename, bytes)) or "other" (not scanned: inline images and the like).
    Shared by extraction and the redaction writer so they see the same parts."""
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if filename or part.get_content_disposition() == "attachment":
            yield "attachment", part, (filename or "attachment", part.get_payload(decode=True) or b"")
            continue
        content_type = part.get_content_type()
        if content_type == "text/plain":
            yield "text", part, part.get_content()
        elif content_type == "text/html":
            parser = _HtmlText()
            parser.feed(part.get_content())
            yield "html", part, "".join(parser.parts)
        else:
            yield "other", part, None


def eml_header_lines(message: Any) -> list[tuple[str, str]]:
    """(header name, value) in the order the header segment lists them."""
    return [(name, str(value)) for name in EML_HEADERS for value in message.get_all(name, [])]


def eml_parts(data: bytes) -> tuple[Any, Any, Any]:
    """Parse an email. Returns (header spec, body texts, attachments) where
    attachments are (filename, bytes) pairs; nested messages are not expanded."""
    message = eml_message(data)
    builder = _Builder()
    for name, value in eml_header_lines(message):
        builder.add(name, value, name, True)
    header = builder.spec("eml/headers", "eml")
    bodies, attachments = [], []
    for kind, _part, value in eml_walk(message):
        if kind in ("text", "html"):
            bodies.append(value)
        elif kind == "attachment":
            attachments.append(value)
    return header, bodies, attachments


# --- Parquet, Avro, MSG (gap T19b) ---------------------------------------------------
# Each needs an optional library; without it the file fails with
# format_extra_missing, never as zero findings.


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return ""  # binary cells are not text; counted by the caller
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, default=str, ensure_ascii=False)
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


PARQUET_MAX_UNCOMPRESSED = 256 * 1024 * 1024  # footer's own figure, checked before decoding


def parquet_rows(data: bytes) -> tuple[Any, Any]:
    """(rows for table_segments, binary cells skipped). Nested values become JSON text."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise StructureError("format_extra_missing") from None
    import io

    from .core import MAX_CHARS

    try:
        parquet = pq.ParquetFile(io.BytesIO(data))
        meta = parquet.metadata
        # Sizes come from the footer, before anything is decoded: a small file
        # can describe millions of rows (dictionary and run-length encoding).
        if meta.num_rows * max(meta.num_columns, 1) > MAX_NODES * 5:
            raise StructureError("structured_node_limit")
        uncompressed = sum(meta.row_group(i).total_byte_size for i in range(meta.num_row_groups))
        if uncompressed > PARQUET_MAX_UNCOMPRESSED:
            raise StructureError("extracted_text_limit")  # refused before decompressing
        header = [str(name) for name in parquet.schema_arrow.names]
        binary, chars, rows = 0, 0, [header]
        for batch in parquet.iter_batches(batch_size=64):  # a bounded amount at a time
            for record in batch.to_pylist():
                row = []
                for name in header:
                    value = record.get(name)
                    binary += isinstance(value, (bytes, bytearray))
                    row.append(_cell(value))
                    chars += len(row[-1])
                if chars > MAX_CHARS * 2:
                    raise StructureError("extracted_text_limit")
                rows.append(row)
    except (pa.ArrowException, OSError, ValueError):
        raise StructureError("parquet_invalid") from None
    return rows, binary


AVRO_MAX_UNCOMPRESSED = PARQUET_MAX_UNCOMPRESSED
_AVRO_SYNC = 16
_AVRO_CODECS = ("null", "deflate", "bzip2", "xz")  # the standard library can bound these


def _avro_long(data: bytes, at: int) -> tuple[int, int]:
    """(value, next position) of an Avro zigzag varint."""
    shift = value = 0
    while True:
        if at >= len(data) or shift > 63:
            raise StructureError("avro_invalid")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return (value >> 1) ^ -(value & 1), at
        shift += 7


def _avro_bytes(data: bytes, at: int) -> tuple[bytes, int]:
    size, at = _avro_long(data, at)
    if size < 0 or at + size > len(data):
        raise StructureError("avro_invalid")
    return data[at:at + size], at + size


def _inflated_size(codec: str, block: bytes, limit: int) -> int:
    """Bytes a block decompresses to, counted in pieces and never held whole;
    stops once past `limit`."""
    import bz2
    import lzma
    import zlib

    chunk = 1 << 20
    if codec == "null":
        return len(block)
    total = 0
    try:
        if codec == "deflate":
            inflater = zlib.decompressobj(-15)
            pending = block
            while True:
                piece = inflater.decompress(pending, chunk)
                pending = inflater.unconsumed_tail
                total += len(piece)
                if total > limit or (not piece and not pending):
                    return total
        stream: bz2.BZ2Decompressor | lzma.LZMADecompressor = (
            bz2.BZ2Decompressor() if codec == "bzip2" else lzma.LZMADecompressor())
        pending = block
        while not stream.eof:
            total += len(stream.decompress(pending, chunk))  # later calls drain its buffer
            pending = b""
            if total > limit or stream.needs_input:
                return total
        return total
    except (zlib.error, OSError, lzma.LZMAError, EOFError, ValueError):
        raise StructureError("avro_invalid") from None


def _avro_preflight(data: bytes) -> None:
    """Refuse an Avro file before fastavro reads it, when its blocks would
    decompress to more than AVRO_MAX_UNCOMPRESSED: fastavro inflates a whole
    block before yielding its first record, so a small file with one huge block
    would otherwise be held in memory (scheduled runs extract in-process)."""
    if not data.startswith(b"Obj\x01"):
        raise StructureError("avro_invalid")
    at, meta = 4, {}
    while True:  # the header's metadata map
        count, at = _avro_long(data, at)
        if count == 0:
            break
        if count < 0:
            count = -count
            _byte_size, at = _avro_long(data, at)
        for _ in range(count):
            key, at = _avro_bytes(data, at)
            value, at = _avro_bytes(data, at)
            meta[key] = value
    codec = meta.get(b"avro.codec", b"null").decode("ascii", "replace")
    if codec not in _AVRO_CODECS:
        raise StructureError("avro_codec_not_supported")
    at += _AVRO_SYNC
    total = 0
    while at < len(data):
        _records, at = _avro_long(data, at)
        block, at = _avro_bytes(data, at)
        at += _AVRO_SYNC
        total += _inflated_size(codec, block, AVRO_MAX_UNCOMPRESSED - total)
        if total > AVRO_MAX_UNCOMPRESSED:
            raise StructureError("extracted_text_limit")  # refused before fastavro inflates it


def avro_records(data: bytes) -> list[Any]:
    """The records of an Avro object container file."""
    try:
        import fastavro
    except ImportError:
        raise StructureError("format_extra_missing") from None
    import io

    from .core import MAX_CHARS

    _avro_preflight(data)
    records: list[Any] = []
    chars = 0
    try:
        for record in fastavro.reader(io.BytesIO(data)):  # one record at a time
            chars += len(json.dumps(record, default=str))
            if len(records) >= MAX_NODES or chars > MAX_CHARS * 2:
                raise StructureError("extracted_text_limit")
            records.append(record)
    except StructureError:
        raise
    except Exception:  # fastavro raises many types for a damaged file
        raise StructureError("avro_invalid") from None
    return records


# Outlook .msg properties (MS-OXMSG): stream "__substg1.0_<id><type>".
_MSG_HEADERS = (("From", "0C1F"), ("From", "0C1A"), ("To", "0E04"), ("Cc", "0E03"),
                ("Bcc", "0E02"), ("Subject", "0037"))


def _msg_text(ole: Any, prefix: str, prop: str) -> str | None:
    for kind, codec in (("001F", "utf-16-le"), ("001E", "cp1252")):
        path = f"{prefix}__substg1.0_{prop}{kind}"
        if ole.exists(path):
            return str(ole.openstream(path).read().decode(codec, errors="replace").rstrip("\x00"))
    return None


def msg_parts(data: bytes) -> tuple[Any, Any, Any, Any]:
    """Parse an Outlook .msg. Returns (header spec, body texts, attachments,
    skip codes): like eml_parts, plus parts that exist but were not read (a
    body only in compressed RTF). Embedded messages are not expanded."""
    try:
        import olefile
    except ImportError:
        raise StructureError("format_extra_missing") from None
    if not olefile.isOleFile(data):
        raise StructureError("msg_invalid")
    try:
        ole = olefile.OleFileIO(data)
    except Exception:
        raise StructureError("msg_invalid") from None
    try:
        builder = _Builder()
        seen = set()
        for name, prop in _MSG_HEADERS:
            value = _msg_text(ole, "", prop)
            if value and (name, value) not in seen:
                seen.add((name, value))
                builder.add(name, value, name, True)
        for entry in sorted({e[0] for e in ole.listdir(streams=False, storages=True)
                             if e[0].startswith("__recip_version1.0_")}):
            for prop in ("39FE", "3003"):  # SMTP address, email address
                value = _msg_text(ole, f"{entry}/", prop)
                if value and ("Recipient", value) not in seen:
                    seen.add(("Recipient", value))
                    builder.add("Recipient", value, "Recipient", True)
        header = builder.spec("msg/headers", "msg")

        bodies, skipped = [], []
        body = _msg_text(ole, "", "1000")
        if body:
            bodies.append(body)
        elif ole.exists("__substg1.0_10130102"):  # HTML body, bytes
            parser = _HtmlText()
            parser.feed(ole.openstream("__substg1.0_10130102").read().decode("utf-8", "replace"))
            bodies.append("".join(parser.parts))
        elif ole.exists("__substg1.0_10090102"):
            skipped.append("msg_rtf_body_not_scanned")  # compressed RTF only: not read

        attachments = []
        for entry in sorted({e[0] for e in ole.listdir(streams=False, storages=True)
                             if e[0].startswith("__attach_version1.0_")}):
            name = (_msg_text(ole, f"{entry}/", "3707") or _msg_text(ole, f"{entry}/", "3704")
                    or "attachment")
            path = f"{entry}/__substg1.0_37010102"
            payload = ole.openstream(path).read() if ole.exists(path) else b""
            attachments.append((name, payload))
        return header, bodies, attachments, skipped
    finally:
        ole.close()
