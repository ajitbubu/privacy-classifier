from .schema import RegulatoryMapping

POLICY_VERSION = "starter-gdpr-ca/0.1.0"

GDPR_URL = "https://eur-lex.europa.eu/eli/reg/2016/679/oj"
CA_URL = (
    "https://leginfo.legislature.ca.gov/faces/"
    "codes_displaySection.xhtml?sectionNum=1798.140.&lawCode=CIV"
)

PERSONAL_CANDIDATES = {
    "PERSON",
    "EMAIL",
    "PHONE",
    "DATE_OF_BIRTH",
    "ADDRESS",
    "US_SSN",
    "GOVERNMENT_ID",
    "PASSPORT",
    "DRIVERS_LICENSE",
    "BANK_ACCOUNT",
    "PAYMENT_CARD",
    "IP_ADDRESS",
}

RESTRICTED = {
    "US_SSN",
    "GOVERNMENT_ID",
    "PASSPORT",
    "DRIVERS_LICENSE",
    "BANK_ACCOUNT",
    "PAYMENT_CARD",
    "SECRET",
    "ACCOUNT_IDENTIFIER",
}


def classify(entity: str) -> tuple[str, list[RegulatoryMapping]]:
    mappings: list[RegulatoryMapping] = []

    if entity in PERSONAL_CANDIDATES:
        mappings.extend(
            [
                RegulatoryMapping(
                    framework="GDPR",
                    category="personal_data_candidate",
                    reason=(
                        "May relate to an identified or identifiable natural person. "
                        "Identifiability and regulatory applicability require review."
                    ),
                    citation_url=GDPR_URL,
                ),
                RegulatoryMapping(
                    framework="CCPA_CPRA",
                    category="personal_information_candidate",
                    reason=(
                        "May identify, relate to, or reasonably link to a consumer "
                        "or household. Applicability and exceptions require review."
                    ),
                    citation_url=CA_URL,
                ),
            ]
        )

    if entity in {"US_SSN", "PASSPORT", "DRIVERS_LICENSE"}:
        mappings.append(
            RegulatoryMapping(
                framework="CCPA_CPRA",
                category="sensitive_personal_information_candidate",
                reason=(
                    "Candidate government identifier of a listed type. "
                    "Verify identifier type, linkage, applicability, and exceptions."
                ),
                citation_url=CA_URL,
            )
        )

    if entity in {"BANK_ACCOUNT", "PAYMENT_CARD", "ACCOUNT_IDENTIFIER"}:
        mappings.append(
            RegulatoryMapping(
                framework="CCPA_CPRA",
                category="financial_access_combination_review",
                reason=(
                    "Review whether the number is combined with a required security "
                    "code, access code, password, or credentials permitting access. "
                    "The number alone does not establish that condition."
                ),
                citation_url=CA_URL,
            )
        )

    label = "RESTRICTED" if entity in RESTRICTED else "CONFIDENTIAL"
    return label, mappings
