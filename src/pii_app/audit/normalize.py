"""Per-entity value normalization applied before fingerprinting.

Two spellings of one identifier must fingerprint identically: "1234 5678 9012"
and "123456789012" are the same Aadhaar number. Every entity in
policy.ENTITY_TRAITS has an explicit rule here (enforced by a test), so a new
entity cannot silently fall through to an unintended rule.

Bump NORMALIZATION_VERSION whenever any rule changes: stored fingerprints record
the version that produced them, and a change requires re-reading sources.
"""

import re
import unicodedata

from ..schema import ScanError

NORMALIZATION_VERSION = "1"

_SPACE = re.compile(r"\s+")
_CODE_SEPARATORS = re.compile(r"[\s\-./]+")
_NON_DIGIT = re.compile(r"\D")


def _nfkc(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def text(value: str) -> str:
    """Free text (names, places, categories): case- and spacing-insensitive."""
    return _SPACE.sub(" ", _nfkc(value)).casefold()


def code(value: str) -> str:
    """Alphanumeric identifiers: separators and case are formatting, not identity."""
    return _CODE_SEPARATORS.sub("", _nfkc(value)).upper()


def digits(value: str) -> str:
    """Numeric identifiers: only the digits identify the value."""
    return _NON_DIGIT.sub("", _nfkc(value))


def email(value: str) -> str:
    return _nfkc(value).lower()


def phone(value: str) -> str:
    """Digits only; Indian mobile numbers become +91 E.164 so the 10-digit,
    0-prefixed and 91-prefixed spellings match."""
    number = digits(value)
    if len(number) == 11 and number.startswith("0") and number[1] in "6789":
        number = number[1:]
    if len(number) == 10 and number[0] in "6789":
        return "+91" + number
    if len(number) == 12 and number.startswith("91") and number[2] in "6789":
        return "+" + number
    return number


def compact(value: str) -> str:
    """Network-style identifiers (IP, subnet, usernames): case-insensitive, no spaces."""
    return _SPACE.sub("", _nfkc(value)).lower()


def exact(value: str) -> str:
    """Case-sensitive values (secrets, URLs): only Unicode form and edges normalized."""
    return _nfkc(value)



def health_card(value: str) -> str:
    """gap T87 (final review): a numeric card (OHIP, BC, Alberta) is its digits, so an Ontario
    version code ("-AB") never splits one card's identity; a Quebec card keeps its letters."""
    compact = _CODE_SEPARATORS.sub("", _nfkc(value)).upper()
    return digits(value) if compact[:1].isdigit() else compact

RULES = {
    # Numeric identifiers
    "AU_MEDICARE_NUMBER": digits,
    "BR_CPF": digits,
    "CA_SIN": digits,
    "CA_HEALTH_CARD": health_card,  # gap T87
    "MY_NRIC": digits,  # gap T89
    "TH_NATIONAL_ID": digits,  # gap T89
    "CARD_SECURITY_CODE": digits,
    "DEVICE_IMEI": digits,
    "IN_AADHAAR": digits,
    "IN_ABHA": digits,
    "IN_CKYC": digits,
    "IN_UAN": digits,
    "IN_MMID": digits,  # gap T148
    "JP_MY_NUMBER": digits,
    "PAYMENT_CARD": digits,
    "ROUTING_NUMBER": digits,
    "UK_NHS_NUMBER": digits,
    "US_SSN": digits,
    # Alphanumeric identifiers
    "ACCOUNT_IDENTIFIER": code,
    "BANK_ACCOUNT": code,
    "BIRTH_CERTIFICATE_NUMBER": code,
    "CARD_EXPIRY": code,
    "DRIVERS_LICENSE": code,
    "EMPLOYEE_ID": code,
    "GOVERNMENT_ID": code,
    "INSURANCE_ID": code,
    "IN_PAN": code,
    "IN_VOTER_ID": code,
    "IN_GSTIN": code,
    "IN_RATION_CARD": code,
    "LICENSE_NUMBER": code,
    "MEDICAL_RECORD_NUMBER": code,
    "PASSPORT": code,
    "PATIENT_ACCOUNT_NUMBER": code,
    "POSTAL_CODE": code,
    "SG_NRIC": code,
    "TAX_ID": code,
    "UK_NATIONAL_INSURANCE_NUMBER": code,
    "VEHICLE_ID": code,
    "WORK_PERMIT_NUMBER": code,
    # Contact and network
    "EMAIL": email,
    "IN_UPI_ID": email,
    "PHONE": phone,
    "IP_ADDRESS": compact,
    "SUBNET_MASK": compact,
    "USERNAME": compact,
    "ONLINE_IDENTIFIER": compact,
    "PRIVATE_URL": exact,
    "SECRET": exact,
    # Names, places, dates and categories
    "ADDRESS": text,
    "AGE": text,
    "ALIAS": text,
    "BIOMETRIC_DATA": text,
    "CHILD_AGE": text,
    "CITIZENSHIP_IMMIGRATION_STATUS": text,
    "COMMUNICATION_CONTENT": text,
    "CRIMINAL_RECORD": text,
    "DATE_OF_ADMISSION": text,
    "DATE_OF_BIRTH": text,
    "DATE_OF_DISCHARGE": text,
    "FINANCIAL_DETAILS": text,
    "FIRST_NAME": text,
    "GENDER": text,
    "GENDER_IDENTITY": text,
    "GENETIC_DATA": text,
    "HEALTH_DATA": text,
    "LAST_NAME": text,
    "LOCATION": text,
    "MARITAL_STATUS": text,
    "MEDICAL_CONDITION": text,
    "MEDICATION": text,
    "MIDDLE_NAME": text,
    "NATIONAL_ORIGIN": text,
    "NEURAL_DATA": text,
    "PERSON": text,
    "POLITICAL_OPINION": text,
    "PRECISE_GEOLOCATION": text,
    "PRIVATE_DATE": text,
    "RACIAL_ETHNIC_ORIGIN": text,
    "RELIGIOUS_BELIEF": text,
    "SEX_LIFE_OR_ORIENTATION": text,
    "TRADE_UNION_MEMBERSHIP": text,
    "VETERAN_STATUS": text,
}


def normalize(entity: str, value: str) -> str:
    """Return the identity form of a detected value. Fails explicitly for an
    entity without a rule, and falls back to text() when a rule would erase the
    whole value (so distinct values never collapse to one empty identity)."""
    rule = RULES.get(entity)
    if rule is None and entity.startswith("CUSTOM_"):
        rule = code  # user-dictionary identifiers
    if rule is None:
        raise ScanError("normalization_rule_missing")
    result = rule(value)
    return result if result else text(value)
