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


_NUM = r"(?<![\w.-]){}(?![\w-])"


def _hi(*phrases: str) -> str:
    """Hindi (Devanagari) alternatives for a label, to append to its regex.

    "\\b" is wrong for this script: a word ending in a vowel sign (मतदाता) has
    no word boundary after it, because the sign is a mark, not a letter. The
    edges are therefore "no Devanagari letter or sign on either side", which
    also keeps a label from matching inside a longer word (आधार in आधारभूत).
    These labels only say where to look; the number's own format and checksum
    still decide, exactly as for the English labels.
    """
    return "".join(rf"|(?<![\u0900-\u097F]){phrase}(?![\u0900-\u097F])" for phrase in phrases)


ID_RULES = [
    IdRule("IN_AADHAAR", _NUM.format(r"\d{4}[ -]?\d{4}[ -]?\d{4}"),
           r"\b(?:aadhaa?r|UIDAI)\b" + _hi("आधार"), aadhaar_valid),
    IdRule("IN_PAN", r"(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])",
           r"\bPAN\b|permanent account number" + _hi("पैन", r"स्थायी\s+लेखा\s+संख्या"),
           pan_valid, has_checksum=False),
    IdRule("UK_NHS_NUMBER", _NUM.format(r"\d{3}[ -]?\d{3}[ -]?\d{4}"),
           r"\bNHS\b", nhs_valid),
    IdRule("UK_NATIONAL_INSURANCE_NUMBER",
           r"(?<![A-Za-z0-9])[A-Z]{2} ?\d{2} ?\d{2} ?\d{2} ?[A-D](?![A-Za-z0-9])",
           r"national insurance|\bNINO?\b", uk_ni_valid, has_checksum=False),
    IdRule("BANK_ACCOUNT",
           r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?"
           r"(?![A-Za-z0-9])",
           r"\bIBAN\b", iban_valid, standalone=True),
    IdRule("TAX_ID", _NUM.format(r"\d{2} ?\d{3} ?\d{3} ?\d{3}"),
           r"\btax[ -]?id\b|steuer[- ]?id|steuer-?identifikationsnummer|\bIdNr\b",
           de_tax_id_valid),
    IdRule("CA_SIN", _NUM.format(r"\d{3}[ -]?\d{3}[ -]?\d{3}"),
           r"\bSIN\b|social insurance", ca_sin_valid),
    IdRule("AU_MEDICARE_NUMBER", _NUM.format(r"\d{4} ?\d{5} ?\d(?: ?\d)?"),
           r"\bmedicare\b", au_medicare_valid),
    IdRule("TAX_ID", _NUM.format(r"\d{3} ?\d{3} ?\d{2,3}"),
           r"\bTFN\b|tax file number", au_tfn_valid),
    IdRule("BR_CPF", r"(?<![\w.-])\d{3}\.\d{3}\.\d{3}-\d{2}(?![\w-])",
           r"\bCPF\b", cpf_valid, standalone=True),
    IdRule("BR_CPF", _NUM.format(r"\d{11}"), r"\bCPF\b", cpf_valid),
    IdRule("SG_NRIC", r"(?<![A-Za-z0-9])[STFG]\d{7}[A-Z](?![A-Za-z0-9])",
           r"\bNRIC\b|\bFIN\b", nric_valid, standalone=True),
    # M-series FINs (issued from 2022): no official checksum is published, so
    # format only, and only with an NRIC/FIN label.
    IdRule("SG_NRIC", r"(?<![A-Za-z0-9])M\d{7}[A-Z](?![A-Za-z0-9])",
           r"\bNRIC\b|\bFIN\b", lambda value: not _placeholder(_digits(value)),
           has_checksum=False),
    IdRule("DEVICE_IMEI", _NUM.format(r"\d{2}[ -]?\d{6}[ -]?\d{6}[ -]?\d"),
           r"\bIMEI\b", imei_valid),
    IdRule("IN_VOTER_ID", r"(?<![A-Za-z0-9])[A-Z]{3}\d{7}(?![A-Za-z0-9])",
           r"\bvoter\b|\bEPIC\b|election\s+(?:card|commission)"
           + _hi("मतदाता", r"निर्वाचन\s+आयोग"), voter_id_valid, has_checksum=False),
    IdRule("DRIVERS_LICENSE",
           r"(?<![A-Za-z0-9])[A-Z]{2}[ -]?\d{2}[ -]?\d{4}[ -]?\d{7}(?![A-Za-z0-9])",
           r"driv(?:er'?s?|ing)\s+licen[cs]e|\bDL\b"
           + _hi(r"ड्राइविंग\s+लाइसे(?:ं|न्)स", r"चाल[कन]\s+अनुज्ञप्ति"),
           in_driving_licence_valid, has_checksum=False),
    IdRule("JP_MY_NUMBER", _NUM.format(r"\d{4}[ -]?\d{4}[ -]?\d{4}"),
           r"my ?number|individual number|マイナンバー|個人番号", my_number_valid),
    # India (Wave 1). GSTIN carries a checksum and the holder's PAN, so it may
    # stand alone; the others have no public checksum and need their label.
    IdRule("IN_GSTIN", r"(?<![A-Za-z0-9])\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]"
           r"(?![A-Za-z0-9])", r"\bGSTIN\b|\bGST\b" + _hi("जीएसटी", "जीएसटीआईएन"),
           gstin_valid, standalone=True),
    IdRule("ROUTING_NUMBER", r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])",
           r"\bIFSC\b" + _hi("आईएफएससी"), _not_placeholder, has_checksum=False),
    # gap T41: US routing numbers. Nine-digit numbers are everywhere, so a label is needed.
    IdRule("ROUTING_NUMBER", _NUM.format(r"\d{9}"),
           r"\brouting\b|\bABA\b|\bRTN\b|\btransit\s+(?:number|no)", aba_valid),
    IdRule("IN_UPI_ID", r"(?<![\w.@-])[A-Za-z0-9][A-Za-z0-9._-]{1,255}@[A-Za-z]{2,64}"
           r"(?![\w.@-])", r"\bUPI\b|\bVPA\b" + _hi("यूपीआई"), lambda value: True,
           has_checksum=False),
    IdRule("IN_UAN", _NUM.format(r"\d{12}"), r"\bUAN\b|universal account number",
           _not_placeholder, has_checksum=False),
    IdRule("IN_ABHA", _NUM.format(r"\d{2}-?\d{4}-?\d{4}-?\d{4}"),
           # Not आभा: it is also a common given name.
           r"\bABHA\b|health (?:id|account)" + _hi(r"स्वास्थ्य\s+(?:खाता|आईडी)"),
           _not_placeholder, has_checksum=False),
    IdRule("IN_CKYC", _NUM.format(r"\d{14}"), r"\bC-?KYC(?:R)?\b|\bKIN\b",
           _not_placeholder, has_checksum=False),
    IdRule("VEHICLE_ID",
           r"(?<![A-Za-z0-9])[A-Z]{2}[ -]?\d{1,2}[ -]?[A-Z]{1,3}[ -]?\d{4}(?![A-Za-z0-9])",
           r"\bRC\b|registration|vehicle\s+(?:no|number)"
           + _hi("पंजीकरण", "पंजीयन", r"वाहन\s+(?:संख्या|नंबर|क्रमांक)"),
           in_vehicle_registration_valid, has_checksum=False),
    IdRule("IN_RATION_CARD", r"(?<![A-Za-z0-9])(?=[A-Z0-9/-]*\d{4})[A-Z0-9][A-Z0-9/-]{7,19}"
           r"(?![A-Za-z0-9])", r"ration\s+card" + _hi(r"राशन\s+कार्ड"), _not_placeholder,
           has_checksum=False),
]


def label_before(text: str, start: int, label: str, window: int = 40) -> bool:
    """True when ``label`` appears just before ``start`` with no digits between.

    The no-digits rule stops a label from reaching across another value:
    in "Medicare 2123 45670 1, TFN 123 456 782" the TFN number does not
    inherit the Medicare label.
    """
    before = text[max(0, start - window):start]
    matches = list(re.finditer(label, before, re.IGNORECASE))
    return bool(matches) and not re.search(r"\d", before[matches[-1].end():])
