"""Mainframe record files described by a COBOL copybook (gap T19d).

Supported: levels 01-49 with group items, PIC X / A / 9 with S and V, repeat
counts (X(10)), USAGE DISPLAY (with an overpunched trailing sign), COMP-3
(packed decimal) and COMP / COMP-4 / BINARY, OCCURS n TIMES on fields and
groups, FILLER (skipped, not scanned), level 88 condition names (ignored).

REDEFINES (TODOS: mainframe files beyond one fixed layout): several layouts of the
same bytes, as files with several record types use them. The copybook does not say
which layout a record uses, so every layout is decoded: a layout whose fields do not
decode (packed digits read as text are fine; text read as packed digits is not) is
left out for that record, and a record where no layout decodes fails the file as
before. A redefining item follows the item it redefines (or another redefinition of
it) at the same level, is no larger than it, and neither has OCCURS.

OCCURS m TO n TIMES DEPENDING ON counter: one such table per record, the last item
of the record (nothing after it), with a counter that is a whole-number field before
it, outside any OCCURS or REDEFINES. Only with variable records (rdw, bdw): a fixed
file stores n occurrences whatever the counter says, and the ones past it would go
unscanned. A counter outside m..n fails the file with occurs_depending_out_of_range;
a record whose length is not what its counter makes it fails with
record_length_mismatch.

Refused, never guessed: SIGN SEPARATE or LEADING, SYNC/SYNCHRONIZED, level 66
(RENAMES), PIC P scaling, COMP-1/COMP-2 floating point, several 01 records.

Record formats (a job's copybook rule, `record_format`):
- fixed: records back to back. A file whose length is not a whole number of
  records fails with record_length_mismatch.
- rdw (RECFM=V, transferred in binary with the descriptors): each record starts
  with a 4-byte record descriptor word, a big-endian length that counts the
  descriptor, then two zero bytes.
- bdw (RECFM=VB): blocks, each starting with a 4-byte block descriptor word (the
  same shape) and holding whole records with their RDWs.
A variable record's data must be exactly the copybook's length (a short record
is not padded, a long one not cut): record_length_mismatch. A descriptor that is
malformed, runs past the end of its file or block, marks a spanned segment
(RECFM=VS/VBS) or is an extended BDW fails with record_descriptor_invalid.

Each record becomes one segment of "FIELD-NAME: value" lines. Every line's
field span is the field's path with OCCURS indexes replaced by "*"
(cobol/PHONES/*/PHONE-NO), so a finding's location never names a record or
occurrence number. A field whose bytes cannot be decoded (a bad packed digit)
fails the whole file with copybook_fields_undecodable: a wrong code page or
layout looks the same, and a partly decoded file must not pass as scanned.
Files are read record by record (Layout.stream), so a file may be as large as the
streamed types' limit (STREAM_MAX_BYTES); a larger one fails with file_size_limit.
"""

import io
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from .core import _batched
from .structured import _Builder

if TYPE_CHECKING:
    from ..schema import Document

EBCDIC = {"cp037", "cp500", "cp1140", "cp273", "cp1047"}
ENCODINGS = EBCDIC | {"ascii", "latin-1"}
MAX_RECORD_BYTES = 32_760
RECORD_FORMATS = ("fixed", "rdw", "bdw")


class CopybookError(Exception):
    """A copybook this module will not decode. Codes only."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class Item:
    level: int
    name: str
    pic: str | None = None
    usage: str = "display"
    occurs: int = 1  # the most occurrences, for OCCURS m TO n
    children: list["Item"] = field(default_factory=list)
    occurs_min: int = 1
    depending_on: str | None = None  # the counter's name, upper case
    redefines: str | None = None
    views: list["Item"] = field(default_factory=list)  # the items that REDEFINE this one
    counter: bool = False  # the field an OCCURS DEPENDING ON table is counted by
    # From the picture: kind "x" or "9", digits, decimals, signed, byte size
    kind: str = ""
    digits: int = 0
    decimals: int = 0
    signed: bool = False
    size: int = 0


_REFUSED = (("SEPARATE", "copybook_sign_separate_not_supported"),
            ("LEADING", "copybook_sign_separate_not_supported"),
            ("COMP-1", "copybook_float_not_supported"),
            ("COMP-2", "copybook_float_not_supported"),
            ("COMPUTATIONAL-1", "copybook_float_not_supported"),
            ("COMPUTATIONAL-2", "copybook_float_not_supported"),
            ("SYNC", "copybook_sync_not_supported"),  # slack bytes would shift every field
            ("SYNCHRONIZED", "copybook_sync_not_supported"))


def _statements(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if len(line) > 6 and (line[:6].strip() == "" or line[:6].isdigit()):
            line = line[6:72]  # fixed format: sequence area, then columns 7-72
        if line[:1] in ("*", "/"):
            continue  # comment
        lines.append(line)
    return [s.strip() for s in " ".join(lines).split(". ") if s.strip()]


_NUMBER_TAKERS = {"OCCURS", "VALUE", "VALUES", "THRU", "THROUGH", "TO", "IS", "ARE", "PIC",
                  "PICTURE", "TIMES"}


def _stray_level(upper: list[str]) -> bool:
    """A level number after the first word, where no clause takes a number: the
    next entry's start, merged in because a period was missing."""
    for index in range(2, len(upper)):
        word = upper[index]
        if re.fullmatch(r"0?[1-9]|[1-4][0-9]|66|77|88", word) and \
                upper[index - 1] not in _NUMBER_TAKERS and not upper[index - 1].startswith("PIC"):
            return True
    return False


def _picture(item: Item) -> None:
    if item.pic is None:  # _resolve calls this only for an item with a picture
        raise CopybookError("copybook_invalid")
    pic = item.pic.upper()
    expanded = re.sub(r"([XA9])\((\d+)\)", lambda m: m.group(1) * int(m.group(2)), pic)
    if "P" in expanded or not re.fullmatch(r"S?[XA9V]+", expanded):
        raise CopybookError("copybook_picture_not_supported")
    item.signed = expanded.startswith("S")
    body = expanded.lstrip("S")
    if set(body) <= {"X", "A"}:
        item.kind, item.size = "x", len(body)
        if item.usage != "display":
            raise CopybookError("copybook_picture_not_supported")
        return
    if set(body) - {"9", "V"} or body.count("V") > 1:
        raise CopybookError("copybook_picture_not_supported")
    item.kind = "9"
    whole, _, frac = body.partition("V")
    item.digits, item.decimals = len(whole) + len(frac), len(frac)
    if item.usage == "comp-3":
        item.size = item.digits // 2 + 1
    elif item.usage == "binary":
        item.size = 2 if item.digits <= 4 else 4 if item.digits <= 9 else 8
    else:
        item.size = item.digits


def parse_copybook(text: str) -> Item:
    """The record layout as a tree under one level-01 item."""
    root: Item | None = None
    stack: list[Item] = []
    for statement in _statements(text + " "):
        words = statement.rstrip(".").split()
        if not words or not words[0].isdigit():
            raise CopybookError("copybook_invalid")
        level = int(words[0])
        if level == 88:
            continue
        if level == 66:
            raise CopybookError("copybook_renames_not_supported")
        upper = [w.upper() for w in words]
        if sum(upper.count(w) for w in ("PIC", "PICTURE")) > 1 or _stray_level(upper):
            raise CopybookError("copybook_invalid")  # two entries without a period between
        for keyword, code in _REFUSED:
            if keyword in upper:
                raise CopybookError(code)
        name = words[1] if len(words) > 1 else "FILLER"
        item = Item(level=level, name=name)
        for index, word in enumerate(upper):
            if word in ("PIC", "PICTURE") and index + 1 < len(words):
                nxt = index + 2 if upper[index + 1] == "IS" else index + 1
                item.pic = words[nxt]
            elif word in ("COMP-3", "COMPUTATIONAL-3", "PACKED-DECIMAL"):
                item.usage = "comp-3"
            elif word in ("COMP", "COMP-4", "COMPUTATIONAL", "COMPUTATIONAL-4", "BINARY",
                          "COMP-5", "COMPUTATIONAL-5"):
                item.usage = "binary"
            elif word == "OCCURS" and index + 1 < len(words):
                if not words[index + 1].isdigit():
                    raise CopybookError("copybook_invalid")
                item.occurs = int(words[index + 1])
                if index + 3 < len(words) and upper[index + 2] == "TO":
                    if not words[index + 3].isdigit():
                        raise CopybookError("copybook_invalid")
                    item.occurs_min, item.occurs = item.occurs, int(words[index + 3])
            elif word == "DEPENDING":
                at = index + 2 if index + 1 < len(words) and upper[index + 1] == "ON" else index + 1
                if at >= len(words):
                    raise CopybookError("copybook_occurs_depending_invalid")
                item.depending_on = upper[at]
            elif word == "REDEFINES" and index + 1 < len(words):
                item.redefines = upper[index + 1]
        if (item.depending_on is not None) != ("TO" in upper):
            raise CopybookError("copybook_occurs_depending_invalid")  # m TO n with a counter
        if level == 1:
            if root is not None:
                raise CopybookError("copybook_one_record_only")
            if item.redefines or item.depending_on:
                raise CopybookError("copybook_invalid")
            root, stack = item, [item]
            continue
        if root is None or not 2 <= level <= 49:
            raise CopybookError("copybook_invalid")
        while stack and stack[-1].level >= level:
            stack.pop()
        if not stack:
            raise CopybookError("copybook_invalid")
        siblings = stack[-1].children
        if item.redefines:
            # It must follow the item it redefines (or another redefinition of it).
            if not siblings or siblings[-1].name.upper() != item.redefines \
                    or siblings[-1].level != level:
                raise CopybookError("copybook_redefines_invalid")
            siblings[-1].views.append(item)
        else:
            siblings.append(item)
        stack.append(item)
    if root is None or not root.children:
        raise CopybookError("copybook_invalid")  # an 01 with no fields decodes to nothing
    _resolve(root)
    _check_depending(root)
    if not 0 < record_length(root) <= MAX_RECORD_BYTES:
        raise CopybookError("copybook_record_length_invalid")
    return root


def _resolve(item: Item) -> None:
    if item.children:
        if item.pic:
            raise CopybookError("copybook_invalid")
        for child in item.children:
            _resolve(child)
    elif item.pic:
        _picture(item)
    else:
        raise CopybookError("copybook_invalid")
    for view in item.views:
        _resolve(view)
        if item.occurs != 1 or view.occurs != 1 or _has_depending(view) or _has_depending(item) \
                or record_length(view) > record_length(item):
            raise CopybookError("copybook_redefines_invalid")


def _has_depending(item: Item) -> bool:
    return item.depending_on is not None or any(
        _has_depending(child) for child in [*item.children, *item.views])


def _check_depending(root: Item) -> None:
    """At most one OCCURS DEPENDING ON table: the record's last item, outside any OCCURS,
    counted by an earlier whole-number field outside any OCCURS or REDEFINES."""
    if not _has_depending(root):
        return
    if _count_depending(root) != 1:
        raise CopybookError("copybook_occurs_depending_invalid")
    item = root
    while not item.children[-1].depending_on:  # down the last items to the table
        item = item.children[-1]
        if not item.children or item.occurs != 1 or item.views:
            raise CopybookError("copybook_occurs_depending_invalid")  # not the last item
    table = item.children[-1]
    counters: dict[str, list[Item]] = {}
    _counters(root, counters)
    found = counters.get(table.depending_on or "", [])
    if len(found) != 1 or found[0].kind != "9" or found[0].decimals \
            or not 0 <= table.occurs_min <= table.occurs or table.occurs < 1:
        raise CopybookError("copybook_occurs_depending_invalid")
    found[0].counter = True


def _counters(item: Item, found: dict[str, list[Item]]) -> None:
    if item.occurs != 1 or item.views or item.depending_on:
        return
    if item.children:
        for child in item.children:
            _counters(child, found)
    elif item.name.upper() != "FILLER":
        found.setdefault(item.name.upper(), []).append(item)


def _count_depending(item: Item) -> int:
    return (item.depending_on is not None) + sum(
        _count_depending(child) for child in [*item.children, *item.views])


def record_length(item: Item) -> int:
    one = sum(record_length(c) for c in item.children) if item.children else item.size
    return one * item.occurs


# --- decoding ----------------------------------------------------------------------


class _Undecodable(Exception):
    pass


_ASCII_OVERPUNCH = {**{c: (str(i), 1) for i, c in enumerate("{ABCDEFGHI")},
                    **{c: (str(i), -1) for i, c in enumerate("}JKLMNOPQR")}}


def _number(text_digits: str, sign: int, decimals: int, trim: bool = False) -> str:
    """Digits as text. Unsigned whole numbers keep their leading zeros (often
    identifiers); signed or decimal amounts (trim) lose them."""
    # ASCII digits only: str.isdigit() also takes superscripts (Latin-1 "²"), which int()
    # refuses with a ValueError no caller expects (/review of PR #8).
    if not (text_digits.isascii() and text_digits.isdigit()):
        raise _Undecodable()
    if trim:
        text_digits = text_digits.lstrip("0") or "0"
    if decimals:
        text_digits = text_digits.rjust(decimals + 1, "0")
        text_digits = f"{text_digits[:-decimals]}.{text_digits[-decimals:]}"
    return ("-" if sign < 0 else "") + text_digits


def decode_field(item: Item, raw: bytes, encoding: str) -> str:
    if item.kind == "x":
        return raw.decode(encoding, errors="replace").rstrip(" \x00")
    if item.usage == "comp-3":
        nibbles = [n for byte in raw for n in (byte >> 4, byte & 0x0F)]
        sign = -1 if nibbles[-1] == 0x0D else 1
        if nibbles[-1] not in (0x0C, 0x0D, 0x0F) or any(n > 9 for n in nibbles[:-1]):
            raise _Undecodable()
        digits = "".join(str(n) for n in nibbles[:-1])[-item.digits:]
        return _number(digits, sign, item.decimals, item.signed or bool(item.decimals))
    if item.usage == "binary":
        value = int.from_bytes(raw, "big", signed=item.signed)
        return _number(str(abs(value)), -1 if value < 0 else 1, item.decimals,
                       item.signed or bool(item.decimals))
    if encoding in EBCDIC:  # zoned decimal: digits in low nibbles, sign in the last zone
        if any((b >> 4) not in (0x0C, 0x0D, 0x0F) or (b & 0x0F) > 9 for b in raw):
            raise _Undecodable()
        sign = -1 if (raw[-1] >> 4) == 0x0D else 1
        return _number("".join(str(b & 0x0F) for b in raw), sign, item.decimals,
                       item.signed or bool(item.decimals))
    text = raw.decode("latin-1")
    sign = 1
    if item.signed and text[-1:] in _ASCII_OVERPUNCH:
        last, sign = _ASCII_OVERPUNCH[text[-1]]
        text = text[:-1] + last
    return _number(text.strip() or "0", sign, item.decimals, item.signed or bool(item.decimals))


@dataclass
class Layout:
    root: Item
    encoding: str = "cp037"
    fingerprint: str = ""  # copybook text, encoding and format: a change forces a rescan
    record_format: str = "fixed"
    # A REDEFINES item's length, by item: computed once, not once per record.
    _lengths: dict[int, int] = field(default_factory=dict, repr=False, compare=False)

    @property
    def record_length(self) -> int:
        """The record's length; with OCCURS DEPENDING ON, its longest."""
        return record_length(self.root)

    @property
    def variable(self) -> bool:
        return _has_depending(self.root)

    def _walk(self, item: Item, record: bytes, offset: int, path: str, out: list[tuple[str, str, str]],
              counts: dict[str, int], counters: dict[str, int]) -> int:
        if item.views:  # REDEFINES: every layout of these bytes that decodes is scanned
            decoded = False
            for view in (item, *item.views):
                lines: list[tuple[str, str, str]] = []
                local = {"undecodable": 0}
                self._occurrence(view, record, offset, path, False, lines, local, counters)
                if not local["undecodable"]:
                    out.extend(lines)
                    decoded = True
            if not decoded:
                counts["undecodable"] += 1
            if id(item) not in self._lengths:
                self._lengths[id(item)] = record_length(item)
            return offset + self._lengths[id(item)]
        occurs = item.occurs
        if item.depending_on:
            counted = counters.get(item.depending_on)
            if counted is None:  # the counter did not decode: counted already
                return len(record)
            occurs = counted
            if not item.occurs_min <= occurs <= item.occurs:
                from ..schema import ScanError

                raise ScanError("occurs_depending_out_of_range")
        repeated = item.occurs > 1 or item.depending_on is not None
        for _ in range(occurs):
            offset = self._occurrence(item, record, offset, path, repeated, out, counts, counters)
        return offset

    def _occurrence(self, item: Item, record: bytes, offset: int, path: str, repeated: bool,
                    out: list[tuple[str, str, str]], counts: dict[str, int],
                    counters: dict[str, int]) -> int:
        here = f"{path}/{item.name}" if path else item.name
        if repeated:
            here += "/*"
        if item.children:
            for child in item.children:
                offset = self._walk(child, record, offset, here, out, counts, counters)
            return offset
        if offset + item.size > len(record):
            from ..schema import ScanError

            raise ScanError("record_length_mismatch")  # shorter than its counter makes it
        raw = record[offset:offset + item.size]
        offset += item.size
        if item.name.upper() == "FILLER":
            return offset
        try:
            value = decode_field(item, raw, self.encoding)
        except _Undecodable:
            counts["undecodable"] += 1
            return offset
        if item.counter:
            counters[item.name.upper()] = int(value)
        if value:
            out.append((item.name, value, here))
        return offset

    def documents(self, data: bytes) -> "list[Document]":
        """The documents of a file held in memory, up to the extraction size limit."""
        from ..schema import ScanError
        from .core import MAX_BYTES

        if len(data) > MAX_BYTES:  # the reader stops one byte past the limit
            raise ScanError("file_size_limit")
        # Every record is cut out before any is decoded: a bad descriptor is reported as one.
        return list(_batched(self._specs(self._records(data)), "cobol", []))

    def stream(self, handle: BinaryIO) -> "Iterator[Document]":
        """The documents of a file read from a binary file object; closes the handle. Up to
        MAX_BYTES this is documents() on the whole file (unchanged output); a larger file,
        up to STREAM_MAX_BYTES, is read record by record in batches, so a bad descriptor
        late in it may be reported after an undecodable field before it."""
        from ..schema import ScanError
        from .core import MAX_BYTES, STREAM_MAX_BYTES

        with handle:
            handle.seek(0, io.SEEK_END)
            size = handle.tell()
            handle.seek(0)
            if size > STREAM_MAX_BYTES:
                raise ScanError("file_size_limit")
            # Never past the size measured here, though the file grows while it is read
            # (/review of PR #8): the limit holds for what is read, not only for what was seen.
            if size <= MAX_BYTES:
                yield from self.documents(handle.read(size))
                return
            yield from _batched(self._specs(self._iter_records(_Limited(handle, size))),
                                "cobol", [])

    def _specs(self, records: Iterable[bytes]) -> Iterator[dict[str, Any]]:
        from ..schema import ScanError

        for number, record in enumerate(records):
            counts = {"undecodable": 0}
            counters: dict[str, int] = {}
            lines: list[tuple[str, str, str]] = []
            offset = 0  # the 01 item names the record; paths start below it
            for child in self.root.children:
                offset = self._walk(child, record, offset, "", lines, counts, counters)
            if counts["undecodable"]:
                # Never a quiet gap: a wrong code page or layout looks exactly like this.
                raise ScanError("copybook_fields_undecodable")
            if offset != len(record):
                raise ScanError("record_length_mismatch")
            builder = _Builder()
            for name, value, here in lines:
                builder.add(name, value, here, True)  # the pipeline adds "cobol/"
            spec = builder.spec(f"cobol/record/{number + 1}", "cobol")
            if spec:
                yield spec

    def _records(self, data: bytes) -> list[bytes]:
        return list(self._iter_records(io.BytesIO(data)))

    def _iter_records(self, handle: Any) -> Iterator[bytes]:
        from ..schema import ScanError

        size, any_record, variable = self.record_length, False, self.variable  # once per file
        if self.record_format == "fixed":
            while chunk := handle.read(size):
                if len(chunk) != size:
                    raise ScanError("record_length_mismatch")
                any_record = True
                yield chunk
        else:
            pieces = _read_described(handle)
            if self.record_format == "bdw":
                pieces = (record for block in pieces for record in _described(block))
            for record in pieces:
                # A variable layout (OCCURS DEPENDING ON) is checked against its counter.
                if len(record) > size if variable else len(record) != size:
                    raise ScanError("record_length_mismatch")
                any_record = True
                yield record
        if not any_record:
            raise ScanError("record_length_mismatch")  # an empty file is not a scanned file


class _Limited:
    """A read-only view of a file that ends after `limit` bytes."""

    def __init__(self, handle: BinaryIO, limit: int):
        self.handle, self.left = handle, limit

    def read(self, size: int) -> bytes:
        data = self.handle.read(max(0, min(size, self.left)))
        self.left -= len(data)
        return data


def _read_described(handle: Any) -> Iterator[bytes]:
    """The pieces of a file read from `handle`, each prefixed by a descriptor word."""
    from ..schema import ScanError

    while word := handle.read(4):
        length = int.from_bytes(word[:2], "big") if len(word) == 4 else 0
        if length < 4 or word[2:] != b"\0\0" or length & 0x8000:
            raise ScanError("record_descriptor_invalid")
        piece = handle.read(length - 4)
        if len(piece) != length - 4:
            raise ScanError("record_descriptor_invalid")  # runs past the end
        yield piece


def _described(data: bytes) -> list[bytes]:
    """The pieces of `data`, each prefixed by a 4-byte descriptor word (RDW or BDW):
    a big-endian length that counts the descriptor, then two zero bytes."""
    from ..schema import ScanError

    pieces, offset = [], 0
    while offset < len(data):
        word = data[offset:offset + 4]
        length = int.from_bytes(word[:2], "big") if len(word) == 4 else 0
        # Nonzero low bytes: a spanned segment (RDW) or an extended BDW. The high
        # bit set: an extended BDW length. Neither is decoded.
        if length < 4 or word[2:] != b"\0\0" or length & 0x8000 or offset + length > len(data):
            raise ScanError("record_descriptor_invalid")
        pieces.append(data[offset + 4:offset + length])
        offset += length
    return pieces


def load_layout(copybook_path: str, encoding: str = "cp037",
                record_format: str = "fixed") -> Layout:
    if encoding not in ENCODINGS:
        raise CopybookError("copybook_encoding_not_supported")
    if record_format not in RECORD_FORMATS:
        raise CopybookError("copybook_record_format_not_supported")
    try:
        text = Path(copybook_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        raise CopybookError("copybook_unreadable") from None
    root = parse_copybook(text)
    if root.occurs != 1:
        raise CopybookError("copybook_invalid")
    if record_format == "fixed" and _has_depending(root):
        # A fixed file stores every occurrence; the ones past the counter would go unscanned.
        raise CopybookError("copybook_occurs_depending_needs_variable_records")
    import hashlib

    # A fixed layout keeps the fingerprint it had before formats existed (no rescan).
    identity = f"{encoding}\0{text}" + ("" if record_format == "fixed" else f"\0{record_format}")
    return Layout(root, encoding, hashlib.sha256(identity.encode()).hexdigest(), record_format)
