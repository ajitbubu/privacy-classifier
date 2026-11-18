"""Entity detection.

Two kinds of detectors:

- ``RuleDetector``: deterministic regex + validators. Always active.
- Model adapters (``OpenAIPrivacyDetector``, ``GLiNER2Detector``): optional,
  loaded from a local model directory chosen via ``PII_NER_PROVIDER``.

All detectors return spans with EXACT Python character offsets relative to the
segment text. Never reconstruct spans with ``text.find()``.
"""

import ipaddress
import json
import math
import re
from datetime import date
from pathlib import Path
from typing import Protocol

from .identifiers import ID_RULES, label_before, us_dl_states
from .model_labels import ModelLabel, default_labels, labels_hash
from .resolve import BY_CONTEXT, REVIEW, context_adjustment
from .schema import Detection, ScanError, Segment


class Detector(Protocol):
    """Common contract implemented by every detector provider."""

    name: str

    def detect(self, segment: Segment) -> list[Detection]:
        ...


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
_SEP = r"(?:\s+(?:number|identifier|num|no\.?|id|code)\b)?(?:\s+is\b)?[\s:#=-]*"
_TOKEN = r"[A-Za-z0-9](?:[A-Za-z0-9-]{1,30}[A-Za-z0-9])"

# Identifiers with no fixed format, found only by the label in front of them.
# Order matters: an earlier rule claims its span ("bank account" before the
# bare "account"). Tokens must contain a digit (usernames: a digit or . _ @ -).
LABELED_IDS = [
    (r"passport", "PASSPORT", _TOKEN),
    (r"driver'?s?\s+licen[cs]e|driving\s+licen[cs]e", "DRIVERS_LICENSE", _TOKEN),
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
    (r"bank\s+account", "BANK_ACCOUNT", _TOKEN),
    (r"tax\s+(?:id|number)|TIN|EIN|ITIN", "TAX_ID", _TOKEN),
    (r"patient\s+account|PAC", "PATIENT_ACCOUNT_NUMBER", _TOKEN),
    (r"(?:customer|client|user)\s+id|account", "ACCOUNT_IDENTIFIER", _TOKEN),
    (r"(?:cookie|device|advertising|session)\s+id|IDFA|GAID|RFID(?:\s+tag)?|EPC",
     "ONLINE_IDENTIFIER", _TOKEN),
    (r"user\s*name", "USERNAME", r"[A-Za-z0-9][A-Za-z0-9._@-]{1,62}[A-Za-z0-9]"),
    (r"post\s*code|postal\s+code|zip(?:\s+code)?|pin\s*code", "POSTAL_CODE",
     r"[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}|\d{5}(?:-\d{4})?|[A-Z]\d[A-Z] ?\d[A-Z]\d|\d{6}"),
]

_EXPIRY_LABEL = r"\b(?:exp(?:iry|iration|ires)?|valid\s+(?:thru|through|until))\b"
_GEO_LABEL = r"\b(?:gps|geo\w*|location|coordinates?|lat(?:itude)?|lon(?:gitude)?)\b"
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
_DL_LABEL = r"driv(?:er'?s?|ing)\s+licen[cs]e|\bDL\b"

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
        year = re.search(r"\d{4}", value)
        day = re.search(r"(?<!\d)\d{1,2}(?!\d)", value)
        if month and year and day:
            readings.append((int(year[0]), _MONTH_NUMBERS[month[0][:3].lower()], int(day[0])))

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


class RuleDetector:
    name = "rules/0.3.0"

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

        def add(match, entity: str, validation: str, group: int | str = 0):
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
            if luhn(match.group()):
                add(match, "PAYMENT_CARD", "luhn_pass_not_issuance_verified")
            elif re.search(
                r"(?i)\b(card|credit|debit|pan)\b",
                text[max(0, match.start() - 40):match.start()],
            ):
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

        for rule in ID_RULES:
            for match in re.finditer(rule.pattern, text):
                labeled = label_before(text, match.start(), rule.label)
                if rule.validate(match.group()) and (labeled or rule.standalone):
                    validation = (
                        "checksum_pass_not_issuance_verified"
                        if rule.has_checksum
                        else "structure_and_label_only"
                    )
                elif labeled:
                    validation = "validation_failed_review_possible_placeholder_or_ocr"
                elif self.broad and rule.has_checksum and rule.validate(match.group()):
                    validation = BROAD_ONLY
                else:
                    continue
                add(match, rule.entity, validation)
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
                if us_dl_states(text[span[0]:span[1]]):
                    results.append(Detection(
                        segment_id=segment.id, start=span[0], end=span[1],
                        entity="DRIVERS_LICENSE", detector=self.name,
                        validation="label_and_us_state_format",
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
# OpenAI Privacy Filter (openai/privacy-filter) — ALTERNATIVE provider.
# Apache 2.0, self-hosted. No OpenAI API key or paid service is required.
# Model card: https://huggingface.co/openai/privacy-filter
# ---------------------------------------------------------------------------

# Native OPF categories -> application entities. The native categories are
# BROAD by design; do NOT invent finer subtypes (e.g. treat a private_date as
# a date of birth, or an account_number as an SSN) without added evidence.
OPF_LABELS = {
    "private_person": "PERSON",
    "private_address": "ADDRESS",
    "private_email": "EMAIL",
    "private_phone": "PHONE",
    "private_url": "PRIVATE_URL",
    "private_date": "PRIVATE_DATE",
    "account_number": "ACCOUNT_IDENTIFIER",
    "secret": "SECRET",
}


def _opf_entity_from_tag(tag: str) -> str | None:
    """Map a BIOES tag like 'B-private_person' to an application entity."""
    label = tag[2:] if len(tag) > 2 and tag[1] == "-" and tag[0] in "BIES" else tag
    label = label.lower()
    for native, entity in OPF_LABELS.items():
        if label == native or label.startswith(native):
            return entity
    return None


def _decode_opf_spans(
    offsets: list[tuple[int, int]], tags: list[str], text: str
) -> list[tuple[str, int, int]]:
    """Decode per-token BIOES tags into (entity, start, end) character spans.

    B/S start a new span, E/S close it, I continues it. Offsets come from the
    tokenizer; byte-level BPE offsets can include a leading space, so each span
    is trimmed of surrounding whitespace by index (never by searching text).
    """
    spans: list[tuple[str, int, int]] = []
    current: list | None = None  # [entity, start, end]

    def flush():
        nonlocal current
        if current is not None:
            entity, start, end = current
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            if start < end:
                spans.append((entity, start, end))
        current = None

    for (token_start, token_end), tag in zip(offsets, tags):
        if token_start == token_end:
            continue  # special token

        entity = _opf_entity_from_tag(tag)
        if entity is None:
            flush()
            continue

        prefix = tag[0] if len(tag) > 2 and tag[1] == "-" else ""
        if current is None or prefix in ("B", "S") or current[0] != entity:
            flush()
            current = [entity, token_start, token_end]
        else:
            current[2] = token_end

        if prefix in ("E", "S"):
            flush()

    flush()
    return spans


# transformers uses a huge sentinel (int(1e30)) when model_max_length is unset.
_UNSET_MAX_LENGTH = 1_000_000_000


def _context_limit(tokenizer, config) -> int:
    """Return the max token count the model accepts; fail if it is unknown."""
    limits = []
    tokenizer_limit = getattr(tokenizer, "model_max_length", None)
    if isinstance(tokenizer_limit, int) and 0 < tokenizer_limit < _UNSET_MAX_LENGTH:
        limits.append(tokenizer_limit)
    position_limit = getattr(config, "max_position_embeddings", None)
    if isinstance(position_limit, int) and position_limit > 0:
        limits.append(position_limit)
    if not limits:
        raise ScanError("model_context_length_unknown")
    return min(limits)


# Constrained BIOES Viterbi decoding, following the rules of the official runtime
# (openai/privacy-filter, opf/_core/decoding.py, Apache-2.0). Unlike that runtime,
# every degenerate case raises instead of falling back to argmax or zero biases.
VITERBI_CALIBRATION_FILE = "viterbi_calibration.json"
VITERBI_BIAS_KEYS = (
    "transition_bias_background_stay",
    "transition_bias_background_to_start",
    "transition_bias_inside_to_continue",
    "transition_bias_inside_to_end",
    "transition_bias_end_to_background",
    "transition_bias_end_to_start",
)
_FORBIDDEN = -1e9


def _load_viterbi_biases(path: Path) -> dict[str, float]:
    """Read the default operating point's transition biases; fail if absent or malformed."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ScanError("viterbi_calibration_missing") from None
    except (OSError, ValueError):
        raise ScanError("viterbi_calibration_invalid") from None

    try:
        biases = payload["operating_points"]["default"]["biases"]
    except (KeyError, TypeError):
        raise ScanError("viterbi_calibration_invalid") from None
    if not isinstance(biases, dict) or set(biases) != set(VITERBI_BIAS_KEYS):
        raise ScanError("viterbi_calibration_invalid")

    resolved = {}
    for key in VITERBI_BIAS_KEYS:
        value = biases[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ScanError("viterbi_calibration_invalid")
        if not math.isfinite(value):
            raise ScanError("viterbi_calibration_invalid")
        resolved[key] = float(value)
    return resolved


def _parse_bioes(label: str) -> tuple[str, str | None]:
    """Split 'B-private_email' into ('B', 'private_email'); 'O' into ('O', None)."""
    if label == "O":
        return "O", None
    if len(label) > 2 and label[0] in "BIES" and label[1] == "-":
        return label[0], label[2:]
    raise ScanError("model_label_space_unexpected")


def _viterbi_tables(
    labels: list[str], biases: dict[str, float]
) -> tuple[list[float], list[float], list[list[float]]]:
    """Build start, end and transition scores; forbidden moves get _FORBIDDEN."""
    parsed = [_parse_bioes(label) for label in labels]
    if ("O", None) not in parsed:
        raise ScanError("model_label_space_unexpected")

    start = [0.0 if tag in "OBS" else _FORBIDDEN for tag, _ in parsed]
    end = [0.0 if tag in "OES" else _FORBIDDEN for tag, _ in parsed]
    transitions = [[_FORBIDDEN] * len(parsed) for _ in parsed]

    for i, (prev_tag, prev_span) in enumerate(parsed):
        for j, (next_tag, next_span) in enumerate(parsed):
            if prev_tag in "OES":
                if next_tag == "O":
                    key = (
                        "transition_bias_background_stay"
                        if prev_tag == "O"
                        else "transition_bias_end_to_background"
                    )
                elif next_tag in "BS":
                    key = (
                        "transition_bias_background_to_start"
                        if prev_tag == "O"
                        else "transition_bias_end_to_start"
                    )
                else:
                    continue
            elif next_tag in "IE" and next_span == prev_span:  # prev is B or I
                key = (
                    "transition_bias_inside_to_continue"
                    if next_tag == "I"
                    else "transition_bias_inside_to_end"
                )
            else:
                continue
            transitions[i][j] = biases[key]

    return start, end, transitions


def _viterbi_decode(token_logprobs, start, end, transitions) -> list[int]:
    """Best valid label path for a [seq_len, num_labels] log-prob tensor."""
    scores = token_logprobs[0] + start
    backpointers = []
    for position in range(1, token_logprobs.shape[0]):
        best, best_prev = (scores.unsqueeze(1) + transitions).max(dim=0)
        scores = best + token_logprobs[position]
        backpointers.append(best_prev)
    scores = scores + end

    best_score = scores.max()
    if not bool(best_score.isfinite()) or float(best_score) <= _FORBIDDEN / 2:
        raise ScanError("viterbi_no_valid_path")

    path = [int(scores.argmax())]
    for best_prev in reversed(backpointers):
        path.append(int(best_prev[path[-1]]))
    return path[::-1]


class OpenAIPrivacyDetector:
    """Adapter for a locally downloaded openai/privacy-filter checkpoint.

    Loads the checkpoint from a local directory only (no network at scan
    time). Per-token log-probabilities are decoded with constrained BIOES
    Viterbi using the checkpoint's own viterbi_calibration.json, then mapped
    to character spans through tokenizer offset mappings.

    IMPORTANT: validate this adapter against the exact checkpoint revision
    you download (see tests/test_model_integration.py) — never guess spans.
    """

    # Decoding method is part of the name so results show how spans were decoded.
    name = "openai_privacy_filter/local-viterbi"

    def __init__(self, model_path: str, device: str = "cpu"):
        directory = Path(model_path).resolve()
        if not directory.is_dir():
            raise ScanError("local_model_directory_missing")

        try:
            from transformers import (
                AutoConfig,
                AutoModelForTokenClassification,
                AutoTokenizer,
            )

            self.tokenizer = AutoTokenizer.from_pretrained(
                str(directory), local_files_only=True
            )
            self.model = AutoModelForTokenClassification.from_pretrained(
                str(directory), local_files_only=True
            )
            self.config = AutoConfig.from_pretrained(
                str(directory), local_files_only=True
            )
            self.device = device
            self.model.to(device)
            self.model.eval()

            id2label = dict(self.config.id2label or {})
            if not id2label:
                raise ScanError("model_missing_label_mapping")
            if set(id2label) != set(range(len(id2label))):
                raise ScanError("model_label_space_unexpected")
            self.max_tokens = _context_limit(self.tokenizer, self.config)

            import torch

            self.labels = [str(id2label[index]) for index in range(len(id2label))]
            biases = _load_viterbi_biases(directory / VITERBI_CALIBRATION_FILE)
            self.viterbi = tuple(
                torch.tensor(table, dtype=torch.float32)
                for table in _viterbi_tables(self.labels, biases)
            )
        except ScanError:
            raise
        except Exception as exc:
            raise ScanError("local_model_load_failed") from exc

    def detect(self, segment: Segment) -> list[Detection]:
        text = segment.text
        results: list[Detection] = []

        # Chunk on whitespace so every token boundary is a real word boundary.
        words = list(re.finditer(r"\S+", text))
        if not words:
            return results

        max_words = 200

        for base in range(0, len(words), max_words):
            window = words[base:base + max_words]
            window_start = window[0].start()
            window_text = text[window_start:window[-1].end()]

            # Never truncate: tokens past the limit would get no prediction.
            encoded = self.tokenizer(
                window_text,
                return_offsets_mapping=True,
                return_tensors="pt",
                truncation=False,
            )
            if len(encoded["input_ids"][0]) > self.max_tokens:
                raise ScanError("model_input_exceeds_context")

            import torch

            offsets = encoded.pop("offset_mapping")[0].tolist()
            encoded = {k: v.to(self.device) for k, v in encoded.items()}

            with torch.inference_mode():
                logits = self.model(**encoded).logits[0]

            if logits.ndim != 2 or logits.shape[-1] != len(self.labels):
                raise ScanError("model_output_contract_changed")
            logprobs = torch.log_softmax(logits.float().cpu(), dim=-1)
            predictions = _viterbi_decode(logprobs, *self.viterbi)
            tags = [self.labels[p] for p in predictions]

            for entity, start, end in _decode_opf_spans(offsets, tags, window_text):
                results.append(
                    Detection(
                        segment_id=segment.id,
                        start=window_start + start,
                        end=window_start + end,
                        entity=entity,
                        detector=self.name,
                        validation="model_candidate",
                    )
                )

        # Validate every span against the source text before returning.
        for detection in results:
            if (
                not 0 <= detection.start < detection.end <= len(text)
                or not text[detection.start:detection.end].strip()
            ):
                raise ScanError("model_span_contract_changed")

        return results


# ---------------------------------------------------------------------------
# GLiNER2 (fastino/gliner2-privacy-filter-PII-multi) — DEFAULT model provider (gap T22).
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
}

_GLINER_ALL = {**GLINER_LABELS, **GLINER_SENSITIVE_LABELS}


# gap T23: labels, entities and score cut-offs are configuration (model_labels.py).
DEFAULT_GLINER_LABELS = default_labels(GLINER_LABELS, GLINER_SENSITIVE_LABELS)


class GLiNER2Detector:
    name = "gliner2/2.1.0"
    labels: tuple[ModelLabel, ...] = DEFAULT_GLINER_LABELS

    def __init__(self, model_path: str, labels: tuple[ModelLabel, ...] | None = None):
        if labels is not None:
            self.labels = labels
        # A different label configuration gives different findings: it is part of the name.
        self.name = f"{type(self).name}+labels@{labels_hash(self.labels)[:12]}"
        directory = Path(model_path).resolve()
        if not directory.is_dir():
            raise ScanError("local_model_directory_missing")

        try:
            from gliner2 import AutoExtractor

            self.model = AutoExtractor.from_pretrained(
                str(directory),
                local_files_only=True,
            )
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
                    if confidence < chosen.threshold:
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

        return results


class CombinedDetector:
    """Runs several model detectors; each finding keeps its own detector name.

    If any detector fails, the scan fails: no partial or silent fallback.
    """

    def __init__(self, *detectors: Detector):
        self.detectors = detectors
        self.name = "+".join(detector.name for detector in detectors)

    def detect(self, segment: Segment) -> list[Detection]:
        return [item for detector in self.detectors for item in detector.detect(segment)]
