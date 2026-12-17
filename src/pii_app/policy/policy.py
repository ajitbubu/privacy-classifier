"""Entity -> candidate regulatory categories and internal labels.

Every mapping is a CANDIDATE: applicability depends on who holds the data,
where, why, and whether it relates to an identifiable person. This table is
a starting point that requires legal review before production use.

Structure: each entity has a set of traits (what kind of data it is); each
trait maps to framework categories. Add a regulation by adding rules here,
never by changing detectors.
"""

from ..schema import RegulatoryMapping

POLICY_VERSION = "starter-multi-jurisdiction/0.4.3"  # gap T148: IN_MMID

# framework -> (citation URL, whether the URL was verified to load the official text)
FRAMEWORKS = {
    "GDPR": ("https://eur-lex.europa.eu/eli/reg/2016/679/oj", True),
    "UK_GDPR": ("https://www.legislation.gov.uk/eur/2016/679/contents", True),
    "CCPA_CPRA": (
        "https://leginfo.legislature.ca.gov/faces/"
        "codes_displaySection.xhtml?sectionNum=1798.140.&lawCode=CIV",
        True,
    ),
    "HIPAA": (
        "https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-C/part-164/"
        "subpart-E/section-164.514",
        False,
    ),
    "DPDP_INDIA": (
        "https://www.meity.gov.in/static/uploads/2024/06/"
        "2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf",
        False,
    ),
    "LGPD_BRAZIL": (
        "https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm",
        False,
    ),
    "PIPEDA_CANADA": ("https://laws-lois.justice.gc.ca/eng/acts/P-8.6/", True),
    "PRIVACY_ACT_AUSTRALIA": (
        "https://www.legislation.gov.au/C2004A03712/latest/text",
        True,
    ),
    "PDPA_SINGAPORE": ("https://sso.agc.gov.sg/Act/PDPA2012", False),
    "APPI_JAPAN": (
        "https://www.japaneselawtranslation.go.jp/en/laws/view/4241/en",
        True,
    ),
    # gap T72: an industry standard (not a law) for card data, and the US rule on
    # financial institutions' customer information (Regulation P, 12 CFR part 1016).
    "PCI_DSS": ("https://www.pcisecuritystandards.org/document_library/", False),
    "GLBA": ("https://www.ecfr.gov/current/title-12/chapter-X/part-1016", False),
    # gap T95: candidates until the legal review of gap T70; none of these URLs is verified.
    "PDPA_MALAYSIA": ("https://mylaw.my/legislation/akta-perlindungan-data-peribadi-pindaan-2024",
                      False),
    "PDPA_THAILAND": (
        "https://www.pimlegal.com/2026/05/18/what-counts-as-sensitive-data-under-thai-law/",
        False,
    ),
    "QUEBEC_LAW25": ("https://www.legisquebec.gouv.qc.ca/en/document/cs/P-39.1", False),
    "US_STATE_PRIVACY": (
        "https://law.lis.virginia.gov/vacode/title59.1/chapter53/section59.1-575/",
        False,
    ),
    "COPPA": ("https://www.ecfr.gov/current/title-16/chapter-I/subchapter-C/part-312", False),
    "BIPA_ILLINOIS": ("https://www.ilga.gov/legislation/ilcs/ilcs3.asp?ActID=3004", False),
}

_ART9 = {
    "special_health", "special_genetic", "special_biometric", "special_ethnic",
    "special_religion", "special_political", "special_union", "special_sex",
}

ENTITY_TRAITS: dict[str, set[str]] = {
    # Direct identifiers and contact details
    "PERSON": {"personal", "hipaa_id"},
    "FIRST_NAME": {"personal", "hipaa_id"},
    "MIDDLE_NAME": {"personal", "hipaa_id"},
    "LAST_NAME": {"personal", "hipaa_id"},
    "EMAIL": {"personal", "hipaa_id"},
    "PHONE": {"personal", "hipaa_id"},
    "ADDRESS": {"personal", "hipaa_id"},
    "DATE_OF_BIRTH": {"personal", "hipaa_id"},
    # Quasi-identifiers: identifying mainly in combination
    "POSTAL_CODE": {"quasi", "hipaa_id"},
    "LOCATION": {"quasi"},
    "PRIVATE_DATE": {"quasi"},
    "PRIVATE_URL": {"quasi", "hipaa_id"},
    "CARD_EXPIRY": {"quasi"},
    "MARITAL_STATUS": {"quasi"},
    # HIPAA lists admission and discharge dates as identifiers.
    "DATE_OF_ADMISSION": {"quasi", "hipaa_id"},
    "DATE_OF_DISCHARGE": {"quasi", "hipaa_id"},
    # Online identifiers
    "IP_ADDRESS": {"personal", "hipaa_id"},
    "ONLINE_IDENTIFIER": {"personal", "hipaa_id"},
    "USERNAME": {"personal"},
    # HIPAA: device identifiers and serial numbers.
    "DEVICE_IMEI": {"personal", "hipaa_id"},
    # Government identifiers
    "US_SSN": {"personal", "gov_id", "ccpa_gov_id", "hipaa_id"},
    "GOVERNMENT_ID": {"personal", "gov_id"},
    "PASSPORT": {"personal", "gov_id", "ccpa_gov_id", "appi_code"},
    "DRIVERS_LICENSE": {"personal", "gov_id", "ccpa_gov_id", "appi_code", "hipaa_id"},
    "LICENSE_NUMBER": {"personal", "hipaa_id"},
    "TAX_ID": {"personal", "gov_id"},
    "IN_AADHAAR": {"personal", "gov_id"},
    "IN_PAN": {"personal", "gov_id"},
    "IN_VOTER_ID": {"personal", "gov_id"},
    "IN_UAN": {"personal", "gov_id"},
    "IN_ABHA": {"personal", "gov_id"},  # an identifier, not health data by itself
    "IN_CKYC": {"personal", "gov_id"},
    "IN_RATION_CARD": {"personal", "gov_id"},
    # A GSTIN identifies a business; it is personal data only for a sole
    # proprietor, whose PAN it embeds. Candidate only, never RESTRICTED alone.
    "IN_GSTIN": {"personal"},
    "IN_UPI_ID": {"personal", "financial_combo"},
    "IN_MMID": {"personal", "financial_combo"},  # gap T148: as a UPI ID
    "UK_NHS_NUMBER": {"personal", "gov_id"},
    # gap T87: a provincial health card number identifies a person to a health plan; it is a
    # government identifier, not health data (no special_health trait)
    "CA_HEALTH_CARD": {"personal", "gov_id"},
    "MY_NRIC": {"personal", "gov_id"},  # gap T89: MyKad
    "TH_NATIONAL_ID": {"personal", "gov_id"},  # gap T89
    "UK_NATIONAL_INSURANCE_NUMBER": {"personal", "gov_id"},
    "CA_SIN": {"personal", "gov_id"},
    "AU_MEDICARE_NUMBER": {"personal", "gov_id"},
    "BR_CPF": {"personal", "gov_id"},
    "SG_NRIC": {"personal", "gov_id", "sg_nric"},
    "JP_MY_NUMBER": {"personal", "gov_id", "appi_code"},
    # Other assigned identifiers
    "MEDICAL_RECORD_NUMBER": {"personal", "hipaa_id"},
    "INSURANCE_ID": {"personal", "hipaa_id"},
    # HIPAA: account numbers. Labelled "patient account", so it relates to a person.
    "PATIENT_ACCOUNT_NUMBER": {"personal", "hipaa_id"},
    "VEHICLE_ID": {"personal", "hipaa_id"},
    "EMPLOYEE_ID": {"personal"},
    # Financial. ACCOUNT_IDENTIFIER is broad (OPF account_number): it is not
    # assumed to be a person's bank account, so no general personal mapping.
    "ACCOUNT_IDENTIFIER": {"financial_combo", "hipaa_id"},
    "BANK_ACCOUNT": {"personal", "financial_combo", "hipaa_id", "glba_npi"},
    # gap T72: a card number is PCI DSS cardholder data; the security code is sensitive
    # authentication data. GLBA: account numbers are nonpublic personal information.
    "PAYMENT_CARD": {"personal", "financial_combo", "hipaa_id", "pci_pan", "glba_npi"},
    "CARD_SECURITY_CODE": {"financial_code", "pci_sad"},
    "ROUTING_NUMBER": set(),  # identifies a bank, not a person
    "SUBNET_MASK": set(),  # network configuration, not a person
    "FINANCIAL_DETAILS": {"personal", "financial_info", "glba_npi"},
    # Credentials: restricted, but not personal data by themselves.
    "SECRET": set(),
    # Location
    "PRECISE_GEOLOCATION": {"personal", "precise_geo"},
    # Special / sensitive categories (keyword or model candidates)
    "HEALTH_DATA": {"personal", "special_health"},
    "MEDICAL_CONDITION": {"personal", "special_health"},
    "MEDICATION": {"personal", "special_health"},
    "GENETIC_DATA": {"personal", "special_genetic"},
    "BIOMETRIC_DATA": {"personal", "special_biometric"},
    "RACIAL_ETHNIC_ORIGIN": {"personal", "special_ethnic"},
    "RELIGIOUS_BELIEF": {"personal", "special_religion"},
    "POLITICAL_OPINION": {"personal", "special_political"},
    "TRADE_UNION_MEMBERSHIP": {"personal", "special_union"},
    "SEX_LIFE_OR_ORIENTATION": {"personal", "special_sex"},
    "CRIMINAL_RECORD": {"personal", "criminal"},
    # CCPA sensitive personal information outside the Art. 9 list
    # (Civ. Code 1798.140(ae)(1)(D), (1)(E), (1)(G)).
    "CITIZENSHIP_IMMIGRATION_STATUS": {"personal", "ccpa_spi", "ccpa_protected"},
    "NEURAL_DATA": {"personal", "ccpa_spi"},
    "COMMUNICATION_CONTENT": {"personal", "ccpa_comm"},
    # CCPA protected classifications (1798.140(v)(1)(C)). Not GDPR Art. 9:
    # gender, age and nationality are not listed special categories.
    "AGE": {"quasi", "ccpa_protected"},
    "GENDER": {"quasi", "ccpa_protected"},
    # gap T95: transgender or nonbinary status is sensitive data in some US states
    "GENDER_IDENTITY": {"personal", "ccpa_protected", "gender_identity"},
    "NATIONAL_ORIGIN": {"quasi", "ccpa_protected"},
    "VETERAN_STATUS": {"personal", "ccpa_protected"},
    # Children: DPDP s.9 (under 18), GDPR Art. 8 (16, or 13-16 by member
    # state), CCPA 1798.120(c) (opt-in under 16).
    "CHILD_AGE": {"personal", "child"},
    # Other names and Singapore national identification numbers
    "ALIAS": {"personal", "hipaa_id"},
    "WORK_PERMIT_NUMBER": {"personal", "gov_id", "sg_nric"},
    "BIRTH_CERTIFICATE_NUMBER": {"personal", "gov_id", "sg_nric"},
}

RESTRICTED = {
    entity
    for entity, traits in ENTITY_TRAITS.items()
    if traits & ({"gov_id", "financial_combo", "financial_code", "precise_geo", "criminal",
                  "ccpa_spi", "ccpa_comm", "child"}
                 | _ART9)
} | {"SECRET", "MEDICAL_RECORD_NUMBER"}

_LINKAGE = " Requires linkage to an identifiable person and legal review."

# (trait, framework, category, reason). A trait may map to several frameworks.
RULES: list[tuple[str, str, str, str]] = [
    ("personal", "GDPR", "personal_data_candidate",
     "May relate to an identified or identifiable natural person (Art. 4(1)). "
     "Identifiability and regulatory applicability require review."),
    ("personal", "UK_GDPR", "personal_data_candidate",
     "May relate to an identified or identifiable living individual (Art. 4(1))."
     + _LINKAGE),
    ("personal", "CCPA_CPRA", "personal_information_candidate",
     "May identify, relate to, or reasonably link to a consumer "
     "or household. Applicability and exceptions require review."),
    ("personal", "DPDP_INDIA", "digital_personal_data_candidate",
     "May be personal data about an identifiable individual in digital form. "
     "The Act defines no separate sensitive category." + _LINKAGE),
    ("personal", "LGPD_BRAZIL", "personal_data_candidate",
     "May relate to an identified or identifiable natural person (Art. 5 I)."
     + _LINKAGE),
    ("personal", "PIPEDA_CANADA", "personal_information_candidate",
     "May be information about an identifiable individual (s. 2(1))." + _LINKAGE),
    ("personal", "PRIVACY_ACT_AUSTRALIA", "personal_information_candidate",
     "May be information about an identified or reasonably identifiable "
     "individual (s. 6(1))." + _LINKAGE),
    ("personal", "PDPA_SINGAPORE", "personal_data_candidate",
     "May be data about an individual who can be identified from it or with "
     "other accessible information." + _LINKAGE),
    ("personal", "APPI_JAPAN", "personal_information_candidate",
     "May be information relating to a living individual that can identify "
     "the specific individual (Art. 2(1))." + _LINKAGE),
    # Special categories
    *[
        (trait, framework, "special_category_candidate",
         "Text indicates a special category listed in Art. 9(1). A keyword or "
         "model match does not establish that it reveals this about a person."
         + _LINKAGE)
        for trait in sorted(_ART9)
        for framework in ("GDPR", "UK_GDPR")
    ],
    *[
        (trait, "LGPD_BRAZIL", "sensitive_personal_data_candidate",
         "Text indicates a sensitive category listed in Art. 5 II." + _LINKAGE)
        for trait in sorted(_ART9)
    ],
    *[
        (trait, "PRIVACY_ACT_AUSTRALIA", "sensitive_information_candidate",
         "Text indicates a category in the s. 6(1) definition of sensitive "
         "information." + _LINKAGE)
        for trait in sorted(_ART9 | {"criminal"})
    ],
    *[
        (trait, "CCPA_CPRA", "sensitive_personal_information_candidate",
         "Text indicates a category listed as sensitive personal information "
         "(Civ. Code 1798.140)." + _LINKAGE)
        for trait in ("special_health", "special_genetic", "special_biometric",
                      "special_ethnic", "special_religion", "special_union",
                      "special_sex", "precise_geo")
    ],
    *[
        (trait, "APPI_JAPAN", "special_care_required_candidate",
         "Text indicates an item listed in Art. 2(3) (race, creed, medical "
         "history, criminal record)." + _LINKAGE)
        for trait in ("special_ethnic", "special_religion", "special_health",
                      "criminal")
    ],
    ("special_health", "PIPEDA_CANADA", "sensitive_information_candidate",
     "Schedule 1 cl. 4.3.4 gives medical records as an example of information "
     "almost always considered sensitive." + _LINKAGE),
    ("financial_info", "PIPEDA_CANADA", "sensitive_information_candidate",
     "Schedule 1 cl. 4.3.4 gives income records as an example of information "
     "almost always considered sensitive." + _LINKAGE),
    *[
        ("criminal", framework, "criminal_offence_data_candidate",
         "Text indicates criminal convictions or offences (Art. 10)." + _LINKAGE)
        for framework in ("GDPR", "UK_GDPR")
    ],
    # Identifiers with specific treatment
    ("ccpa_gov_id", "CCPA_CPRA", "sensitive_personal_information_candidate",
     "Candidate government identifier of a listed type. "
     "Verify identifier type, linkage, applicability, and exceptions."),
    ("financial_combo", "CCPA_CPRA", "financial_access_combination_review",
     "Review whether the number is combined with a required security "
     "code, access code, password, or credentials permitting access. "
     "The number alone does not establish that condition."),
    ("financial_code", "CCPA_CPRA", "financial_access_combination_review",
     "Candidate card security code. Review whether it appears with an account "
     "or card number, which would permit access."),
    ("appi_code", "APPI_JAPAN", "individual_identification_code_candidate",
     "Candidate code of a type prescribed under Art. 2(2) (e.g. passport, "
     "driver's licence, My Number). Verify the identifier type."),
    ("sg_nric", "PDPA_SINGAPORE", "nric_number_candidate",
     "Candidate NRIC or other national identification number (FIN, birth "
     "certificate, work permit, passport). PDPC advisory guidelines restrict "
     "collecting, using, and disclosing these; verify purpose and basis."),
    ("ccpa_spi", "CCPA_CPRA", "sensitive_personal_information_candidate",
     "Text indicates citizenship or immigration status or neural data, listed "
     "as sensitive personal information (Civ. Code 1798.140(ae)(1)(D), (G))."
     + _LINKAGE),
    ("ccpa_comm", "CCPA_CPRA", "sensitive_personal_information_candidate",
     "Email or message headers indicate communication contents. These are "
     "sensitive personal information unless the business is the intended "
     "recipient (Civ. Code 1798.140(ae)(1)(E))." + _LINKAGE),
    ("ccpa_protected", "CCPA_CPRA", "protected_classification_candidate",
     "Characteristic of a protected classification under California or federal "
     "law (Civ. Code 1798.140(v)(1)(C))." + _LINKAGE),
    ("child", "DPDP_INDIA", "child_personal_data_candidate",
     "Indicates an individual under 18 (s. 2(f)). Section 9 requires verifiable "
     "parental consent and bars tracking, behavioural monitoring and targeted "
     "advertising directed at children. The DPDP Rules, 2025 (notified November 2025) bring "
     "the verifiable-consent duty (Rule 10) into force from May 2027; verify the date."
     + _LINKAGE),
    *[
        ("child", framework, "child_data_candidate",
         "Indicates a minor. Where consent is the basis for an information "
         "society service, Art. 8 requires parental authorisation under 16 "
         "(member states may set 13 to 16)." + _LINKAGE)
        for framework in ("GDPR", "UK_GDPR")
    ],
    ("child", "CCPA_CPRA", "minor_consumer_candidate",
     "Indicates a minor. Selling or sharing data of consumers under 16 requires "
     "opt-in authorisation, from a parent under 13 (Civ. Code 1798.120(c))."
     + _LINKAGE),
    # gap T72
    ("pci_pan", "PCI_DSS", "cardholder_data_candidate",
     "Candidate primary account number, cardholder data under PCI DSS. PCI DSS is an "
     "industry standard for organizations that store, process or transmit card data; "
     "verify the number and whether the environment is in scope."),
    ("pci_sad", "PCI_DSS", "sensitive_authentication_data_candidate",
     "Candidate card verification code, sensitive authentication data that PCI DSS "
     "says must not be stored after authorization. Verify the value and scope."),
    ("glba_npi", "GLBA", "nonpublic_personal_information_candidate",
     "Candidate nonpublic personal financial information (12 CFR 1016.3). GLBA applies "
     "only to financial institutions and information obtained in providing a financial "
     "product or service to a consumer." + _LINKAGE),
    # gap T95: Malaysia, Thailand, Quebec, US state laws, COPPA, BIPA
    ("personal", "PDPA_MALAYSIA", "personal_data_candidate",
     "May be personal data relating to an identifiable individual (s. 4)." + _LINKAGE),
    *[
        (trait, "PDPA_MALAYSIA", "sensitive_personal_data_candidate",
         "Text indicates a category of sensitive personal data in s. 4 (physical or mental "
         "health, political opinions, religious or similar beliefs, offences; biometric data "
         "since the 2024 amendment)." + _LINKAGE)
        for trait in ("special_health", "special_religion", "special_political", "criminal",
                      "special_biometric")
    ],
    ("personal", "PDPA_THAILAND", "personal_data_candidate",
     "May be information relating to an identifiable person (s. 6)." + _LINKAGE),
    *[
        (trait, "PDPA_THAILAND", "sensitive_data_candidate",
         "Text indicates a category of sensitive data in s. 26 (race, ethnicity, political "
         "opinions, religious or philosophical beliefs, sexual behaviour, criminal records, "
         "health and disability, trade union, genetic and biometric data)." + _LINKAGE)
        for trait in ("special_ethnic", "special_political", "special_religion", "special_sex",
                      "criminal", "special_health", "special_union", "special_genetic",
                      "special_biometric")
    ],
    ("personal", "QUEBEC_LAW25", "personal_information_candidate",
     "May be information concerning a natural person that allows them to be identified "
     "(s. 2)." + _LINKAGE),
    *[
        (trait, "QUEBEC_LAW25", "sensitive_information_candidate",
         "Text indicates information sensitive by its medical, biometric or otherwise intimate "
         "nature (s. 12); the context of use can make other information sensitive too."
         + _LINKAGE)
        for trait in ("special_health", "special_biometric", "special_genetic", "special_sex")
    ],
    *[
        (trait, "US_STATE_PRIVACY", "sensitive_data_candidate",
         "Text indicates a category of sensitive data under several US state comprehensive "
         "privacy laws (for example Va. Code 59.1-575). The lists differ by state: neural data, "
         "and transgender or nonbinary status, are listed in some only." + _LINKAGE)
        for trait in ("special_ethnic", "special_religion", "special_health", "special_sex",
                      "special_genetic", "special_biometric", "precise_geo", "ccpa_spi",
                      "child", "gender_identity")
    ],
    ("child", "COPPA", "child_under_13_review",
     "Indicates a minor (under 18). COPPA covers personal information collected online from "
     "children under 13 (16 CFR part 312); verify the age before treating it as COPPA data."
     + _LINKAGE),
    ("special_biometric", "BIPA_ILLINOIS", "biometric_identifier_candidate",
     "Text indicates biometric data. BIPA (740 ILCS 14/10) covers retina or iris scans, "
     "fingerprints, voiceprints and scans of hand or face geometry; a keyword does not show "
     "that a biometric identifier was captured." + _LINKAGE),
    ("hipaa_id", "HIPAA", "phi_identifier_candidate",
     "Identifier type listed in 45 CFR 164.514(b)(2). HIPAA applies only to "
     "health information held by a covered entity or business associate; this "
     "finding alone does not establish PHI."),
]


def classify(entity: str) -> tuple[str, list[RegulatoryMapping]]:
    traits = ENTITY_TRAITS.get(entity)
    if traits is None:
        # User-dictionary entities are declared personal data by the operator.
        traits = {"personal"} if entity.startswith("CUSTOM_") else set()
    mappings: list[RegulatoryMapping] = []

    from .reviews import review_for

    for trait, framework, category, reason in RULES:
        if trait in traits:
            url, verified = FRAMEWORKS[framework]
            review = review_for(framework)  # gap T70: a sign-off for this policy version
            mappings.append(
                RegulatoryMapping(
                    framework=framework,
                    category=category,
                    reason=reason,
                    citation_url=url,
                    citation_verified=verified or review is not None,
                    legally_reviewed=review is not None,
                    reviewed_on=review.reviewed_on if review else None,
                )
            )

    label = "RESTRICTED" if entity in RESTRICTED else "CONFIDENTIAL"
    return label, mappings


def document_notes(entities: set[str]) -> list[str]:
    """Notes that depend on which entities appear together in one document."""
    notes = []
    health = {e for e in entities if "special_health" in ENTITY_TRAITS.get(e, set())}
    identifiers = {e for e in entities if "hipaa_id" in ENTITY_TRAITS.get(e, set())}
    if health and identifiers:
        notes.append(
            "Health-related terms and HIPAA-listed identifier types appear in the "
            "same document. Whether this is PHI depends on whether a covered entity "
            "or business associate holds it; review before treating it as PHI."
        )

    access_ids = entities & {"USERNAME", "ACCOUNT_IDENTIFIER", "BANK_ACCOUNT",
                             "PAYMENT_CARD"}
    access_codes = entities & {"SECRET", "CARD_SECURITY_CODE"}
    if access_ids and access_codes:
        notes.append(
            "Account or card identifiers and passwords or security codes appear in "
            "the same document. Together they may be CCPA sensitive personal "
            "information (Civ. Code 1798.140(ae)(1)(B)) and, under Singapore's PDP "
            "(Notification of Data Breaches) Regulations 2021, an account "
            "compromise deemed to cause significant harm. Review whether they "
            "belong to the same account."
        )

    identity = {e for e in entities
                if e in {"PERSON", "FIRST_NAME", "LAST_NAME", "ALIAS"}
                or "gov_id" in ENTITY_TRAITS.get(e, set())}
    harm = {e for e in entities
            if e in {"BANK_ACCOUNT", "PAYMENT_CARD", "FINANCIAL_DETAILS", "CHILD_AGE"}
            or "special_health" in ENTITY_TRAITS.get(e, set())}
    if identity and harm:
        notes.append(
            "Names or identification numbers appear with financial, medical or "
            "child-related data. Under Singapore's PDP (Notification of Data "
            "Breaches) Regulations 2021, such combinations may be prescribed data "
            "whose compromise must be notified (to the PDPC within 3 calendar days "
            "of assessment). The Schedule was not verified against the official "
            "text; review before relying on this."
        )
    return notes
