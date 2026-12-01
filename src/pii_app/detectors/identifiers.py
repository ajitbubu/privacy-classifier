"""Country identifier rules: format + checksum + nearby label.

Outcome per match (see ``IdRule``):

- valid, and either ``standalone`` or a label is next to it -> candidate
- invalid, but a label is next to it -> review (likely placeholder or OCR error)
- otherwise -> dropped

Short numeric IDs (9-12 digits) pass their checksums by chance roughly 1 in
10, so they are never reported without a label; only formats distinctive on
their own (IBAN, NRIC, punctuated CPF) are ``standalone``.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml


def _digits(value: str) -> list[int]:
    return [int(char) for char in value if char.isdigit()]


def _placeholder(digits: list[int]) -> bool:
    # All-same digits (000..., 111...) satisfy several checksums trivially.
    return len(set(digits)) <= 1


def luhn_digits(digits: list[int]) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            digit = digit - 9 if digit > 9 else digit
        total += digit
    return total % 10 == 0


_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def aadhaar_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) != 12 or d[0] < 2 or _placeholder(d):
        return False
    check = 0
    for index, digit in enumerate(reversed(d)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[index % 8][digit]]
    return check == 0


def pan_valid(value: str) -> bool:
    # No checksum exists; the 4th character encodes the holder type.
    return value[3] in "PCHFATBLJG"


def nhs_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) != 10 or _placeholder(d):
        return False
    check = 11 - sum(digit * (10 - i) for i, digit in enumerate(d[:9])) % 11
    check = 0 if check == 11 else check
    return check != 10 and check == d[9]


_NI_BAD_PREFIXES = {"BG", "GB", "KN", "NK", "NT", "TN", "ZZ"}


def uk_ni_valid(value: str) -> bool:
    # No checksum exists; validate the allocation rules for the prefix.
    compact = value.replace(" ", "").upper()
    first, second = compact[0], compact[1]
    return (
        first not in "DFIQUV"
        and second not in "DFIOQUV"
        and compact[:2] not in _NI_BAD_PREFIXES
    )


def iban_valid(value: str) -> bool:
    compact = value.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    number = "".join(str(int(char, 36)) for char in rearranged)
    return int(number) % 97 == 1


# gap T41 (plan R-DET-2): Federal Reserve routing symbols. 00 is the US government; 01-12
# are the twelve districts, 21-32 their thrift institutions, 61-72 electronic transactions,
# 80 traveller's cheques.
_ABA_PREFIXES = {0, *range(1, 13), *range(21, 33), *range(61, 73), 80}


def aba_valid(value: str) -> bool:
    """A US ABA routing transit number: nine digits, a valid prefix, and
    3(d1+d4+d7) + 7(d2+d5+d8) + (d3+d6+d9) divisible by 10."""
    d = _digits(value)
    if len(d) != 9 or d[0] * 10 + d[1] not in _ABA_PREFIXES or _placeholder(d):
        return False
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]) % 10 == 0


def de_tax_id_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) != 11 or d[0] == 0:
        return False
    # Exactly one digit repeats (2 or 3 times) in the first ten.
    counts = [d[:10].count(n) for n in set(d[:10])]
    if sorted(c for c in counts if c > 1) not in ([2], [3]):
        return False
    product = 10
    for digit in d[:10]:
        total = (digit + product) % 10 or 10
        product = (total * 2) % 11
    check = 11 - product
    return (0 if check == 10 else check) == d[10]


def ca_sin_valid(value: str) -> bool:
    d = _digits(value)
    return len(d) == 9 and not _placeholder(d) and luhn_digits(d)


def au_medicare_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) not in (10, 11) or not 2 <= d[0] <= 6 or _placeholder(d):
        return False
    weights = [1, 3, 7, 9, 1, 3, 7, 9]
    return sum(w * x for w, x in zip(weights, d[:8])) % 10 == d[8]


def au_tfn_valid(value: str) -> bool:
    d = _digits(value)
    weights = {8: [10, 7, 8, 4, 6, 3, 5, 1], 9: [1, 4, 3, 7, 5, 8, 6, 9, 10]}
    if len(d) not in weights or _placeholder(d):
        return False
    return sum(w * x for w, x in zip(weights[len(d)], d)) % 11 == 0


def cpf_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) != 11 or _placeholder(d):
        return False
    for n in (9, 10):
        total = sum(d[i] * (n + 1 - i) for i in range(n))
        if (total * 10) % 11 % 10 != d[n]:
            return False
    return True


def nric_valid(value: str) -> bool:
    prefix, body, letter = value[0], value[1:8], value[8]
    if prefix not in "STFG":
        return False  # M-series checksum not implemented: needs a label.
    weights = [2, 7, 6, 5, 4, 3, 2]
    total = sum(w * int(x) for w, x in zip(weights, body))
    total += 4 if prefix in "TG" else 0
    table = "JZIHGFEDCBA" if prefix in "ST" else "XWUTRQPNMLK"
    return table[total % 11] == letter


def my_number_valid(value: str) -> bool:
    d = _digits(value)
    if len(d) != 12 or _placeholder(d):
        return False
    total = 0
    for n in range(1, 12):
        q = n + 1 if n <= 6 else n - 5
        total += d[11 - n] * q
    remainder = total % 11
    return d[11] == (0 if remainder <= 1 else 11 - remainder)


def imei_valid(value: str) -> bool:
    d = _digits(value)
    return len(d) == 15 and not _placeholder(d) and luhn_digits(d)


def voter_id_valid(value: str) -> bool:
    """India EPIC: three letters + seven digits. No public checksum."""
    return not _placeholder(_digits(value))


_IN_STATES = set(
    "AN AP AR AS BR CH CG DD DL DN GA GJ HR HP JK JH KA KL LA LD MP MH MN ML MZ "
    "NL OD OR PY PB RJ SK TN TS TR UP UK WB".split()
)


def in_driving_licence_valid(value: str) -> bool:
    """India DL: state code + 2-digit RTO + 4-digit issue year + 7 digits."""
    compact = re.sub(r"[ -]", "", value)
    return compact[:2] in _IN_STATES and 1950 <= int(compact[4:8]) <= 2099


_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_valid(value: str) -> bool:
    """India GSTIN: 2-digit state code, the holder's PAN, entity number, 'Z',
    and a mod-36 check character over the first 14 characters."""
    value = value.upper()
    if len(value) != 15 or not pan_valid(value[2:12]):
        return False
    state = int(value[:2]) if value[:2].isdigit() else -1
    if not (1 <= state <= 38 or state in (97, 99)):
        return False
    total = 0
    for index, char in enumerate(value[:14]):
        if char not in _GSTIN_CHARS:
            return False
        product = _GSTIN_CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return value[14] == _GSTIN_CHARS[(36 - total % 36) % 36]


def in_vehicle_registration_valid(value: str) -> bool:
    """India RC: state code + RTO number + series letters + 4 digits."""
    compact = re.sub(r"[ -]", "", value.upper())
    return compact[:2] in _IN_STATES and not _placeholder(_digits(compact[-4:]))


def _not_placeholder(value: str) -> bool:
    return not _placeholder(_digits(value))


# gap T87: Canadian provincial health card numbers. A health card number identifies a person
# to a provincial health plan; it is a government identifier, not health data.
def ohip_valid(value: str) -> bool:
    """Ontario: 10 digits, Luhn over all 10. A 2-letter version code after it is ignored."""
    d = _digits(value)
    return len(d) == 10 and not _placeholder(d) and luhn_digits(d)


def ramq_valid(value: str) -> bool:
    """Quebec: 4 letters (from the name) and 8 digits, YYMMDD plus 2; the month is 01-12, or
    51-62 for women; the day is 01-31. No public check digit."""
    compact = re.sub(r"[ -]", "", value)
    if not re.fullmatch(r"[A-Z]{4}\d{8}", compact):
        return False
    # no check digit: all-same digits or letters are placeholders (final review)
    if _placeholder(_digits(compact)) or len(set(compact[:4])) == 1:
        return False
    month, day = int(compact[6:8]), int(compact[8:10])
    return (1 <= month <= 12 or 51 <= month <= 62) and 1 <= day <= 31


def bc_phn_valid(value: str) -> bool:
    """British Columbia: 10 digits starting with 9; weights 2,4,8,5,10,9,7,3 on digits 2-9, and
    the check digit is 11 minus the sum mod 11 (a result of 10 or 11 is not issued)."""
    d = _digits(value)
    if len(d) != 10 or d[0] != 9 or _placeholder(d):
        return False
    check = 11 - sum(w * x for w, x in zip((2, 4, 8, 5, 10, 9, 7, 3), d[1:9], strict=True)) % 11
    return check < 10 and check == d[9]


# US driver's licence number formats by state, separators removed. Source: the
# format summaries commonly published from AAMVA/DMV data; NOT verified against
# each DMV and formats change over time. Many states share formats, so a match
# says "fits a US licence format", not which state issued it.
US_DL_FORMATS = {
    "AL": r"\d{1,8}", "AK": r"\d{1,7}", "AZ": r"[A-Z]\d{1,8}|[A-Z]{2}\d{2,5}|\d{9}",
    "AR": r"\d{4,9}", "CA": r"[A-Z]\d{7}", "CO": r"\d{9}|[A-Z]\d{3,6}|[A-Z]{2}\d{2,5}",
    "CT": r"\d{9}", "DE": r"\d{1,7}", "DC": r"\d{7}|\d{9}", "FL": r"[A-Z]\d{12}",
    "GA": r"\d{7,9}", "HI": r"[A-Z]\d{8}|\d{9}", "ID": r"[A-Z]{2}\d{6}[A-Z]|\d{9}",
    "IL": r"[A-Z]\d{11,12}", "IN": r"[A-Z]\d{9}|\d{9,10}",
    "IA": r"\d{9}|\d{3}[A-Z]{2}\d{4}", "KS": r"[A-Z]\d[A-Z]\d[A-Z]|[A-Z]\d{8}|\d{9}",
    "KY": r"[A-Z]\d{8,9}|\d{9}", "LA": r"\d{1,9}", "ME": r"\d{7,8}|\d{7}[A-Z]",
    "MD": r"[A-Z]\d{12}", "MA": r"[A-Z]\d{8}|\d{9}", "MI": r"[A-Z]\d{10}|[A-Z]\d{12}",
    "MN": r"[A-Z]\d{12}", "MS": r"\d{9}",
    "MO": r"[A-Z]\d{5,9}|[A-Z]\d{6}R|\d{8}[A-Z]{2}|\d{9}[A-Z]?",
    "MT": r"[A-Z]\d{8}|\d{9}|\d{13,14}", "NE": r"[A-Z]\d{6,8}",
    "NV": r"\d{9,10}|\d{12}|X\d{8}", "NH": r"\d{2}[A-Z]{3}\d{5}", "NJ": r"[A-Z]\d{14}",
    "NM": r"\d{8,9}", "NY": r"[A-Z]\d{7}|[A-Z]\d{18}|\d{8,9}|\d{16}|[A-Z]{8}",
    "NC": r"\d{1,12}", "ND": r"[A-Z]{3}\d{6}|\d{9}",
    "OH": r"[A-Z]\d{4,8}|[A-Z]{2}\d{3,7}|\d{8}", "OK": r"[A-Z]?\d{9}",
    "OR": r"\d{1,9}|[A-Z]\d{6}", "PA": r"\d{8}", "RI": r"\d{7}|[A-Z]\d{6}",
    "SC": r"\d{5,11}", "SD": r"\d{6,10}|\d{12}", "TN": r"\d{7,9}", "TX": r"\d{7,8}",
    "UT": r"\d{4,10}", "VT": r"\d{8}|\d{7}A", "VA": r"[A-Z]\d{8,11}|\d{9}",
    "WA": r"(?=[A-Z0-9*]{12}$)[A-Z*]{1,7}[A-Z0-9*]+", "WV": r"\d{7}|[A-Z]{1,2}\d{5,6}",
    "WI": r"[A-Z]\d{13}", "WY": r"\d{9,10}",
}
_US_DL = {state: re.compile(rf"(?:{fmt})") for state, fmt in US_DL_FORMATS.items()}


# gap T89: Malaysia's MyKad (NRIC) number, YYMMDD-PB-###G. PB is the place of birth: a state
# (01-16, 21-59), a foreign country (60-68, 71, 72, 74-79, 83-93) or unknown (82, 98, 99).
MY_PLACE_OF_BIRTH = frozenset([*range(1, 17), *range(21, 69), 71, 72, *range(74, 80),
                               *range(82, 94), 98, 99])


def mykad_valid(value: str) -> bool:
    """12 digits; YYMMDD is a real date in some century; the place-of-birth code is issued. No
    check digit exists, so the label is always required (a random value passes about 1 in 40)."""
    d = _digits(value)
    if len(d) != 12 or _placeholder(d) or d[6] * 10 + d[7] not in MY_PLACE_OF_BIRTH:
        return False
    year, month, day = d[0] * 10 + d[1], d[2] * 10 + d[3], d[4] * 10 + d[5]
    for century in (1900, 2000):
        try:
            date(century + year, month, day)
            return True
        except ValueError:
            continue
    return False


def th_id_valid(value: str) -> bool:
    """Thailand: 13 digits, first 1-8; check = (11 - sum(d[i] * (13 - i), i < 12) % 11) % 10."""
    d = _digits(value)
    if len(d) != 13 or not 1 <= d[0] <= 8 or _placeholder(d):
        return False
    return (11 - sum(x * (13 - i) for i, x in enumerate(d[:12])) % 11) % 10 == d[12]


# gap T87: provincial licence formats, separators removed (the same caveat as the states')
CA_DL_FORMATS = {"ON": r"[A-Z]\d{4}-?\d{5}-?\d{5}", "QC": r"[A-Z]\d{12}", "BC": r"\d{7}",
                 "AB": r"\d{6}-?\d{3}|\d{5,9}"}
_CA_DL = {province: re.compile(rf"(?:{fmt})") for province, fmt in CA_DL_FORMATS.items()}


def ca_dl_provinces(value: str) -> list[str]:
    compact = re.sub(r"[ -]", "", value)
    if len(compact) < 5 or not re.search(r"\d", compact) or _placeholder(_digits(compact)):
        return []
    return [province for province, pattern in _CA_DL.items() if pattern.fullmatch(compact)]


def us_dl_states(value: str) -> list[str]:
    """States whose licence format fits ``value``. Requires 5+ characters and a
    digit so that short or all-letter values ("DL 5", a word) never match."""
    compact = re.sub(r"[ -]", "", value)
    if len(compact) < 5 or not re.search(r"\d", compact) or _placeholder(_digits(compact)):
        return []
    return [state for state, pattern in _US_DL.items() if pattern.fullmatch(compact)]


@dataclass(frozen=True)
class IdRule:
    entity: str
    pattern: str
    label: str  # regex for the nearby label, e.g. "Aadhaar"
    validate: Callable[[str], bool]
    has_checksum: bool = True
    standalone: bool = False


# --- Country packs (gap T85 slice; regulatory coverage plan, idea B) -------------------------
# The rules live in detectors/packs/*.yaml, one file per country or format family: the format, the
# nearby label (in English and the local language) and the name of a check from CHECKS. Adding a
# country is a pack plus tests; a check that needs code is added here. A broken pack fails at
# import, naming its file: it never loads as zero rules (a failure must never become zero findings).


def _any_value(value: str) -> bool:
    """For formats whose label and shape are the whole evidence (a UPI ID)."""
    return True


CHECKS: dict[str, Callable[[str], bool]] = {
    "aadhaar": aadhaar_valid, "pan": pan_valid, "nhs": nhs_valid, "uk_ni": uk_ni_valid,
    "iban": iban_valid, "aba": aba_valid, "de_tax_id": de_tax_id_valid, "ca_sin": ca_sin_valid,
    "au_medicare": au_medicare_valid, "au_tfn": au_tfn_valid, "cpf": cpf_valid,
    "nric": nric_valid, "my_number": my_number_valid, "imei": imei_valid,
    "voter_id": voter_id_valid, "in_driving_licence": in_driving_licence_valid,
    "gstin": gstin_valid, "in_vehicle_registration": in_vehicle_registration_valid,
    "not_placeholder": _not_placeholder, "any": _any_value,
    "ohip": ohip_valid, "ramq": ramq_valid, "bc_phn": bc_phn_valid,  # gap T87
    "mykad": mykad_valid, "th_id": th_id_valid,  # gap T89
}

# Script -> the letters a label in it must not touch on either side; None: no edge check.
# "\b" is wrong for Devanagari: a word ending in a vowel sign (मतदाता) has no word boundary
# after it, because the sign is a mark, not a letter; the edges are therefore "no Devanagari
# letter or sign on either side", which also keeps a label from matching inside a longer word
# (आधार in आधारभूत). Thai writes words without spaces, so a Thai label has no edges at all.
SCRIPT_EDGES: dict[str, str | None] = {"devanagari": "\u0900-\u097F", "thai": None}

# The order packs load in; within a pack, rules keep file order. An earlier rule for an entity
# comes before a later one for the same entity (India's IFSC before the US routing number).
PACK_ORDER: tuple[str, ...] = ("in", "uk", "intl", "de", "ca", "au", "br", "sg", "jp", "us",
                               "my", "th")  # gap T89
PACKS_DIR = Path(__file__).with_name("packs")
_PACK_KEYS = {"description", "rules"}
_RULE_KEYS = {"entity", "pattern", "labels", "script_labels", "check", "has_checksum",
              "standalone"}


class PackError(ValueError):
    """A country pack that cannot be loaded; the message starts with its file name."""


def script_label(script: str, *phrases: str) -> str:
    """Alternatives in a non-Latin script, to append to a label's regex. These labels only say
    where to look; the number's own format and check still decide, as for English labels."""
    edge = SCRIPT_EDGES[script]
    if edge is None:
        return "".join(f"|{phrase}" for phrase in phrases)
    return "".join(rf"|(?<![{edge}]){phrase}(?![{edge}])" for phrase in phrases)


def _strings(value: Any) -> bool:
    """A non-empty list of non-empty strings: an empty label would make every match count as
    labelled, and a bare string would be joined character by character (final review)."""
    return (isinstance(value, list) and bool(value)
            and all(isinstance(item, str) and item for item in value))


def _rule(name: str, index: int, raw: Any) -> IdRule:
    where = f"{name}: rule {index}"
    if not isinstance(raw, dict):
        raise PackError(f"{where}: not a mapping")
    for key in raw:
        if key not in _RULE_KEYS:
            raise PackError(f"{where}: unknown key {key}")
    for key in ("entity", "pattern", "labels", "check"):
        if key not in raw:
            raise PackError(f"{where}: missing {key}")
    if not isinstance(raw["entity"], str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", raw["entity"]):
        raise PackError(f"{where}: bad entity {raw['entity']!r}")
    if raw["check"] not in CHECKS:
        raise PackError(f"{where}: unknown check {raw['check']}")
    if not _strings(raw["labels"]):
        raise PackError(f"{where}: labels must be a non-empty list of non-empty strings")
    for flag in ("has_checksum", "standalone"):
        if flag in raw and not isinstance(raw[flag], bool):
            raise PackError(f"{where}: {flag} must be true or false")
    label = "|".join(raw["labels"])
    for script, phrases in (raw.get("script_labels") or {}).items():
        if script not in SCRIPT_EDGES:
            raise PackError(f"{where}: unknown script {script}")
        if not _strings(phrases):
            raise PackError(f"{where}: script_labels {script} must be a non-empty list of "
                            "non-empty strings")
        label += script_label(script, *phrases)
    for part, regex in (("pattern", raw["pattern"]), ("label", label)):
        try:
            re.compile(regex)
        except re.error as error:
            raise PackError(f"{where}: {part} does not compile ({error})") from error
    return IdRule(raw["entity"], raw["pattern"], label, CHECKS[raw["check"]],
                  has_checksum=raw.get("has_checksum", True),
                  standalone=raw.get("standalone", False))


def load_packs(directory: Path = PACKS_DIR) -> list[IdRule]:
    files = {path.stem: path for path in sorted(directory.glob("*.yaml"))}
    for stem in files:
        if stem not in PACK_ORDER:
            raise PackError(f"{stem}.yaml: not in PACK_ORDER")
    rules: list[IdRule] = []
    for stem in PACK_ORDER:
        if stem not in files:
            raise PackError(f"{stem}.yaml: in PACK_ORDER but missing")
        name = files[stem].name
        try:
            pack = yaml.safe_load(files[stem].read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            raise PackError(f"{name}: not valid YAML ({error})") from error
        if not isinstance(pack, dict) or "rules" not in pack:
            raise PackError(f"{name}: needs a rules list")
        for key in pack:
            if key not in _PACK_KEYS:
                raise PackError(f"{name}: unknown key {key}")
        if not isinstance(pack["rules"], list) or not pack["rules"]:
            raise PackError(f"{name}: no rules (a pack with none would drop a country silently)")
        rules += [_rule(name, index, raw) for index, raw in enumerate(pack["rules"], 1)]
    return rules


ID_RULES = load_packs()


def label_before(text: str, start: int, label: str, window: int = 40) -> bool:
    """True when ``label`` appears just before ``start`` with no digits between.

    The no-digits rule stops a label from reaching across another value:
    in "Medicare 2123 45670 1, TFN 123 456 782" the TFN number does not
    inherit the Medicare label.
    """
    before = text[max(0, start - window):start]
    matches = list(re.finditer(label, before, re.IGNORECASE))
    return bool(matches) and not re.search(r"\d", before[matches[-1].end():])
