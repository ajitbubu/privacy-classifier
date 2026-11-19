"""User-defined PII dictionary (PII_DICTIONARY_PATH).

    version: 1
    name: acme-india
    entries:
      - entity: CUSTOM_EMPLOYEE_CODE      # or any entity in policy.ENTITY_TRAITS
        pattern: 'EMP-\\d{6}'
        label_regex: 'employee\\s+code'    # optional; when set, the label is required
        validator: none                    # none | luhn | verhoeff | mod36
        window: 40                         # label search window, characters

Patterns run under a per-match timeout, so a catastrophic regex fails the scan
explicitly (dictionary_timeout) instead of hanging it. An invalid file fails
startup. Errors name fields only, never pattern text or document content.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

import regex
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..policy.policy import ENTITY_TRAITS
from ..schema import Detection, ScanError, Segment
from .identifiers import luhn_digits

MATCH_TIMEOUT_SECONDS = 0.5
CUSTOM_ENTITY = re.compile(r"^CUSTOM_[A-Z0-9_]{1,40}$")
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class DictionaryError(Exception):
    def __init__(self, code: str, fields: list[str] | None = None):
        self.code = code
        self.fields = fields or []
        super().__init__(code)


def _verhoeff(value: str) -> bool:
    from .identifiers import _VERHOEFF_D, _VERHOEFF_P

    digits = [int(c) for c in value if c.isdigit()]
    if len(digits) < 2:
        return False
    check = 0
    for index, digit in enumerate(reversed(digits)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[index % 8][digit]]
    return check == 0


def _mod36(value: str) -> bool:
    """GSTIN-style mod-36 check character over the preceding characters."""
    chars = [c for c in value.upper() if c.isalnum()]
    if len(chars) < 2 or any(c not in _ALPHABET for c in chars):
        return False
    total = 0
    for index, char in enumerate(chars[:-1]):
        product = _ALPHABET.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return chars[-1] == _ALPHABET[(36 - total % 36) % 36]


VALIDATORS = {
    "none": lambda value: True,
    "luhn": lambda value: luhn_digits([int(c) for c in value if c.isdigit()]),
    "verhoeff": _verhoeff,
    "mod36": _mod36,
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Entry(_Strict):
    entity: str
    pattern: str = Field(min_length=1, max_length=500)
    label_regex: str | None = Field(default=None, min_length=1, max_length=200)
    validator: Literal["none", "luhn", "verhoeff", "mod36"] = "none"
    window: int = Field(default=40, ge=1, le=200)

    @field_validator("entity")
    @classmethod
    def known_or_custom(cls, value: str) -> str:
        if value not in ENTITY_TRAITS and not CUSTOM_ENTITY.match(value):
            raise ValueError("entity must be a registered entity or CUSTOM_<NAME>")
        return value


class DictionaryFile(_Strict):
    version: Literal[1]
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    entries: list[Entry] = Field(min_length=1, max_length=500)


class DictionaryDetector:
    """Detector for user-defined entries. Its name includes a content hash, so
    editing the dictionary changes the scan configuration and forces rescans."""

    def __init__(self, spec: DictionaryFile, content_hash: str):
        self.name = f"dictionary/{spec.name}@{content_hash[:12]}"
        self.entries = []
        for index, entry in enumerate(spec.entries):
            try:
                pattern = regex.compile(entry.pattern)
                label = regex.compile(entry.label_regex, regex.IGNORECASE) \
                    if entry.label_regex else None
            except regex.error:
                raise DictionaryError("dictionary_pattern_invalid", [f"entries.{index}"]) from None
            self.entries.append((entry, pattern, label))

    def _labelled(self, label: Any, text: str, start: int, window: int) -> bool:
        before = text[max(0, start - window):start]
        matches = list(label.finditer(before, timeout=MATCH_TIMEOUT_SECONDS))
        return bool(matches) and not re.search(r"\d", before[matches[-1].end():])

    def detect(self, segment: Segment) -> list[Detection]:
        text, results = segment.text, []
        try:
            for entry, pattern, label in self.entries:
                for match in pattern.finditer(text, timeout=MATCH_TIMEOUT_SECONDS):
                    if match.end() == match.start():
                        continue
                    if label is not None and not self._labelled(
                        label, text, match.start(), entry.window
                    ):
                        continue
                    if not VALIDATORS[entry.validator](match.group()):
                        continue
                    if entry.validator != "none":
                        validation = "dictionary_checksum_pass"
                    elif label is not None:
                        validation = "dictionary_format_and_label"
                    else:
                        validation = "dictionary_format_only"
                    results.append(Detection(
                        segment_id=segment.id, start=match.start(), end=match.end(),
                        entity=entry.entity, detector=self.name, validation=validation,
                    ))
        except TimeoutError:
            raise ScanError("dictionary_timeout") from None
        return results


def custom_detector(config: dict[str, Any]) -> DictionaryDetector | None:
    """The detector for the custom data types a scan chose (its configuration's
    "custom_types": the definitions copied in when it started), or None."""
    entries = config.get("custom_types") or []
    if not entries:
        return None
    try:
        spec = DictionaryFile.model_validate({"version": 1, "name": "scan", "entries": entries})
    except ValidationError:
        raise DictionaryError("dictionary_invalid") from None
    content = json.dumps(entries, sort_keys=True).encode("utf-8")
    return DictionaryDetector(spec, hashlib.sha256(content).hexdigest())


def load_dictionary(path: str) -> DictionaryDetector:
    try:
        content = Path(path).read_bytes()
    except OSError:
        raise DictionaryError("dictionary_file_unreadable") from None
    try:
        raw = yaml.safe_load(content)
    except yaml.YAMLError:
        raise DictionaryError("dictionary_not_yaml") from None
    try:
        spec = DictionaryFile.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise DictionaryError("dictionary_invalid", fields) from None
    return DictionaryDetector(spec, hashlib.sha256(content).hexdigest())
