"""Data-type catalog for the UI: plain names, groups and regulation packs.

One entry per detector entity in policy.ENTITY_TRAITS (a test fails when the
two drift). Packs are derived from policy.RULES, so a pack only switches on
entities that policy already maps to that framework. Packs are a starting
point for what to look for, not a statement that a law applies.

Masked examples are invented and already masked; they never come from a scan.
"""

from typing import Any

from ..detectors.dictionary import CUSTOM_ENTITY
from .policy import ENTITY_TRAITS, FRAMEWORKS, POLICY_VERSION, RULES

# Display groups in the order the UI shows them.
CATEGORIES: list[tuple[str, str]] = [
    ("pi", "Personal Information"),
    ("phi", "Health Information"),
    ("pfi", "Financial Information"),
    ("sens", "Sensitive Categories"),
    ("oid", "Online Identifiers"),
    ("cred", "Credentials"),
]

# entity -> (category, plain name, one-line description, masked example)
# PRD C6: description and masked example per type
DATA_TYPES: dict[str, tuple[str, str, str, str]] = {
    "PERSON": ("pi", "Person", "A person's name.", "R**** S*****"),
    "FIRST_NAME": ("pi", "First name", "A first or given name.", "R****"),
    "MIDDLE_NAME": ("pi", "Middle name", "A middle name.", "K*****"),
    "LAST_NAME": ("pi", "Last name", "A family name or surname.", "S*****"),
    "ALIAS": ("pi", "Alias", "Another name a person is known by.", "R***"),
    "EMAIL": ("pi", "Email address", "Personal or work email addresses.", "r****@e******.com"),
    "PHONE": ("pi", "Phone number", "Mobile and landline numbers.", "+91 ***** *3210"),
    "ADDRESS": ("pi", "Postal address", "Street addresses.", "** M*** R***, P***"),
    "DATE_OF_BIRTH": ("pi", "Date of birth", "Dates labelled as a birth date.", "**/**/****"),
    "POSTAL_CODE": ("pi", "Postal code", "PIN or ZIP codes.", "4*****"),
    "LOCATION": ("pi", "Location", "Cities, regions and places linked to a person.", "P***"),
    "PRIVATE_DATE": ("pi", "Private date", "Dates tied to a person, type not confirmed.", "**/**/****"),
    "MARITAL_STATUS": ("pi", "Marital status", "Married, single and similar.", "M******"),
    "AGE": ("pi", "Age", "A person's age.", "**"),
    "GENDER": ("pi", "Gender", "A person's gender.", "F*****"),
    "VEHICLE_ID": ("pi", "Vehicle number", "Registration or chassis numbers.", "MH ** ** ****"),
    "EMPLOYEE_ID": ("pi", "Employee ID", "Staff or employee numbers.", "EMP-****21"),
    "LICENSE_NUMBER": ("pi", "Licence number", "Professional licence numbers.", "LIC-****47"),
    "US_SSN": ("pi", "US Social Security number", "SSNs in the 3-2-4 format.", "***-**-6789"),
    "GOVERNMENT_ID": ("pi", "Government ID", "Government identifiers of an unconfirmed type.", "********21"),
    "PASSPORT": ("pi", "Passport number", "Passport numbers next to a passport label.", "X*****21"),
    "DRIVERS_LICENSE": ("pi", "Driving licence", "Driving licence numbers.", "DL-****-****91"),
    "TAX_ID": ("pi", "Tax ID", "Tax identification numbers.", "*****4821"),
    "IN_AADHAAR": ("pi", "Aadhaar number", "12-digit Indian identity number that passes its checksum.",
                   "XXXX XXXX 4821"),
    "IN_PAN": ("pi", "PAN", "Indian Permanent Account Number.", "XXXXX4821X"),
    "IN_VOTER_ID": ("pi", "Voter ID", "Election Photo Identity Card numbers.", "XXX****821"),
    "IN_UAN": ("pi", "UAN", "Universal Account Number for provident fund.", "********4821"),
    "IN_ABHA": ("pi", "ABHA number", "Ayushman Bharat Health Account number.", "**-****-****-4821"),
    "IN_CKYC": ("pi", "CKYC number", "Central KYC identifier.", "**********4821"),
    "IN_RATION_CARD": ("pi", "Ration card number", "Indian ration card numbers.", "RC-******21"),
    "UK_NHS_NUMBER": ("pi", "NHS number", "UK National Health Service number.", "*** *** 4821"),
    "UK_NATIONAL_INSURANCE_NUMBER": ("pi", "National Insurance number", "UK NI numbers.", "QQ ** ** ** C"),
    "CA_SIN": ("pi", "Canadian SIN", "Canadian Social Insurance Number.", "*** *** 482"),
    "AU_MEDICARE_NUMBER": ("pi", "Medicare number (AU)", "Australian Medicare card number.", "**** ***** 1"),
    "BR_CPF": ("pi", "CPF", "Brazilian individual taxpayer number.", "***.***.***-21"),
    "SG_NRIC": ("pi", "NRIC", "Singapore NRIC or FIN.", "S****821A"),
    "JP_MY_NUMBER": ("pi", "My Number", "Japanese Individual Number.", "**** **** 4821"),
    "WORK_PERMIT_NUMBER": ("pi", "Work permit number", "Work permit identifiers.", "WP-*****21"),
    "BIRTH_CERTIFICATE_NUMBER": ("pi", "Birth certificate number", "Birth certificate identifiers.",
                                 "BC-*****21"),
    "MEDICAL_RECORD_NUMBER": ("phi", "Medical record number", "Hospital or clinic patient IDs.",
                              "MRN-*****62"),
    "INSURANCE_ID": ("phi", "Insurance ID", "Insurance member or policy numbers.", "HI-****-7731"),
    "PATIENT_ACCOUNT_NUMBER": ("phi", "Patient account number", "Billing accounts labelled for a patient.",
                               "PA-*****19"),
    "DATE_OF_ADMISSION": ("phi", "Admission date", "Dates labelled as hospital admission.", "**/**/****"),
    "DATE_OF_DISCHARGE": ("phi", "Discharge date", "Dates labelled as hospital discharge.", "**/**/****"),
    "HEALTH_DATA": ("phi", "Health information", "Health details linked to a person.", "D*******"),
    "MEDICAL_CONDITION": ("phi", "Diagnosis or condition", "Named illnesses and conditions.", "D*******"),
    "MEDICATION": ("phi", "Medication", "Drug names and doses.", "M********* *** mg"),
    "BANK_ACCOUNT": ("pfi", "Bank account number", "Account numbers next to a bank label.", "********7302"),
    "PAYMENT_CARD": ("pfi", "Payment card number", "Card numbers that pass the Luhn check.",
                     "**** **** **** 1104"),
    "CARD_SECURITY_CODE": ("pfi", "Card security code", "CVV or CVC codes.", "***"),
    "CARD_EXPIRY": ("pfi", "Card expiry date", "Card expiry dates.", "**/**"),
    "ROUTING_NUMBER": ("pfi", "Routing number", "Bank routing and sort codes.", "*****4821"),
    "ACCOUNT_IDENTIFIER": ("pfi", "Account number", "Account numbers of an unconfirmed type.",
                           "********4821"),
    "FINANCIAL_DETAILS": ("pfi", "Financial details", "Income, balances and similar.", "*,**,***"),
    "IN_UPI_ID": ("pfi", "UPI ID", "UPI handles in the name@bank format.", "r****@o***"),
    "IN_GSTIN": ("pfi", "GSTIN", "Indian GST registration numbers.", "**XXXXX4821X*Z*"),
    "GENETIC_DATA": ("sens", "Genetic data", "Genetic test results or markers.", "G******"),
    "BIOMETRIC_DATA": ("sens", "Biometric data", "Fingerprint, face or iris references.", "F***********"),
    "RACIAL_ETHNIC_ORIGIN": ("sens", "Racial or ethnic origin", "Race or ethnicity of a person.", "E*****"),
    "RELIGIOUS_BELIEF": ("sens", "Religion or belief", "Religious affiliation of a person.", "R*******"),
    "POLITICAL_OPINION": ("sens", "Political opinion", "Political views or party membership.", "P*****"),
    "TRADE_UNION_MEMBERSHIP": ("sens", "Trade union membership", "Union membership of a person.", "U****"),
    "SEX_LIFE_OR_ORIENTATION": ("sens", "Sexual orientation", "Statements about orientation or sex life.",
                                "S*******"),
    "CRIMINAL_RECORD": ("sens", "Criminal record", "Convictions or offences.", "C*******"),
    "CITIZENSHIP_IMMIGRATION_STATUS": ("sens", "Citizenship or immigration status",
                                       "Nationality, visa or residency status.", "V*** ******"),
    "NEURAL_DATA": ("sens", "Neural data", "Data from brain or nervous-system activity.", "N*****"),
    "COMMUNICATION_CONTENT": ("sens", "Message contents", "Contents of personal messages.", "****"),
    "GENDER_IDENTITY": ("sens", "Gender identity", "A person's gender identity.", "T*******"),
    "NATIONAL_ORIGIN": ("sens", "National origin", "Country of origin of a person.", "I****"),
    "VETERAN_STATUS": ("sens", "Veteran status", "Military service status.", "V******"),
    "CHILD_AGE": ("sens", "Child's age", "Ages that indicate a minor.", "**"),
    "PRECISE_GEOLOCATION": ("sens", "Precise location", "GPS coordinates of a person.", "**.****, **.****"),
    "IP_ADDRESS": ("oid", "IP address", "IPv4 and IPv6 addresses.", "***.***.**.17"),
    "ONLINE_IDENTIFIER": ("oid", "Online identifier", "Device, cookie and advertising IDs.", "****…f2a1"),
    "USERNAME": ("oid", "Username", "Account usernames.", "r****_s***"),
    "DEVICE_IMEI": ("oid", "Device IMEI", "Mobile device IMEI numbers.", "***********4410"),
    "PRIVATE_URL": ("oid", "Private URL", "Links that point to a person's resources.", "https://****"),
    "SUBNET_MASK": ("oid", "Subnet mask", "Network masks (not personal data).", "***.***.***.0"),
    "SECRET": ("cred", "Password or secret", "Passwords, API keys and private keys.", "••••••••"),
}

# Framework ids in policy.FRAMEWORKS -> label shown on the pack control.
PACK_LABELS: dict[str, str] = {
    "DPDP_INDIA": "DPDP Act 2023",
    "GDPR": "GDPR",
    "UK_GDPR": "UK GDPR",
    "HIPAA": "HIPAA",
    "CCPA_CPRA": "CCPA / CPRA",
    "LGPD_BRAZIL": "LGPD",
    "PIPEDA_CANADA": "PIPEDA",
    "PRIVACY_ACT_AUSTRALIA": "Privacy Act (Australia)",
    "PDPA_SINGAPORE": "PDPA (Singapore)",
    "APPI_JAPAN": "APPI (Japan)",
}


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


CUSTOM_CATEGORY = ("custom", "Custom")
CUSTOM_EXAMPLE = "********"  # a custom type has no example: values are never shown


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
        {"id": fw, "label": PACK_LABELS[fw], "data_type_ids": pack_entities(fw)}
        for fw in PACK_LABELS
        if fw in FRAMEWORKS
    ]
    packs.append({"id": "EVERYTHING", "label": "Everything", "data_type_ids": list(DATA_TYPES)})
    return {
        "policy_version": POLICY_VERSION,
        "categories": [{"id": cid, "name": cname}
                       for cid, cname in (*CATEGORIES, *([CUSTOM_CATEGORY] if custom_types else []))],
        "data_types": data_types,
        "packs": packs,
        "notice": (
            "A pack switches on the data types that policy maps to that framework. "
            "It does not establish that the framework applies to your files."
        ),
    }
