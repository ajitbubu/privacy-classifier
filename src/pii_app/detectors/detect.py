"""Entity detection.

Two kinds of detectors:

- ``RuleDetector``: deterministic regex + validators. Always active.
- The model adapter (``GLiNER2Detector``): optional, loaded from a local model
  directory (``PII_NER_PROVIDER``, ``PII_MODEL_PATH``).

All detectors return spans with EXACT Python character offsets relative to the
segment text. Never reconstruct spans with ``text.find()``.
"""

import hashlib
import ipaddress
import re
from datetime import date
from pathlib import Path
from typing import Protocol

from ..resolution.resolve import (
    BY_CONTEXT,
    LICENCE_LAYOUT,
    NO_DIGITS,
    REVIEW,
    UNKNOWN_ISSUER,
    context_adjustment,
)
from ..schema import Detection, ScanError, Segment
from .identifiers import ID_RULES, ca_dl_provinces, label_before, us_dl_states
from .model_labels import ModelLabel, default_labels, labels_hash


class Detector(Protocol):
    """Common contract implemented by every detector provider."""

    name: str

    def detect(self, segment: Segment) -> list[Detection]:
        ...


def isbn13(value: str) -> bool:
    """gap T52b: an ISBN-13 (EAN prefix 978 or 979, weights 1 and 3, sum divisible by 10).
    Some also pass Luhn, so a labelled one would be read as a 13-digit card number."""
    digits = [int(c) for c in value if c.isdigit()]
    if len(digits) != 13 or digits[:3] not in ([9, 7, 8], [9, 7, 9]):
        return False
    return sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits)) % 10 == 0


def luhn(value: str) -> bool:
    digits = [int(char) for char in value if char in "0123456789"]

    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False

    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            digit = digit - 9 if digit > 9 else digit
        total += digit

    return total % 10 == 0


_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATE = (
    rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{4}}"
    rf"|{_MONTH}\.? \d{{1,2}},? \d{{4}}|\d{{1,2}} {_MONTH}\.?,? \d{{4}}"
)

# Between a label and its value: "passport number: X", "username is X", "MRN-X".
# gap T87 (final review): French "n°" and "numéro" too ("passeport n° X")
_SEP = (r"(?:\s+(?:(?:number|identifier|num|no\.?|id|code|num[ée]ro)\b|n[°º]))?"
        r"(?:\s+is\b)?[\s:#=-]*")
_TOKEN = r"[A-Za-z0-9](?:[A-Za-z0-9-]{1,30}[A-Za-z0-9])"

# Identifiers with no fixed format, found only by the label in front of them.
# Order matters: an earlier rule claims its span ("bank account" before the
# bare "account"). Tokens must contain a digit (usernames: a digit or . _ @ -).
LABELED_IDS = [
    # gap T87: French labels; gap T89: Malay and Thai
    (r"passport|passeport|pasport|หนังสือเดินทาง", "PASSPORT", _TOKEN),
    (r"driver'?s?\s+licen[cs]e|driving\s+licen[cs]e|permis\s+de\s+conduire", "DRIVERS_LICENSE",
     _TOKEN),
    (r"work\s+permit|employment\s+pass", "WORK_PERMIT_NUMBER", _TOKEN),
    (r"birth\s+certificate", "BIRTH_CERTIFICATE_NUMBER", _TOKEN),
    (r"national\s+id(?:entity)?(?:\s+card)?|identity\s+card|id\s+card",
     "GOVERNMENT_ID", _TOKEN),
    (r"medical\s+record|health\s+record|patient\s+(?:record|id)|MRN",
     "MEDICAL_RECORD_NUMBER", _TOKEN),
    (r"health\s+insurance|HIN|insurance\s+(?:claim|policy|member)|health\s+plan"
     r"|policy\s+(?:number|no)|member\s+id", "INSURANCE_ID", _TOKEN),
    (r"vehicle\s+registration|licen[cs]e\s+plate|number\s+plate|VIN",
     "VEHICLE_ID", _TOKEN),
    (r"employee|staff\s+id", "EMPLOYEE_ID", _TOKEN),
    (r"bank\s+account|compte\s+bancaire", "BANK_ACCOUNT", _TOKEN),
    (r"tax\s+(?:id|number)|TIN|EIN|ITIN", "TAX_ID", _TOKEN),
    (r"patient\s+account|PAC", "PATIENT_ACCOUNT_NUMBER", _TOKEN),
    (r"(?:customer|client|user)\s+id|account|num[ée]ro\s+de\s+compte", "ACCOUNT_IDENTIFIER",
     _TOKEN),
    (r"(?:cookie|device|advertising|session)\s+id|IDFA|GAID|RFID(?:\s+tag)?|EPC",
     "ONLINE_IDENTIFIER", _TOKEN),
    (r"user\s*name", "USERNAME", r"[A-Za-z0-9][A-Za-z0-9._@-]{1,62}[A-Za-z0-9]"),
    (r"post\s*code|postal\s+code|zip(?:\s+code)?|pin\s*code", "POSTAL_CODE",
     r"[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}|\d{5}(?:-\d{4})?|[A-Z]\d[A-Z] ?\d[A-Z]\d|\d{6}"),
]

_EXPIRY_LABEL = r"\b(?:exp(?:iry|iration|ires)?|valid\s+(?:thru|through|until))\b"
_GEO_LABEL = r"\b(?:gps|geo\w*|location|coordinates?|lat(?:itude)?|lon(?:gitude)?)\b"
# gap T67: what may stand just before a US SSN (a field or column name reads "ssn: ...")
_SSN_LABEL = (r"(?<![A-Za-z])(?:ssn|ss#|ss\s*no\.?|social[\s_-]*security(?:[\s_-]*(?:number|no\.?|#))?"
              r"|soc\.?\s*sec\.?)(?![A-Za-z])")
_PHONE_LABEL = r"\b(?:phone|mobile|mob|cell|tel(?:ephone)?|contact|ph|whatsapp)\b"
# Not preceded by another digit group: "+91 98765 43210" is already an
# international number, and "1234 98765 43210" is not an Indian mobile.
_IN_PHONE_START = r"(?<![\w+.-])(?<!\d[ -])"

# Event dates found only by their label. Bare "DOA"/"DOD" are not used: they
# also mean "dead on arrival" and "date of death".
_EVENT_DATES = [
    ("DATE_OF_ADMISSION", r"date\s+of\s+admission|admission\s+date|admitted(?:\s+on)?"),
    ("DATE_OF_DISCHARGE", r"date\s+of\s+discharge|discharge\s+date|discharged(?:\s+on)?"),
]
_MASK_LABEL = r"\b(?:subnet(?:\s+mask)?|net\s?mask|mask)\b"
_EVENT_DATE_HEADERS = [("DATE_OF_ADMISSION", "DOA"), ("DATE_OF_DISCHARGE", "DOD")]
# Words that make a bare "account number" a bank account.
_BANK_CONTEXT = r"\b(?:bank|IFSC|routing|sort\s+code|SWIFT|BIC)\b"
# Form fields such as "First name: Priya". A ":" / "=" / "-" or "is" must
# follow the label, and the value must start with a capital letter.
_NAME_FIELDS = [
    ("FIRST_NAME", r"first\s+name|given\s+name|forename"),
    ("MIDDLE_NAME", r"middle\s+name"),
    ("LAST_NAME", r"last\s+name|family\s+name|surname"),
]
_NAME_VALUE = r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’-]{1,39}"
_ALIAS_LABEL = r"alias|a\.k\.a\.?|aka|also\s+known\s+as|nick\s?name"
# Answers to account-recovery questions are credentials (CCPA 1798.140(ae)(1)(B)).
_SECURITY_ANSWER_LABEL = (
    r"mother'?s\s+maiden\s+name|security\s+(?:question\s+)?answer|secret\s+answer"
    r"|memorable\s+(?:word|answer)"
)
_MONTH_NUMBERS = {
    name: number for number, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"],
        start=1,
    )
}
_DL_LABEL = r"driv(?:er'?s?|ing)\s+licen[cs]e|\bDL\b|permis\s+de\s+conduire"  # gap T87

_MARITAL_VALUES = (
    r"single|married|unmarried|never\s+married|divorced|widow(?:ed|er)?|separated"
    r"|engaged|domestic\s+partner(?:ship)?|civil\s+partnership"
)

# Format-only detections that a label-confirmed identifier overrides, e.g.
# "NHS number 943 476 5919" is not a North American phone number.
_OVERRIDABLE = {"PHONE", "PAYMENT_CARD"}


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(start < span[1] and span[0] < end for start, end in spans)


def dob_ages(value: str, today: date) -> list[int]:
    """Ages implied by a date of birth on ``today``. Numeric dates are read both
    day-first and month-first, so the result lists every valid reading."""
    readings: list[tuple[int, int, int]] = []
    if match := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value):
        readings.append((int(match[1]), int(match[2]), int(match[3])))
    elif match := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", value):
        first, second, year = int(match[1]), int(match[2]), int(match[3])
        readings += [(year, second, first), (year, first, second)]
    else:
        month = re.search(rf"(?i){_MONTH}", value)
        year_match = re.search(r"\d{4}", value)
        day = re.search(r"(?<!\d)\d{1,2}(?!\d)", value)
        if month and year_match and day:
            readings.append((int(year_match[0]), _MONTH_NUMBERS[month[0][:3].lower()],
                             int(day[0])))

    ages = []
    for year, month_number, day_number in readings:
        try:
            born = date(year, month_number, day_number)
        except ValueError:
            continue
        if born <= today:
            ages.append(today.year - year - ((today.month, today.day) < (month_number, day_number)))
    return ages


# Validation of a finding only the Broad level reports: the format and checksum
# fit, nothing says what the number is. Always for review, never evidence.
BROAD_ONLY = "broad_unlabelled_number_review"


# gap T108: how card numbers begin (ISO/IEC 7812 issuer numbers in use): Mir 2200-2204,
# Mastercard 2221-2720 and 51-55, Amex 34/37, Diners 30/36/38/39, JCB 3528-3589, Visa 4,
# Maestro 50/56-69, Discover 6011/644-649/65, UnionPay 62/81, RuPay 60/65/81/82/508/353/356,
# Troy 9792, and UATP (airline cards) 1 with 15 digits. Other numbers that pass the card
# checksum (an ID's document number, an account) are not taken for a card without a card word.
_CARD_PREFIX = re.compile(r"[2-6]|8[12]|9792")


def card_prefix(number: str) -> bool:
    """gap T108: the number begins as a card network's numbers do (spaces and dashes aside)."""
    digits = re.sub(r"[ -]", "", number)
    return _CARD_PREFIX.match(digits) is not None or (digits[:1] == "1" and len(digits) == 15)


class RuleDetector:
    # gap T41 (ABA routing), gap T52b (isbn13), gap T87 (Canada), gap T89 (Malaysia, Thailand):
    # gap T108 (a card number's issuer prefix): a new name rescans assets
    name = "rules/0.6.0"

    def __init__(self, today: date | None = None, broad: bool = False):
        self.today = today  # fixed date for tests; defaults to the scan date
        # Broad level: also report a number that passes an identifier's checksum
        # with no label next to it, for review (BROAD_ONLY). Off by default:
        # such numbers pass by chance often (docs/eval/broad-level.md).
        self.broad = broad

    def detect(self, segment: Segment) -> list[Detection]:
        text = segment.text
        today = self.today or date.today()
        results: list[Detection] = []
        claimed: list[tuple[int, int]] = []  # label-confirmed identifier spans

        def add(match: re.Match[str], entity: str, validation: str,
                group: int | str = 0) -> None:
            start, end = match.span(group)
            results.append(
                Detection(
                    segment_id=segment.id,
                    start=start,
                    end=end,
                    entity=entity,
                    detector=self.name,
                    validation=validation,
                )
            )

        patterns = [
            (
                r"(?<![\w.+-])[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
                r"@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
                r"\.[A-Za-z]{2,63}(?![\w-])",
                "EMAIL",
                "format_candidate",
            ),
            (
                r"(?<!\w)(?:\+?1[ .-]?)?(?:\([0-9]{3}\)|[0-9]{3})"
                r"[ .-][0-9]{3}[ .-][0-9]{4}(?!\d)",
                "PHONE",
                "north_american_format_candidate",
            ),
        ]

        for pattern, entity, validation in patterns:
            for match in re.finditer(pattern, text):
                add(match, entity, validation)

        for match in re.finditer(
            r"(?<![\w+])\+(?!1[ .(-]|1\d{10}(?!\d))\d{1,3}(?:[ .-]?\(?\d{1,5}\)?){2,5}"
            r"(?![\w-])",
            text,
        ):
            if 8 <= sum(char.isdigit() for char in match.group()) <= 15:
                add(match, "PHONE", "international_format_candidate")

        for match in re.finditer(
            rf"{_IN_PHONE_START}0?[6-9]\d{{4}}[ -]\d{{5}}(?![\w-])", text
        ):
            add(match, "PHONE", "india_mobile_format_candidate")

        for match in re.finditer(rf"{_IN_PHONE_START}0?[6-9]\d{{9}}(?![\w-])", text):
            if label_before(text, match.start(), _PHONE_LABEL, window=25):
                add(match, "PHONE", "india_mobile_format_and_label")

        for match in re.finditer(
            rf"{_IN_PHONE_START}0\d{{2,4}}[ -]\d{{3,4}}[ -]?\d{{4}}(?![\w-])", text
        ):
            if sum(char.isdigit() for char in match.group()) == 11:
                add(match, "PHONE", "india_landline_format_candidate")

        for match in re.finditer(r"(?<!\d)[0-9]{3}-[0-9]{2}-[0-9]{4}(?!\d)", text):
            # gap T67 (user decision 2026-11-29): only with a label just before it, as the
            # country ID rules; the shape alone is also an order or reference number's
            if not label_before(text, match.start(), _SSN_LABEL, window=40):
                continue
            area, group, serial = match.group().split("-")
            plausible = (
                area not in {"000", "666"}
                and int(area) < 900
                and group != "00"
                and serial != "0000"
            )
            add(
                match,
                "US_SSN",
                "structure_plausible_not_issuance_verified"
                if plausible
                else "invalid_structure_review_possible_ocr",
            )

        for match in re.finditer(
            r"(?i)\b(?:DOB|D\.O\.B\.?|date\s+of\s+birth|birth\s*date|born(?:\s+on)?)"
            rf"\s*(?:is\s+|[:=]\s*)?({_DATE})(?!\d)",
            text,
        ):
            add(match, "DATE_OF_BIRTH", "context_and_format_only", group=1)
            ages = dob_ages(match.group(1), today)
            if ages and max(ages) < 18:
                add(match, "CHILD_AGE", "date_of_birth_under_18", group=1)

        for pattern in (
            r"(?i)\bage[d]?\s*(?:is\s+|[:=]\s*)?(\d{1,3})(?![\d.%])"
            r"(?!\s*(?:%|percent|days?|weeks?|months?|hours?|minutes?)\b)",
            r"(?i)\b(\d{1,3})[- ](?:years?|yrs?)[- ]old\b",
        ):
            for match in re.finditer(pattern, text):
                age = int(match.group(1))
                if age <= 120:
                    if age < 18:
                        add(match, "CHILD_AGE", "age_value_under_18", group=1)
                    else:
                        add(match, "AGE", "age_value", group=1)

        for match in re.finditer(r"(?i)\b(\d{1,2})[- ]months?[- ]old\b", text):
            add(match, "CHILD_AGE", "age_value_under_18", group=1)

        for match in re.finditer(
            rf"(?<![A-Za-z])(?i:{_ALIAS_LABEL})(?![A-Za-z])\s*(?:[:=-]\s*|(?i:is)\s+)?"
            rf"({_NAME_VALUE}(?: {_NAME_VALUE})?)(?![\w'’-])",
            text,
        ):
            add(match, "ALIAS", "label_and_capitalized_token", group=1)

        for match in re.finditer(
            rf"(?i)\b(?:{_SECURITY_ANSWER_LABEL})\s*[:=]\s*([^\s,;](?:[^\n,;]{{0,38}}[^\s,;])?)",
            text,
        ):
            add(match, "SECRET", "security_question_answer", group=1)

        # An email header block (From ... Subject) marks message contents.
        for match in re.finditer(
            r"(?im)(?:^(?:From|To|Cc|Bcc|Date|Sent|Subject)[ \t]*:[^\n]*(?:\n|\Z)){3,}", text
        ):
            block = match.group()
            if re.search(r"(?im)^From[ \t]*:", block) and re.search(r"(?im)^Subject[ \t]*:", block):
                results.append(Detection(
                    segment_id=segment.id, start=match.start(),
                    end=match.start() + len(block.rstrip("\r\n")),
                    entity="COMMUNICATION_CONTENT", detector=self.name,
                    validation="email_header_block",
                ))

        for entity, label in _NAME_FIELDS:
            for match in re.finditer(
                rf"(?<![A-Za-z])(?i:{label})(?![A-Za-z])\s*(?:(?i:is)\s+|[:=-]\s*)"
                rf"({_NAME_VALUE})(?![\w'’-])",
                text,
            ):
                add(match, entity, "label_and_capitalized_token", group=1)

        for match in re.finditer(
            r"(?i)\b(?:(?:PSC|CMR|UNIT)\s+\d{1,5},?\s+BOX\s+\d{1,5},?\s+)?"
            r"(?:APO|FPO|DPO)\s+(?:AA|AE|AP)\s+\d{5}(?:-\d{4})?(?!\d)",
            text,
        ):
            add(match, "ADDRESS", "us_military_address_format")

        for entity, label in _EVENT_DATES:
            for match in re.finditer(
                rf"(?i)\b(?:{label})\s*(?:is\s+|[:=]\s*)?({_DATE})(?!\d)", text
            ):
                add(match, entity, "context_and_format_only", group=1)

        # "DOA"/"DOD" are ambiguous in prose (dead on arrival, date of death),
        # so they count only as a spreadsheet column header.
        for entity, abbreviation in _EVENT_DATE_HEADERS:
            for match in re.finditer(
                rf"(?i)\b{abbreviation}\s*:\s*({_DATE})(?!\d)", text
            ):
                if any(start <= match.start() < end for start, end in segment.label_spans):
                    add(match, entity, "column_header_and_format_only", group=1)

        for match in re.finditer(
            rf"(?i)\b(?:marital|civil)\s+status\s*(?:is\s+|[:=-]\s*)?"
            rf"({_MARITAL_VALUES})\b",
            text,
        ):
            add(match, "MARITAL_STATUS", "label_and_value_list", group=1)

        for match in re.finditer(
            r"(?<![0-9])(?:[0-9][ -]?){12,18}[0-9](?![0-9])", text
        ):
            if isbn13(match.group()) and re.search(
                    r"(?i)\bISBN(?:-13)?\s*:?\s*$", text[max(0, match.start() - 20):match.start()]):
                continue  # gap T52b: a labelled ISBN-13 (978/979, its own check digit)
            labelled = re.search(
                r"(?i)\b(card|credit|debit|pan)\b",
                text[max(0, match.start() - 40):match.start()],
            )
            if luhn(match.group()):
                # gap T108: begins as a card network's numbers do, or a card word is before it
                if labelled or card_prefix(match.group()):
                    add(match, "PAYMENT_CARD", "luhn_pass_not_issuance_verified")
                else:
                    add(match, "PAYMENT_CARD", UNKNOWN_ISSUER)
            elif labelled:
                add(match, "PAYMENT_CARD", "luhn_failed_review_possible_ocr")

        for match in re.finditer(
            r"(?<![\w/])(?:0[1-9]|1[0-2]) ?/ ?(?:20\d{2}|\d{2})(?![\w/])", text
        ):
            if label_before(text, match.start(), _EXPIRY_LABEL, window=20):
                add(match, "CARD_EXPIRY", "format_and_label_only")

        for match in re.finditer(r"(?<![\w-])\d{3,4}(?![\w-])", text):
            if label_before(text, match.start(), r"\b(?:CVV2?|CVC2?|CID|security code)\b",
                            window=20):
                add(match, "CARD_SECURITY_CODE", "format_and_label_only")

        for match in re.finditer(
            # A trailing "." ends a sentence; only ".<digit>" continues a dotted run.
            r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w|\.\d)", text
        ):
            try:
                address = ipaddress.IPv4Address(match.group())
            except ValueError:
                continue
            # A netmask is contiguous 1-bits then 0-bits (255.255.255.0).
            host_bits = int(address) ^ 0xFFFFFFFF
            if host_bits & (host_bits + 1) == 0:
                prefix = 32 - host_bits.bit_length()
                if label_before(text, match.start(), _MASK_LABEL, window=25):
                    add(match, "SUBNET_MASK", "contiguous_netmask_and_label")
                    continue
                # 255.255.255.255 (broadcast) and 0.0.0.0 need the label.
                if 8 <= prefix <= 31:
                    add(match, "SUBNET_MASK", "contiguous_netmask_format")
                    continue
            add(match, "IP_ADDRESS", "ipv4_format_valid")

        for match in re.finditer(r"(?<![\w:.])[0-9A-Fa-f:]*:[0-9A-Fa-f:]*(?![\w:])", text):
            value = match.group()
            if value.count(":") < 2 or not re.search(r"[0-9A-Fa-f]", value):
                continue
            try:
                ipaddress.IPv6Address(value)
            except ValueError:
                continue
            add(match, "IP_ADDRESS", "ipv6_format_valid")

        for match in re.finditer(
            r"(?<![\w:-])[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}"
            r"(?![\w:-])",
            text,
        ):
            add(match, "ONLINE_IDENTIFIER", "mac_address_format")

        # Cisco dot notation (001a.2b3c.4d5e). All-digit values such as
        # "2023.1104.0001" also fit, so those need a "MAC" label.
        for match in re.finditer(
            r"(?<![\w.:-])[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}(?![\w.])", text
        ):
            if re.search(r"[A-Fa-f]", match.group()) or label_before(
                text, match.start(), r"\bMAC\b", window=30
            ):
                add(match, "ONLINE_IDENTIFIER", "mac_address_format")

        for match in re.finditer(
            r"(?<![\w.-])(-?\d{1,2}\.\d{4,}) ?, ?(-?\d{1,3}\.\d{4,})(?!\w|\.\d)", text
        ):
            in_range = abs(float(match.group(1))) <= 90 and abs(float(match.group(2))) <= 180
            if in_range and label_before(text, match.start(), _GEO_LABEL, window=30):
                add(match, "PRECISE_GEOLOCATION", "coordinates_four_plus_decimals_and_label")

        for match in re.finditer(
            r"(?i)\b(password|api[_ -]?key|access[_ -]?token)\s*[:=]\s*"
            r"([^\s;,]{4,})",
            text,
        ):
            add(match, "SECRET", "credential_context_candidate", group=2)

        reported: set[tuple[str, int, int]] = set()  # gap T148: two rules, one value, once
        for rule in ID_RULES:
            for match in re.finditer(rule.pattern, text):
                if (rule.entity, *match.span()) in reported:
                    continue
                labeled = label_before(text, match.start(), rule.label)
                if rule.validate(match.group()) and (labeled or rule.standalone):
                    if rule.has_checksum:
                        validation = "checksum_pass_not_issuance_verified"
                    elif labeled:
                        validation = "structure_and_label_only"
                    else:
                        # gap T148: no label and no checksum (a known UPI handle): not evidence
                        validation = "standalone_structure_only"
                elif labeled:
                    validation = "validation_failed_review_possible_placeholder_or_ocr"
                elif self.broad and rule.has_checksum and rule.validate(match.group()):
                    validation = BROAD_ONLY
                else:
                    continue
                add(match, rule.entity, validation)
                reported.add((rule.entity, *match.span()))
                if labeled:
                    claimed.append(match.span())

        # US state licence formats, which may contain spaces ("S123 456 789 012")
        # that the generic labelled-token rule below cannot capture. Take the
        # longest run of upper-case groups that fits a known state format.
        for match in re.finditer(
            rf"(?i:{_DL_LABEL})(?i:{_SEP})(?P<value>[A-Z0-9*]+(?:[ -][A-Z0-9*]+)*)", text
        ):
            run_start = match.start("value")
            ends = [m.end() for m in re.finditer(r"[A-Z0-9*]+", match.group("value"))]
            for end in reversed(ends):
                span = (run_start, run_start + end)
                if _overlaps(span, claimed):
                    break
                value = text[span[0]:span[1]]
                if us_dl_states(value) or ca_dl_provinces(value):  # gap T87: provinces too
                    results.append(Detection(
                        segment_id=segment.id, start=span[0], end=span[1],
                        entity="DRIVERS_LICENSE", detector=self.name,
                        validation="label_and_us_state_format" if us_dl_states(value)
                        else "label_and_ca_province_format",
                    ))
                    claimed.append(span)
                    break

        for label, entity, token in LABELED_IDS:
            needs = r"[0-9._@-]" if entity == "USERNAME" else r"\d"
            pattern = (
                rf"(?i)(?<![A-Za-z])(?:{label})(?![A-Za-z]){_SEP}"
                rf"(?P<value>(?=[\w.@-]*{needs}){token})(?![A-Za-z0-9])"
            )
            for match in re.finditer(pattern, text):
                if _overlaps(match.span("value"), claimed):
                    continue
                if (
                    entity == "ACCOUNT_IDENTIFIER"
                    and match.group().lower().startswith("account")
                    and re.search(
                        _BANK_CONTEXT,
                        text[max(0, match.start() - 60):match.end() + 60],
                        re.IGNORECASE,
                    )
                ):
                    add(match, "BANK_ACCOUNT", "label_and_token_with_bank_context",
                        group="value")
                else:
                    add(match, entity, "label_and_token_only", group="value")
                claimed.append(match.span("value"))

        return [
            item
            for item in results
            if item.entity not in _OVERRIDABLE or not _overlaps((item.start, item.end), claimed)
        ]


# ---------------------------------------------------------------------------
# GLiNER2 (fastino/gliner2-privacy-filter-PII-multi) — the model provider (gap T22, T29).
# Apache 2.0, self-hosted.
# ---------------------------------------------------------------------------

# All 42 labels the model card lists, mapped to application entities. Broad
# labels stay broad: account_number/account_id/sensitive_account_id are
# ACCOUNT_IDENTIFIER (not bank account or SSN), and the dated labels are
# PRIVATE_DATE (not DATE_OF_BIRTH).
GLINER_LABELS = {
    "person": "PERSON",
    "full_name": "PERSON",
    "first_name": "FIRST_NAME",
    "middle_name": "MIDDLE_NAME",
    "last_name": "LAST_NAME",
    "date_of_birth": "DATE_OF_BIRTH",
    "email": "EMAIL",
    "phone_number": "PHONE",
    "address": "ADDRESS",
    "street_address": "ADDRESS",
    "city": "LOCATION",
    "state_or_region": "LOCATION",
    "postal_code": "POSTAL_CODE",
    "country": "LOCATION",
    "government_id": "GOVERNMENT_ID",
    "national_id_number": "GOVERNMENT_ID",
    "passport_number": "PASSPORT",
    "drivers_license_number": "DRIVERS_LICENSE",
    "license_number": "LICENSE_NUMBER",
    "tax_id": "TAX_ID",
    "tax_number": "TAX_ID",
    "bank_account": "BANK_ACCOUNT",
    "account_number": "ACCOUNT_IDENTIFIER",
    "routing_number": "ROUTING_NUMBER",
    "iban": "BANK_ACCOUNT",
    "payment_card": "PAYMENT_CARD",
    "card_number": "PAYMENT_CARD",
    "card_expiry": "CARD_EXPIRY",
    "card_cvv": "CARD_SECURITY_CODE",
    "username": "USERNAME",
    "ip_address": "IP_ADDRESS",
    "account_id": "ACCOUNT_IDENTIFIER",
    "sensitive_account_id": "ACCOUNT_IDENTIFIER",
    "password": "SECRET",
    "secret": "SECRET",
    "api_key": "SECRET",
    "access_token": "SECRET",
    "recovery_code": "SECRET",
    "sensitive_date": "PRIVATE_DATE",
    "document_date": "PRIVATE_DATE",
    "expiration_date": "PRIVATE_DATE",
    "transaction_date": "PRIVATE_DATE",
}

# Labels OUTSIDE the model's 42 trained labels (zero-shot). The model
# conditions on label text, but quality for these is unmeasured, so their
# findings carry a distinct validation value.
GLINER_SENSITIVE_LABELS = {
    "medical_condition": "MEDICAL_CONDITION",
    "medication": "MEDICATION",
    "ethnicity": "RACIAL_ETHNIC_ORIGIN",
    "religion": "RELIGIOUS_BELIEF",
    "political_affiliation": "POLITICAL_OPINION",
    "trade_union_membership": "TRADE_UNION_MEMBERSHIP",
    "sexual_orientation": "SEX_LIFE_OR_ORIENTATION",
    "biometric_data": "BIOMETRIC_DATA",
    "genetic_data": "GENETIC_DATA",
    "criminal_record": "CRIMINAL_RECORD",
    "citizenship_or_immigration_status": "CITIZENSHIP_IMMIGRATION_STATUS",
    "nationality": "NATIONAL_ORIGIN",
    "gender": "GENDER",
    "gender_identity": "GENDER_IDENTITY",
    "age": "AGE",
    "veteran_status": "VETERAN_STATUS",
    "alias": "ALIAS",
    # gap T30: the four dated labels above score an ordinary date low on this checkpoint
    # (an appointment date: 0.16-0.38); the plain label scores it 0.78-0.93. Broad on
    # purpose: a date, not a date of birth. For review only (gap T32).
    "date": "PRIVATE_DATE",
}

_GLINER_ALL = {**GLINER_LABELS, **GLINER_SENSITIVE_LABELS}


# gap T23: labels, entities and score cut-offs are configuration (model_labels.py).
DEFAULT_GLINER_LABELS = default_labels(GLINER_LABELS, GLINER_SENSITIVE_LABELS)


# gap T30: the checkpoint reports the parts of an address separately; they are put back
# together here.
_ADDRESS_PARTS = {"LOCATION", "POSTAL_CODE"}
_PART_GAP = re.compile(r"[,\s]{1,3}")


def _compose_addresses(results: list[Detection], text: str) -> list[Detection]:
    """One ADDRESS finding for a street followed by its city, region and postcode."""
    parts: dict[int, Detection] = {}
    for item in results:
        if item.entity in _ADDRESS_PARTS and (
                item.start not in parts or item.end > parts[item.start].end):
            parts[item.start] = item
    composed: list[Detection] = []
    for street in sorted((d for d in results if d.entity == "ADDRESS"),
                         key=lambda d: (d.start, -d.end)):
        if any(c.start <= street.start and street.end <= c.end for c in composed):
            continue
        used, end = [street], street.end
        while True:
            following = next((parts[at] for at in range(end + 1, end + 4)
                              if at in parts and _PART_GAP.fullmatch(text, end, at)), None)
            if following is None:
                break
            used.append(following)
            end = following.end
        if len(used) > 1:
            settled = all(d.validation in ("model_candidate", BY_CONTEXT) for d in used)
            composed.append(street.model_copy(update={
                "end": end, "score": min(d.score or 0.0 for d in used),  # model scores are set
                "validation": "model_candidate" if settled else REVIEW}))
    if not composed:
        return results
    return [d for d in results
            if not (d.entity == "ADDRESS"
                    and any(c.start <= d.start and d.end <= c.end for c in composed))] + composed


# web W35: entities that are written with digits. A model span of one of them with no digit
# at all ("Debit card" scored as a card number) is not accepted on its score; a person
# decides (NO_DIGITS). It is kept, never dropped: zero findings must not hide a miss.
DIGIT_ENTITIES = frozenset({"PAYMENT_CARD", "BANK_ACCOUNT", "ROUTING_NUMBER",
                            "CARD_SECURITY_CODE", "CARD_EXPIRY", "PHONE"})


# gap T68 (user decision 2026-11-29): a criminal record's span starts at the record, never at
# the article before it ("a 2011 conviction for assault" -> "2011 conviction for assault"), the
# boundary the gold and the training data use (gap T36). Moved by offset; nothing else changes.
ARTICLE_TRIMMED = frozenset({"CRIMINAL_RECORD"})
_LEADING_ARTICLE = re.compile(r"(?:a|an|the)\s+(?=\S)", re.IGNORECASE)


# gap T76: a tax ID's span starts at the number, never at its label ("TIN 96-2784143" ->
# "96-2784143"), the value the rules and the gold give. Only when a digit follows the label.
_LEADING_LABEL = {"TAX_ID": re.compile(
    r"(?:tax\s+(?:id(?:entification)?|number)|ITIN|TIN|EIN)\s*(?:no\.?|number|#)?\s*[:#.\-]?\s*(?=\d)",
    re.IGNORECASE)}


def _trim_articles(results: list[Detection], text: str) -> list[Detection]:
    trimmed = []
    for item in results:
        lead = (_LEADING_ARTICLE.match(text, item.start, item.end)
                if item.entity in ARTICLE_TRIMMED else None)
        if item.entity in _LEADING_LABEL:  # gap T76
            lead = _LEADING_LABEL[item.entity].match(text, item.start, item.end)
        trimmed.append(item.model_copy(update={"start": lead.end()}) if lead and lead.end() < item.end else item)
    return trimmed


def _needs_digits(results: list[Detection], text: str) -> list[Detection]:
    return [item.model_copy(update={"validation": NO_DIGITS})
            if item.entity in DIGIT_ENTITIES
            and not any(ch.isdigit() for ch in text[item.start:item.end]) else item
            for item in results]


# A narrower entity -> the broader ones the model also reports on the same span (see detect).
BROADER = {"DATE_OF_BIRTH": ("PRIVATE_DATE",),
           "CARD_EXPIRY": ("PRIVATE_DATE",), "CARD_SECURITY_CODE": ("SECRET",)}  # gap T77


# gap T77: a name is not evidence of a special category. The fine-tuned model (lora-6) also read
# a surname it found as a last name ("Iyer") as an ethnicity; a special-category finding inside
# a name the model is at least as sure of is dropped, the name kept (a generic identifier is never
# labelled as GDPR Article 9 data). Where the model is surer of the special category, both stay.
NAME_ENTITIES = frozenset({"PERSON", "FIRST_NAME", "MIDDLE_NAME", "LAST_NAME"})
READ_FROM_NAMES = frozenset({"RACIAL_ETHNIC_ORIGIN", "RELIGIOUS_BELIEF", "POLITICAL_OPINION",
                             "SEX_LIFE_OR_ORIENTATION", "TRADE_UNION_MEMBERSHIP"})


def _names_are_not_categories(results: list[Detection]) -> list[Detection]:
    names = [d for d in results if d.entity in NAME_ENTITIES]
    return [d for d in results
            if not (d.entity in READ_FROM_NAMES
                    and any(n.start <= d.start and d.end <= n.end
                            and (n.score or 0.0) >= (d.score or 0.0) for n in names))]


# gap T81: a date never holds an "@". Fine-tuned runs (lora-6 seed 3, lora-8) read a whole email
# address as a date in the review band; such a date finding is dropped. The email itself is
# still found (the email rule and the model's own email label), so nothing is hidden.
DATE_ENTITIES = frozenset({"PRIVATE_DATE", "DATE_OF_BIRTH"})


def _dates_are_not_emails(results: list[Detection], text: str) -> list[Detection]:
    return [d for d in results
            if not (d.entity in DATE_ENTITIES and "@" in text[d.start:d.end])]


# gap T109: on a licence the model (lora-10) gave a given name as a first name and, on the same
# span, as a middle name. A middle name on exactly the span of a first or last name the model is
# at least as sure of is dropped; where it is surer of the middle name, both stay.
GIVEN_OR_FAMILY = frozenset({"FIRST_NAME", "LAST_NAME"})


def _middle_names_not_repeated(results: list[Detection]) -> list[Detection]:
    names: dict[tuple[int, int], float] = {}
    for d in results:
        if d.entity in GIVEN_OR_FAMILY:
            names[(d.start, d.end)] = max(names.get((d.start, d.end), -1.0), d.score or 0.0)
    return [d for d in results
            if not (d.entity == "MIDDLE_NAME"
                    and names.get((d.start, d.end), -1.0) >= (d.score or 0.0))]


# gap T110 (the user, 2026-12-03: "Licence layout rule"): the model reads a surname that is
# also a word ("SAMPLE" on the specimen licences) as the word, and loses a surname with OCR marks
# after it ("OKAFOR m\u201d \u00a2"). On a text where the model found a licence number and a date of
# birth, the capitals at the start of the line above a given name that begins its line (after
# field number 2, if any; field 1 stripped from the surname's line) are a last name, for review
# only (LICENCE_LAYOUT, never accepted on its own). Card words are never a surname; a span the
# model already gave as something else is left as it is.
LICENCE_NUMBERS = frozenset({"DRIVERS_LICENSE", "LICENSE_NUMBER"})
CARD_WORDS = frozenset({
    "DL", "DLN", "LIC", "NO", "DOB", "ISS", "EXP", "CLASS", "SEX", "HGT", "WGT", "EYES", "HAIR",
    "END", "RESTR", "NONE", "USA", "DRIVER", "DRIVERS", "DRIVER'S", "LICENSE", "LICENCE", "ID",
    "CARD", "REAL", "DD", "AUTO", "IDENTIFICATION", "STATE", "DEPARTMENT", "MOTOR", "VEHICLES",
    "GENDER", "DONOR", "VETERAN"})
_GIVEN_START = re.compile(r"(?:2[,.]?)?[ \t]*")
_SURNAME = re.compile(r"[ \t]*(?:1[,.]?[ \t]*)?([A-Z][A-Z'-]+(?:[ \t]+[A-Z][A-Z'-]+)*)")
_CAPITALS = re.compile(r"[A-Z][A-Z'-]+")


def _licence_surnames(results: list[Detection], text: str, segment_id: str,
                      detector: str) -> list[Detection]:
    entities = {d.entity for d in results}
    if "DATE_OF_BIRTH" not in entities or not entities & LICENCE_NUMBERS:
        return results
    added: list[Detection] = []
    for given in (d for d in results if d.entity == "FIRST_NAME"):
        line_start = text.rfind("\n", 0, given.start) + 1
        if not _GIVEN_START.fullmatch(text, line_start, given.start):
            continue
        above_end = len(text[:line_start].rstrip())
        above_start = text.rfind("\n", 0, above_end) + 1
        match = _SURNAME.match(text, above_start, above_end)
        if match is None:
            continue
        kept = []  # the leading words that are not card words
        for word in _CAPITALS.finditer(text, match.start(1), match.end(1)):
            if word.group() in CARD_WORDS:
                break
            kept.append(word)
        if not kept:
            continue
        start, end = kept[0].start(), kept[-1].end()
        if any(d.start < end and start < d.end for d in results + added):
            continue  # the model gave it already (as a name or as something else)
        added.append(Detection(segment_id=segment_id, start=start, end=end, entity="LAST_NAME",
                               detector=detector, validation=LICENCE_LAYOUT))
    return results + added


class GLiNER2Detector:
    # 2.2.0: number-type spans without a digit need review (web W35); 2.3.0: a criminal record's
    # leading article is not part of it (gap T68); 2.4.0: nor a tax ID's label (gap T76);
    # 2.5.0: a name is not read as a special category, a card expiry as a date or a security
    # code as a secret (gap T77); 2.6.0: a span holding "@" is not a date (gap T81); 2.7.0: a
    # middle name is not the first or last name's span again (gap T109); 2.8.0: a licence's
    # surname from its layout, for review (gap T110)
    name = "gliner2/2.8.0"
    labels: tuple[ModelLabel, ...] = DEFAULT_GLINER_LABELS

    def __init__(self, model_path: str, labels: tuple[ModelLabel, ...] | None = None,
                 adapter_path: str | None = None, device: str = "cpu"):
        if labels is not None:
            self.labels = labels
        # A different label configuration gives different findings: it is part of the name.
        self.name = f"{type(self).name}+labels@{labels_hash(self.labels)[:12]}"
        directory = Path(model_path).resolve()
        if not directory.is_dir():
            raise ScanError("local_model_directory_missing")
        # gap T28c: a LoRA adapter trained with `privacy-scan train`. Its weights are part
        # of the name too: results say which adapter made them.
        adapter = Path(adapter_path).resolve() if adapter_path else None
        if adapter is not None:
            weights = adapter / "adapter_model.safetensors"
            if not weights.is_file():
                raise ScanError("local_adapter_directory_missing")
            self.name += f"+adapter@{hashlib.sha256(weights.read_bytes()).hexdigest()[:12]}"

        try:
            from gliner2 import AutoExtractor

            self.model = AutoExtractor.from_pretrained(
                str(directory),
                local_files_only=True,
            )
            if adapter is not None:
                self.model.load_adapter(str(adapter))
            if device != "cpu":  # gap T51e: a GPU when one is available (providers.py)
                self.model.to(device)
            self.device = device  # scan_config_hash: a new device rescans (/review of PR #8)
            self.model.eval()
        except Exception as exc:
            raise ScanError("local_model_load_failed") from exc

    def detect(self, segment: Segment) -> list[Detection]:
        import torch

        results: list[Detection] = []
        words = list(re.finditer(r"\S+", segment.text))
        config = {item.label: item for item in self.labels}
        # The model is asked for everything down to the lowest review cut-off; each
        # label's own cut-offs are applied below. Descriptions go with the label.
        floor = min(item.review_threshold for item in self.labels)
        asked: dict[str, dict[str, str]] | list[str]
        if any(item.description for item in self.labels):
            asked = {item.label: {"description": item.description} if item.description else {}
                     for item in self.labels}
        else:
            asked = list(config)

        # Overlapping windows avoid silently truncating long documents.
        for index in range(0, len(words), 240):
            window = words[index:index + 280]
            base = window[0].start()
            text = segment.text[base:window[-1].end()]

            with torch.inference_mode():
                output = self.model.extract_entities(
                    text,
                    asked,
                    threshold=floor,
                    include_confidence=True,
                    include_spans=True,
                )

            entities = output.get("entities")
            if not isinstance(entities, dict):
                raise ScanError("model_output_contract_changed")

            for label, values in entities.items():
                if label not in config or not isinstance(values, list):
                    raise ScanError("model_output_contract_changed")

                for item in values:
                    if not isinstance(item, dict):
                        raise ScanError("model_span_contract_changed")

                    start, end = item.get("start"), item.get("end")
                    value, confidence = item.get("text"), item.get("confidence")

                    if (
                        type(start) is not int
                        or type(end) is not int
                        or not 0 <= start < end <= len(text)
                        or text[start:end] != value
                        or not isinstance(confidence, (int, float))
                    ):
                        raise ScanError("model_span_contract_changed")

                    chosen = config[label]
                    if confidence < chosen.review_threshold:
                        continue
                    if chosen.review_only:
                        validation = REVIEW  # gap T32: never accepted on its own score
                    elif confidence < chosen.threshold:
                        # gap T25: words near the span raise or lower a review-band score.
                        adjusted = confidence + context_adjustment(
                            segment.text, base + start, base + end,
                            chosen.context_positive, chosen.context_negative)
                        if adjusted < chosen.review_threshold:
                            continue
                        validation = BY_CONTEXT if adjusted >= chosen.threshold else REVIEW
                    elif chosen.trained:
                        validation = "model_candidate"
                    else:
                        validation = "model_candidate_label_outside_training_set"

                    results.append(
                        Detection(
                            segment_id=segment.id,
                            start=base + start,
                            end=base + end,
                            entity=chosen.entity,
                            detector=self.name,
                            score=float(confidence),
                            score_kind="model_score_not_calibrated_probability",
                            validation=validation,
                        )
                    )

        results = _trim_articles(results, segment.text)  # gap T68
        # gap T30: several labels of one entity often score the same span. One finding is
        # kept: an accepted one before one for review, then the higher score.
        best: dict[tuple[int, int, str], Detection] = {}
        for item in results:
            key = (item.start, item.end, item.entity)
            rank = (item.validation != REVIEW, item.score)
            if key not in best or rank > (best[key].validation != REVIEW, best[key].score):
                best[key] = item
        results = list(best.values())
        # The plain date label also fires on a date of birth (and, gap T77, on a card's expiry;
        # the secret label on its security code). Where the narrower finding on the same span
        # scores at least as high, it alone is kept; where the model is less sure of it, both
        # are (the narrower one is never dropped).
        narrow: dict[tuple[int, int, str], float] = {}
        for item in results:
            for broad in BROADER.get(item.entity, ()):
                key = (item.start, item.end, broad)
                narrow[key] = max(narrow.get(key, -1.0), item.score or 0.0)
        results = [item for item in results
                   if narrow.get((item.start, item.end, item.entity), -1.0) < (item.score or 0.0)]
        results = _names_are_not_categories(results)  # gap T77
        results = _dates_are_not_emails(results, segment.text)  # gap T81
        results = _middle_names_not_repeated(results)  # gap T109
        results = _licence_surnames(results, segment.text, segment.id, self.name)  # gap T110
        return _needs_digits(_compose_addresses(results, segment.text), segment.text)
