"""Mainframe record files described by a COBOL copybook (plan T19d).

Supported: levels 01-49 with group items, PIC X / A / 9 with S and V, repeat
counts (X(10)), USAGE DISPLAY (with an overpunched trailing sign), COMP-3
(packed decimal) and COMP / COMP-4 / BINARY, OCCURS n TIMES on fields and
groups, FILLER (skipped, not scanned), level 88 condition names (ignored).

Refused, never guessed: REDEFINES, OCCURS ... DEPENDING ON, SIGN SEPARATE or
LEADING, SYNC/SYNCHRONIZED, level 66 (RENAMES), PIC P scaling, COMP-1/COMP-2 floating point.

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
layout looks the same, and a partly decoded file must not pass as scanned. A
file over the extraction size limit fails with file_size_limit.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from .extract import _batched
from .structured import _Builder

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
    occurs: int = 1
    children: list["Item"] = field(default_factory=list)
    # From the picture: kind "x" or "9", digits, decimals, signed, byte size
    kind: str = ""
    digits: int = 0
    decimals: int = 0
    signed: bool = False
    size: int = 0


_REFUSED = (("REDEFINES", "copybook_redefines_not_supported"),
            ("DEPENDING", "copybook_occurs_depending_not_supported"),
            ("SEPARATE", "copybook_sign_separate_not_supported"),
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
        if level == 1:
            if root is not None:
                raise CopybookError("copybook_one_record_only")
            root, stack = item, [item]
            continue
        if root is None or not 2 <= level <= 49:
            raise CopybookError("copybook_invalid")
        while stack and stack[-1].level >= level:
            stack.pop()
        if not stack:
            raise CopybookError("copybook_invalid")
        stack[-1].children.append(item)
        stack.append(item)
    if root is None or not root.children:
        raise CopybookError("copybook_invalid")  # an 01 with no fields decodes to nothing
    _resolve(root)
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
    if not text_digits.isdigit():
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

    @property
    def record_length(self) -> int:
        return record_length(self.root)

    def _walk(self, item: Item, record: bytes, offset: int, path: str, builder: _Builder,
              counts: dict) -> int:
        for _ in range(item.occurs):
            here = f"{path}/{item.name}" if path else item.name
            if item.occurs > 1:
                here += "/*"
            if item.children:
                for child in item.children:
                    offset = self._walk(child, record, offset, here, builder, counts)
                continue
            raw = record[offset:offset + item.size]
            offset += item.size
            if item.name.upper() == "FILLER":
                continue
            try:
                value = decode_field(item, raw, self.encoding)
            except _Undecodable:
                counts["undecodable"] += 1
                continue
            if value:
                builder.add(item.name, value, here, True)  # the pipeline adds "cobol/"
        return offset

    def documents(self, data: bytes):
        from .extract import MAX_BYTES
        from .schema import ScanError

        if len(data) > MAX_BYTES:  # the reader stops one byte past the limit
            raise ScanError("file_size_limit")
        records = self._records(data)
        counts = {"undecodable": 0}
        specs = []
        for number, record in enumerate(records):
            builder = _Builder()
            offset = 0  # the 01 item names the record; paths start below it
            for child in self.root.children:
                offset = self._walk(child, record, offset, "", builder, counts)
            spec = builder.spec(f"cobol/record/{number + 1}", "cobol")
            if spec:
                specs.append(spec)
        if counts["undecodable"]:
            # Never a quiet gap: a wrong code page or layout looks exactly like this.
            raise ScanError("copybook_fields_undecodable")
        return list(_batched(specs, "cobol", []))

    def _records(self, data: bytes) -> list[bytes]:
        from .schema import ScanError

        size = self.record_length
        if self.record_format == "fixed":
            if not data or len(data) % size:
                raise ScanError("record_length_mismatch")
            return [data[n:n + size] for n in range(0, len(data), size)]
        if self.record_format == "rdw":
            records = _described(data)
        else:
            records = [record for block in _described(data) for record in _described(block)]
        if not records or any(len(record) != size for record in records):
            raise ScanError("record_length_mismatch")
        return records


def _described(data: bytes) -> list[bytes]:
    """The pieces of `data`, each prefixed by a 4-byte descriptor word (RDW or BDW):
    a big-endian length that counts the descriptor, then two zero bytes."""
    from .schema import ScanError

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
    import hashlib

    # A fixed layout keeps the fingerprint it had before formats existed (no rescan).
    identity = f"{encoding}\0{text}" + ("" if record_format == "fixed" else f"\0{record_format}")
    return Layout(root, encoding, hashlib.sha256(identity.encode()).hexdigest(), record_format)
