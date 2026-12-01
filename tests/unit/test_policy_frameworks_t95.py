"""Frameworks added in gap T95: Malaysia and Thailand PDPA, Quebec Law 25, the US state privacy
laws, COPPA and BIPA, as candidate mappings with packs."""

import pytest

from pii_app.policy import catalog, policy

NEW = {"PDPA_MALAYSIA", "PDPA_THAILAND", "QUEBEC_LAW25", "US_STATE_PRIVACY", "COPPA",
       "BIPA_ILLINOIS"}


# gap T95
@pytest.mark.parametrize("entity,framework,category", [
    ("HEALTH_DATA", "PDPA_MALAYSIA", "sensitive_personal_data_candidate"),
    ("BIOMETRIC_DATA", "PDPA_MALAYSIA", "sensitive_personal_data_candidate"),
    ("TRADE_UNION_MEMBERSHIP", "PDPA_THAILAND", "sensitive_data_candidate"),
    ("MEDICAL_CONDITION", "QUEBEC_LAW25", "sensitive_information_candidate"),
    ("GENDER_IDENTITY", "US_STATE_PRIVACY", "sensitive_data_candidate"),
    ("PRECISE_GEOLOCATION", "US_STATE_PRIVACY", "sensitive_data_candidate"),
    ("CHILD_AGE", "COPPA", "child_under_13_review"),
    ("BIOMETRIC_DATA", "BIPA_ILLINOIS", "biometric_identifier_candidate"),
    ("EMAIL", "PDPA_MALAYSIA", "personal_data_candidate"),
    ("EMAIL", "QUEBEC_LAW25", "personal_information_candidate"),
])
def test_new_framework_mappings(entity, framework, category):
    assert (framework, category) in {(m.framework, m.category) for m in policy.classify(entity)[1]}


# gap T95
def test_no_claim_beyond_the_lists():
    def categories(entity, framework):
        return {m.category for m in policy.classify(entity)[1] if m.framework == framework}
    # trade union membership is not in Malaysia's s. 4 list: personal data only
    assert categories("TRADE_UNION_MEMBERSHIP", "PDPA_MALAYSIA") == {"personal_data_candidate"}
    # an identifier is never sensitive under the new frameworks
    for framework in ("PDPA_MALAYSIA", "PDPA_THAILAND", "QUEBEC_LAW25", "US_STATE_PRIVACY"):
        assert categories("UK_NHS_NUMBER", framework) <= {"personal_data_candidate",
                                                         "personal_information_candidate"}
    # COPPA and BIPA are not general personal-data laws
    assert not categories("EMAIL", "COPPA") and not categories("EMAIL", "BIPA_ILLINOIS")


# gap T95
def test_every_new_mapping_is_a_candidate_with_an_unverified_citation():
    for framework in NEW:
        url, verified = policy.FRAMEWORKS[framework]
        assert url.startswith("https://") and verified is False


# gap T95
def test_the_dpdp_child_note_names_the_rules():
    reason = next(m.reason for m in policy.classify("CHILD_AGE")[1]
                  if m.category == "child_personal_data_candidate")
    assert "DPDP Rules, 2025" in reason and "May 2027" in reason


# gap T95
def test_packs_exist_for_the_new_frameworks():
    ids = {p["id"] for p in catalog.build_catalog()["packs"]}
    assert NEW <= ids
