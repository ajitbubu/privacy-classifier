"""Data-type catalog for the UI: plain names, groups and regulation packs.

One entry per detector entity in policy.ENTITY_TRAITS (a test fails when the
two drift). Packs are derived from policy.RULES, so a pack only switches on
entities that policy already maps to that framework. Packs are a starting
point for what to look for, not a statement that a law applies.

Masked examples are invented and already masked; they never come from a scan.
"""

from typing import Any

from ..detectors.dictionary import CUSTOM_ENTITY
from .policy import ENTITY_TRAITS, FRAMEWORKS, POLICY_VERSION, RULES, classify

# Display groups in the order the UI shows them.
CATEGORIES: list[tuple[str, str]] = [
    ("pi", "Personal Information"),
    ("phi", "Health Information"),
    ("pfi", "Financial Information"),
    ("sens", "Sensitive Categories"),
    ("oid", "Online Identifiers"),
    ("cred", "Credentials"),
]
# web W8: one line per category on Configure (canvas Configure.dc.html)
CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "pi": "Details that identify a person directly or together with other data.",
    "phi": "Medical details about a person's past, present or future health.",
    "pfi": "Account, card and payment details.",
    "sens": "Special categories that need extra care under GDPR and similar laws.",
    "oid": "Identifiers that track a device or browser.",
    "cred": "Secrets that give access to systems.",
    "custom": "Patterns and word lists you define.",
}

# entity -> (category, plain name, one-line description, masked example)
# PRD C6: description and masked example per type. web K1: each example is a shape, every
# character masked (audit/shape.py); tests/unit/test_shape.py checks every one.
DATA_TYPES: dict[str, tuple[str, str, str, str]] = {
    "PERSON": ("pi", "Person", "A person's name.", "XXXXX XXXXXX"),
    "FIRST_NAME": ("pi", "First name", "A first or given name.", "XXXXX"),
    "MIDDLE_NAME": ("pi", "Middle name", "A middle name.", "XXXXXX"),
    "LAST_NAME": ("pi", "Last name", "A family name or surname.", "XXXXXX"),
    "ALIAS": ("pi", "Alias", "Another name a person is known by.", "XXXX"),
    "EMAIL": ("pi", "Email address", "Personal or work email addresses.", "XXXXX@XXXXXXX.XXX"),
    "PHONE": ("pi", "Phone number", "Mobile and landline numbers.", "+XX XXXXX XXXXX"),
    "ADDRESS": ("pi", "Postal address", "Street addresses.", "XX XXXX XXXX, XXXX"),
    "DATE_OF_BIRTH": ("pi", "Date of birth", "Dates labelled as a birth date.", "XX/XX/XXXX"),
    "POSTAL_CODE": ("pi", "Postal code", "PIN or ZIP codes.", "XXXXXX"),
    "LOCATION": ("pi", "Location", "Cities, regions and places linked to a person.", "XXXX"),
    "PRIVATE_DATE": ("pi", "Private date", "Dates tied to a person, type not confirmed.", "XX/XX/XXXX"),
    "MARITAL_STATUS": ("pi", "Marital status", "Married, single and similar.", "XXXXXXX"),
    "AGE": ("pi", "Age", "A person's age.", "XX"),
    "GENDER": ("pi", "Gender", "A person's gender.", "XXXXXX"),
    "VEHICLE_ID": ("pi", "Vehicle number", "Registration or chassis numbers.", "XX XX XX XXXX"),
    "EMPLOYEE_ID": ("pi", "Employee ID", "Staff or employee numbers.", "XXX-XXXXXX"),
    "LICENSE_NUMBER": ("pi", "Licence number", "Professional licence numbers.", "XXX-XXXXXX"),
    "US_SSN": ("pi", "US Social Security number", "SSNs in the 3-2-4 format.", "XXX-XX-XXXX"),
    "GOVERNMENT_ID": ("pi", "Government ID", "Government identifiers of an unconfirmed type.", "XXXXXXXXXX"),
    "PASSPORT": ("pi", "Passport number", "Passport numbers next to a passport label.", "XXXXXXXX"),
    "DRIVERS_LICENSE": ("pi", "Driving licence", "Driving licence numbers.", "XX-XXXX-XXXXXX"),
    "TAX_ID": ("pi", "Tax ID", "Tax identification numbers.", "XXXXXXXXX"),
    "IN_AADHAAR": ("pi", "Aadhaar number", "12-digit Indian identity number that passes its checksum.",
                   "XXXX XXXX XXXX"),
    "IN_PAN": ("pi", "PAN", "Indian Permanent Account Number.", "XXXXXXXXXX"),
    "IN_VOTER_ID": ("pi", "Voter ID", "Election Photo Identity Card numbers.", "XXXXXXXXXX"),
    "IN_UAN": ("pi", "UAN", "Universal Account Number for provident fund.", "XXXXXXXXXXXX"),
    "IN_ABHA": ("pi", "ABHA number", "Ayushman Bharat Health Account number.", "XX-XXXX-XXXX-XXXX"),
    "IN_CKYC": ("pi", "CKYC number", "Central KYC identifier.", "XXXXXXXXXXXXXX"),
    "IN_RATION_CARD": ("pi", "Ration card number", "Indian ration card numbers.", "XX-XXXXXXXX"),
    "UK_NHS_NUMBER": ("pi", "NHS number", "UK National Health Service number.", "XXX XXX XXXX"),
    "CA_HEALTH_CARD": ("pi", "Canadian health card number",  # gap T87
                       "A provincial health card number (Ontario, Quebec, British Columbia or "
                       "Alberta).", "XXXX XXX XXX"),
    "MY_NRIC": ("pi", "MyKad number", "Malaysian identity card (MyKad) number.",  # gap T89
                "XXXXXX-XX-XXXX"),
    "TH_NATIONAL_ID": ("pi", "Thai national ID", "Thai national identification number.",
                       "X-XXXX-XXXXX-XX-X"),
    "UK_NATIONAL_INSURANCE_NUMBER": ("pi", "National Insurance number", "UK NI numbers.", "XX XX XX XX X"),
    "CA_SIN": ("pi", "Canadian SIN", "Canadian Social Insurance Number.", "XXX XXX XXX"),
    "AU_MEDICARE_NUMBER": ("pi", "Medicare number (AU)", "Australian Medicare card number.", "XXXX XXXXX X"),
    "BR_CPF": ("pi", "CPF", "Brazilian individual taxpayer number.", "XXX.XXX.XXX-XX"),
    "SG_NRIC": ("pi", "NRIC", "Singapore NRIC or FIN.", "XXXXXXXXX"),
    "JP_MY_NUMBER": ("pi", "My Number", "Japanese Individual Number.", "XXXX XXXX XXXX"),
    "WORK_PERMIT_NUMBER": ("pi", "Work permit number", "Work permit identifiers.", "XX-XXXXXXX"),
    "BIRTH_CERTIFICATE_NUMBER": ("pi", "Birth certificate number", "Birth certificate identifiers.",
                                 "XX-XXXXXXX"),
    "MEDICAL_RECORD_NUMBER": ("phi", "Medical record number", "Hospital or clinic patient IDs.",
                              "XXX-XXXXXXX"),
    "INSURANCE_ID": ("phi", "Insurance ID", "Insurance member or policy numbers.", "XX-XXXX-XXXX"),
    "PATIENT_ACCOUNT_NUMBER": ("phi", "Patient account number", "Billing accounts labelled for a patient.",
                               "XX-XXXXXXX"),
    "DATE_OF_ADMISSION": ("phi", "Admission date", "Dates labelled as hospital admission.", "XX/XX/XXXX"),
    "DATE_OF_DISCHARGE": ("phi", "Discharge date", "Dates labelled as hospital discharge.", "XX/XX/XXXX"),
    "HEALTH_DATA": ("phi", "Health information", "Health details linked to a person.", "XXXXXXXX"),
    "MEDICAL_CONDITION": ("phi", "Diagnosis or condition", "Named illnesses and conditions.", "XXXXXXXX"),
    "MEDICATION": ("phi", "Medication", "Drug names and doses.", "XXXXXXXXXX XXX XX"),
    "BANK_ACCOUNT": ("pfi", "Bank account number", "Account numbers next to a bank label.", "XXXXXXXXXXXX"),
    "PAYMENT_CARD": ("pfi", "Payment card number", "Card numbers that pass the Luhn check.",
                     "XXXX XXXX XXXX XXXX"),
    "CARD_SECURITY_CODE": ("pfi", "Card security code", "CVV or CVC codes.", "XXX"),
    "CARD_EXPIRY": ("pfi", "Card expiry date", "Card expiry dates.", "XX/XX"),
    "ROUTING_NUMBER": ("pfi", "Routing number", "Bank routing and sort codes.", "XXXXXXXXX"),
    "ACCOUNT_IDENTIFIER": ("pfi", "Account number", "Account numbers of an unconfirmed type.",
                           "XXXXXXXXXXXX"),
    "FINANCIAL_DETAILS": ("pfi", "Financial details", "Income, balances and similar.", "X,XX,XXX"),
    "IN_UPI_ID": ("pfi", "UPI ID", "UPI handles in the name@bank format.", "XXXXX@XXXX"),
    "IN_MMID": ("pfi", "MMID", "IMPS Mobile Money Identifiers (7 digits).", "XXXXXXX"),  # gap T148
    "IN_GSTIN": ("pfi", "GSTIN", "Indian GST registration numbers.", "XXXXXXXXXXXXXXX"),
    "GENETIC_DATA": ("sens", "Genetic data", "Genetic test results or markers.", "XXXXXXX"),
    "BIOMETRIC_DATA": ("sens", "Biometric data", "Fingerprint, face or iris references.", "XXXXXXXXXXXX"),
    "RACIAL_ETHNIC_ORIGIN": ("sens", "Racial or ethnic origin", "Race or ethnicity of a person.", "XXXXXX"),
    "RELIGIOUS_BELIEF": ("sens", "Religion or belief", "Religious affiliation of a person.", "XXXXXXXX"),
    "POLITICAL_OPINION": ("sens", "Political opinion", "Political views or party membership.", "XXXXXX"),
    "TRADE_UNION_MEMBERSHIP": ("sens", "Trade union membership", "Union membership of a person.", "XXXXX"),
    "SEX_LIFE_OR_ORIENTATION": ("sens", "Sexual orientation", "Statements about orientation or sex life.",
                                "XXXXXXXX"),
    "CRIMINAL_RECORD": ("sens", "Criminal record", "Convictions or offences.", "XXXXXXXX"),
    "CITIZENSHIP_IMMIGRATION_STATUS": ("sens", "Citizenship or immigration status",
                                       "Nationality, visa or residency status.", "XXXX XXXXXX"),
    "NEURAL_DATA": ("sens", "Neural data", "Data from brain or nervous-system activity.", "XXXXXX"),
    "COMMUNICATION_CONTENT": ("sens", "Message contents", "Contents of personal messages.", "XXXX"),
    "GENDER_IDENTITY": ("sens", "Gender identity", "A person's gender identity.", "XXXXXXXX"),
    "NATIONAL_ORIGIN": ("sens", "National origin", "Country of origin of a person.", "XXXXX"),
    "VETERAN_STATUS": ("sens", "Veteran status", "Military service status.", "XXXXXXX"),
    "CHILD_AGE": ("sens", "Child's age", "Ages that indicate a minor.", "XX"),
    "PRECISE_GEOLOCATION": ("sens", "Precise location", "GPS coordinates of a person.", "XX.XXXX, XX.XXXX"),
    "IP_ADDRESS": ("oid", "IP address", "IPv4 and IPv6 addresses.", "XXX.XXX.XX.XX"),
    "ONLINE_IDENTIFIER": ("oid", "Online identifier", "Device, cookie and advertising IDs.", "XXXXXXXXX"),
    "USERNAME": ("oid", "Username", "Account usernames.", "XXXXX_XXXX"),
    "DEVICE_IMEI": ("oid", "Device IMEI", "Mobile device IMEI numbers.", "XXXXXXXXXXXXXXX"),
    "PRIVATE_URL": ("oid", "Private URL", "Links that point to a person's resources.", "XXXXX://XXXX"),
    "SUBNET_MASK": ("oid", "Subnet mask", "Network masks (not personal data).", "XXX.XXX.XXX.X"),
    "SECRET": ("cred", "Password or secret", "Passwords, API keys and private keys.", "••••••••"),
}

# Framework ids in policy.FRAMEWORKS -> label shown on the pack control.
PACK_LABELS: dict[str, str] = {
    "DPDP_INDIA": "DPDP Act 2023",
    "GDPR": "GDPR",
    "UK_GDPR": "UK GDPR",
    "HIPAA": "HIPAA",
    "PCI_DSS": "PCI DSS",  # gap T72: the canvas's order
    "CCPA_CPRA": "CCPA / CPRA",
    "GLBA": "GLBA",  # gap T72
    "LGPD_BRAZIL": "LGPD",
    "PIPEDA_CANADA": "PIPEDA",
    "PRIVACY_ACT_AUSTRALIA": "Privacy Act (Australia)",
    "PDPA_SINGAPORE": "PDPA (Singapore)",
    "APPI_JAPAN": "APPI (Japan)",
    # gap T95
    "PDPA_MALAYSIA": "PDPA (Malaysia)",
    "PDPA_THAILAND": "PDPA (Thailand)",
    "QUEBEC_LAW25": "Law 25 (Quebec)",
    "US_STATE_PRIVACY": "US state privacy laws",
    "COPPA": "COPPA",
    "BIPA_ILLINOIS": "BIPA (Illinois)",
}


# web W8: where each pack's law applies, for its one-line description on Configure
PACK_REGIONS: dict[str, str] = {
    "DPDP_INDIA": "India",
    "GDPR": "European Union and EEA",
    "UK_GDPR": "United Kingdom",
    "HIPAA": "United States",
    "PCI_DSS": "Card data, an industry standard",  # gap T72
    "CCPA_CPRA": "California",
    "GLBA": "United States, financial institutions",  # gap T72
    "LGPD_BRAZIL": "Brazil",
    "PIPEDA_CANADA": "Canada",
    "PRIVACY_ACT_AUSTRALIA": "Australia",
    "PDPA_SINGAPORE": "Singapore",
    "APPI_JAPAN": "Japan",
    # gap T95
    "PDPA_MALAYSIA": "Malaysia",
    "PDPA_THAILAND": "Thailand",
    "QUEBEC_LAW25": "Quebec",
    "US_STATE_PRIVACY": "US states with comprehensive privacy laws",
    "COPPA": "United States, children under 13",
    "BIPA_ILLINOIS": "Illinois",
}


def pack_description(framework: str, entities: list[str]) -> str:
    """web W8: what a pack switches on, from the types themselves, so it can never claim
    more than the pack does (and never that the law applies: catalog notice)."""
    counts = {cid: 0 for cid, _ in CATEGORIES}
    for entity in entities:
        counts[DATA_TYPES[entity][0]] += 1
    parts = ", ".join(f"{name} {counts[cid]}" for cid, name in CATEGORIES if counts[cid])
    if framework == "EVERYTHING":
        return f"Every data type this release detects: {parts}."
    return (f"{PACK_REGIONS[framework]}. The {len(entities)} data types policy maps to "
            f"{PACK_LABELS[framework]}: {parts}.")


def pack_entities(framework: str) -> list[str]:
    """Entities whose traits policy maps to `framework`, in catalog order."""
    traits = {trait for trait, fw, _category, _reason in RULES if fw == framework}
    return [e for e in DATA_TYPES if ENTITY_TRAITS.get(e, set()) & traits]


def selected_entities(config: dict[str, Any]) -> set[str] | None:
    """Data types a scan looks for: its explicit selection, else its pack's
    types, else None (no pack: everything the detectors return)."""
    if config.get("data_types"):
        return set(config["data_types"])
    pack = config.get("pack")
    if pack == "EVERYTHING" or not pack:
        return None
    return set(pack_entities(pack))


def is_data_type(entity: str) -> bool:
    """A built-in data type, or a custom one (CUSTOM_<NAME>)."""
    return entity in DATA_TYPES or CUSTOM_ENTITY.match(entity) is not None


def label_for(entity: str) -> str:
    """Upper-case label used by the Label redaction style, e.g. PHONE NUMBER.
    A custom type's label is its id without the prefix: CUSTOM_EMPLOYEE_CODE
    -> EMPLOYEE CODE."""
    if entity in DATA_TYPES:
        return DATA_TYPES[entity][1].upper()
    return entity.removeprefix("CUSTOM_").replace("_", " ")


def pack_labels_for(entity: str) -> list[str]:
    """Labels of the built packs whose data types include this one (web K12: only those),
    shared by the Findings page and the Data Inventory (web W62). Candidates, never a finding
    that a regulation applies."""
    frameworks = {m.framework for m in classify(entity)[1]}
    return [PACK_LABELS[fw] for fw in PACK_LABELS if fw in frameworks and fw in FRAMEWORKS]


def type_name(entity: str) -> str:
    """Plain name shown and exported for a data type (web W60): the catalog's name, or a custom
    type's id without the prefix in title case (CUSTOM_EMPLOYEE_CODE -> Employee Code)."""
    if entity in DATA_TYPES:
        return DATA_TYPES[entity][1]
    return entity.removeprefix("CUSTOM_").replace("_", " ").title()


CUSTOM_CATEGORY = ("custom", "Custom")
CUSTOM_EXAMPLE = "XXXXXXXX"  # web K1: a custom type has no example; a shape of its own


def build_catalog(custom_types: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """custom_types: rows of the store's custom types. They are listed under
    their own category and belong to no pack: a person switches them on."""
    custom_types = custom_types or []
    data_types = [
        {
            "id": entity,
            "category": category,
            "name": name,
            "description": description,
            "masked_example": example,
            "label": label_for(entity),
        }
        for entity, (category, name, description, example) in DATA_TYPES.items()
    ] + [
        {
            "id": row["entity"],
            "category": CUSTOM_CATEGORY[0],
            "name": row["name"],
            "description": row["description"],
            "masked_example": CUSTOM_EXAMPLE,
            "label": label_for(row["entity"]),
            "custom_type_id": row["id"],
        }
        for row in custom_types
    ]
    packs = [
        {"id": fw, "label": PACK_LABELS[fw], "data_type_ids": pack_entities(fw),
         "description": pack_description(fw, pack_entities(fw))}
        for fw in PACK_LABELS
        if fw in FRAMEWORKS
    ]
    packs.append({"id": "EVERYTHING", "label": "Everything", "data_type_ids": list(DATA_TYPES),
                  "description": pack_description("EVERYTHING", list(DATA_TYPES))})
    return {
        "policy_version": POLICY_VERSION,
        "categories": [{"id": cid, "name": cname, "description": CATEGORY_DESCRIPTIONS[cid]}
                       for cid, cname in (*CATEGORIES, *([CUSTOM_CATEGORY] if custom_types else []))],
        "data_types": data_types,
        "packs": packs,
        "notice": (
            "A pack switches on the data types that policy maps to that framework. "
            "It does not establish that the framework applies to your files."
        ),
    }
