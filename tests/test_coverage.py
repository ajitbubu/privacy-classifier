"""Coverage expansion: country IDs, labeled IDs, sensitive terms, GLiNER2
labels, combined provider, and multi-jurisdiction policy. All values are
synthetic or published test numbers."""

import pytest

from pii_app import identifiers as ids
from pii_app.detect import (
    _GLINER_ALL,
    GLINER_LABELS,
    GLINER_SENSITIVE_LABELS,
    LABELED_IDS,
    OPF_LABELS,
    CombinedDetector,
    GLiNER2Detector,
    RuleDetector,
)
from pii_app.extract import extract
from pii_app.pipeline import Pipeline
from pii_app.policy import ENTITY_TRAITS, FRAMEWORKS, classify, document_notes
from pii_app.schema import Anchor, Detection, ScanError, Segment
from pii_app.sensitive import SENSITIVE_TERMS, SensitiveTermDetector


def seg(text: str) -> Segment:
    return Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))


def found(text: str, detector=None) -> list[tuple[str, str, str]]:
    detector = detector or RuleDetector()
    return [(d.entity, text[d.start:d.end], d.validation) for d in detector.detect(seg(text))]


def entities(text: str, detector=None) -> dict[str, str]:
    return {value: entity for entity, value, _ in found(text, detector)}


# ---------------------------------------------------------------------------
# Checksum validators
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "validator,valid,invalid",
    [
        (ids.aadhaar_valid, "2341 2341 2346", "2341 2341 2347"),
        (ids.nhs_valid, "943 476 5919", "943 476 5918"),
        (ids.iban_valid, "GB82 WEST 1234 5698 7654 32", "GB83 WEST 1234 5698 7654 32"),
        (ids.de_tax_id_valid, "86095742719", "86095742718"),
        (ids.ca_sin_valid, "046 454 286", "046 454 287"),
        (ids.au_medicare_valid, "2123 45670 1", "2123 45671 1"),
        (ids.au_tfn_valid, "123 456 782", "123 456 783"),
        (ids.cpf_valid, "529.982.247-25", "529.982.247-26"),
        (ids.nric_valid, "S1234567D", "S1234567A"),
        (ids.my_number_valid, "1234 5678 9018", "1234 5678 9019"),
        (ids.uk_ni_valid, "AB123456C", "QQ123456C"),
    ],
)
def test_validators(validator, valid, invalid):
    assert validator(valid)
    assert not validator(invalid)


@pytest.mark.parametrize(
    "validator,value",
    [
        (ids.aadhaar_valid, "2222 2222 2222"),
        (ids.nhs_valid, "000 000 0000"),
        (ids.cpf_valid, "000.000.000-00"),
        (ids.my_number_valid, "0000 0000 0000"),
        (ids.ca_sin_valid, "000 000 000"),
    ],
)
def test_all_same_digit_placeholders_fail_checksum(validator, value):
    # Several checksums accept all-zero strings; treat them as placeholders.
    assert not validator(value)


# ---------------------------------------------------------------------------
# Country ID rules: label + checksum outcomes
# ---------------------------------------------------------------------------


def test_labeled_valid_id_is_checksum_candidate():
    assert ("UK_NHS_NUMBER", "943 476 5919", "checksum_pass_not_issuance_verified") in found(
        "NHS number 943 476 5919"
    )


def test_labeled_placeholder_id_is_kept_for_review():
    assert (
        "IN_AADHAAR", "0000 1111 2222",
        "validation_failed_review_possible_placeholder_or_ocr",
    ) in found("Aadhaar 0000 1111 2222")


def test_unlabeled_numeric_id_is_not_reported_even_if_checksum_passes():
    # 9-12 digit checksums pass by chance about 1 in 10: a label is required.
    values = entities("Reference 943 476 5919 and 2341 2341 2346 and 123 456 782.")
    assert "943 476 5919" not in values or values["943 476 5919"] == "PHONE"
    assert "2341 2341 2346" not in values
    assert "123 456 782" not in values


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("transfer to GB82 WEST 1234 5698 7654 32 today", "GB82 WEST 1234 5698 7654 32",
         "BANK_ACCOUNT"),
        ("holder S1234567D", "S1234567D", "SG_NRIC"),
        ("ref 529.982.247-25", "529.982.247-25", "BR_CPF"),
    ],
)
def test_distinctive_formats_are_reported_without_label(text, value, entity):
    assert entities(text)[value] == entity


def test_distinctive_format_with_failed_checksum_needs_label():
    assert "S1234567A" not in entities("holder S1234567A")
    assert entities("NRIC S1234567A")["S1234567A"] == "SG_NRIC"


def test_label_does_not_reach_across_another_value():
    values = entities("Medicare number 2123 45670 1, TFN 123 456 782")
    assert values["2123 45670 1"] == "AU_MEDICARE_NUMBER"
    assert values["123 456 782"] == "TAX_ID"
    assert entities("Medicare 2123 45670 1, then 123 456 782").get("123 456 782") is None


def test_structure_only_id_requires_label():
    assert "ABCPE1234F" not in entities("code ABCPE1234F")
    assert ("IN_PAN", "ABCPE1234F", "structure_and_label_only") in found("PAN ABCPE1234F")


def test_labeled_nhs_number_is_not_reported_as_phone():
    results = found("NHS number 000 000 0000")
    assert [entity for entity, _, _ in results] == ["UK_NHS_NUMBER"]


def test_unlabeled_ten_digit_number_is_still_a_phone():
    assert entities("call 202 555 0142")["202 555 0142"] == "PHONE"


# ---------------------------------------------------------------------------
# Other format rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,value",
    [
        ("DOB 1988-04-17", "1988-04-17"),
        ("DOB: 04/17/1988", "04/17/1988"),
        ("my date of birth is March 14, 1990", "March 14, 1990"),
        ("born on 14 March 1990", "14 March 1990"),
    ],
)
def test_date_of_birth_formats(text, value):
    assert entities(text)[value] == "DATE_OF_BIRTH"


def test_unlabeled_date_is_not_date_of_birth():
    assert "2026-11-10" not in entities("appointment 2026-11-10")


def test_international_phone_and_no_duplicate_for_north_american():
    assert entities("phone +91-98765-43210")["+91-98765-43210"] == "PHONE"
    us = found("phone +1-202-555-0142")
    assert [(e, v) for e, v, _ in us] == [("PHONE", "+1-202-555-0142")]


def test_ipv6_mac_and_gps():
    values = entities("IPv6 2001:db8::42, MAC 02:00:00:12:34:56, GPS location 48.8566, 2.3522.")
    assert values["2001:db8::42"] == "IP_ADDRESS"
    assert values["02:00:00:12:34:56"] == "ONLINE_IDENTIFIER"
    assert values["48.8566, 2.3522"] == "PRECISE_GEOLOCATION"


def test_unlabeled_coordinates_and_times_are_not_reported():
    values = entities("ratio 48.8566, 2.3522 at 12:30:45")
    assert values == {}


def test_card_expiry_and_cvv_need_labels():
    assert entities("expiry 12/2030 CVV 123") == {
        "12/2030": "CARD_EXPIRY", "123": "CARD_SECURITY_CODE"
    }
    assert entities("ratio 12/2030 count 123") == {}


# ---------------------------------------------------------------------------
# Label-anchored identifiers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("passport CA-TEST-48291", "CA-TEST-48291", "PASSPORT"),
        ("passport identifier PASSPORT-TEST-7821", "PASSPORT-TEST-7821", "PASSPORT"),
        ("driver licence AU-TEST-59382", "AU-TEST-59382", "DRIVERS_LICENSE"),
        ("medical record MRN-CA-2048", "MRN-CA-2048", "MEDICAL_RECORD_NUMBER"),
        ("insurance claim CLAIM-TEST-7831", "CLAIM-TEST-7831", "INSURANCE_ID"),
        ("vehicle registration VEH-TEST-9021", "VEH-TEST-9021", "VEHICLE_ID"),
        ("cookie ID COOKIE-TEST-93ab7", "COOKIE-TEST-93ab7", "ONLINE_IDENTIFIER"),
        ("account ID USER-TEST-6639", "USER-TEST-6639", "ACCOUNT_IDENTIFIER"),
        ("username liam.chen.test.", "liam.chen.test", "USERNAME"),
        ("postcode SW1A 0AA", "SW1A 0AA", "POSTAL_CODE"),
        ("ZIP code 94105", "94105", "POSTAL_CODE"),
    ],
)
def test_labeled_identifiers(text, value, entity):
    assert entities(text)[value] == entity


def test_bank_account_label_wins_over_bare_account():
    results = found("bank account BANK-TEST-00123456")
    assert [(e, v) for e, v, _ in results] == [("BANK_ACCOUNT", "BANK-TEST-00123456")]


@pytest.mark.parametrize(
    "text", ["Employee Priya Mehta joined", "privacy policy v2", "username and password"]
)
def test_labeled_identifier_needs_a_plausible_token(text):
    assert entities(text) == {}


# ---------------------------------------------------------------------------
# Sensitive-category keywords
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,entity",
    [
        ("diagnosis Type 2 diabetes", "HEALTH_DATA"),
        ("blood group O+", "HEALTH_DATA"),
        ("genetic test pending", "GENETIC_DATA"),
        ("fingerprint template stored", "BIOMETRIC_DATA"),
        ("ethnicity Chinese", "RACIAL_ETHNIC_ORIGIN"),
        ("religion Buddhist", "RELIGIOUS_BELIEF"),
        ("sexual orientation bisexual", "SEX_LIFE_OR_ORIENTATION"),
        ("trade union member", "TRADE_UNION_MEMBERSHIP"),
        ("political affiliation listed", "POLITICAL_OPINION"),
        ("criminal record check", "CRIMINAL_RECORD"),
        ("annual salary EUR 78,000", "FINANCIAL_DETAILS"),
    ],
)
def test_sensitive_terms(text, entity):
    results = found(text, SensitiveTermDetector())
    assert entity in {e for e, _, _ in results}
    assert all(v == "keyword_only_requires_linkage_review" for _, _, v in results)


@pytest.mark.parametrize(
    "text", ["Christian Dior", "a race car", "first aids kit", "unionized workflow"]
)
def test_sensitive_terms_skip_names_and_ordinary_words(text):
    assert found(text, SensitiveTermDetector()) == []


# ---------------------------------------------------------------------------
# GLiNER2 labels and combined provider
# ---------------------------------------------------------------------------


def test_gliner_uses_all_42_card_labels():
    assert len(GLINER_LABELS) == 42
    assert not set(GLINER_LABELS) & set(GLINER_SENSITIVE_LABELS)


def test_gliner_broad_labels_are_not_refined():
    for label in ("account_number", "account_id", "sensitive_account_id"):
        assert GLINER_LABELS[label] == "ACCOUNT_IDENTIFIER"
    for label in ("sensitive_date", "document_date", "expiration_date", "transaction_date"):
        assert GLINER_LABELS[label] == "PRIVATE_DATE"


class FakeGliner:
    def __init__(self):
        self.labels = None

    def extract_entities(self, text, labels, **kwargs):
        self.labels = labels
        start = text.index("Buddhist")
        return {"entities": {
            "religion": [{"start": start, "end": start + 8, "text": "Buddhist",
                          "confidence": 0.9}],
            "tax_id": [],
        }}


def test_gliner_sensitive_labels_are_marked_outside_training_set():
    pytest.importorskip("torch")
    detector = GLiNER2Detector.__new__(GLiNER2Detector)
    detector.model = FakeGliner()
    results = detector.detect(seg("religion Buddhist"))

    assert set(detector.model.labels) == set(_GLINER_ALL)
    assert [(r.entity, r.validation) for r in results] == [
        ("RELIGIOUS_BELIEF", "model_candidate_label_outside_training_set")
    ]


class NamedDetector:
    def __init__(self, name, fail=False):
        self.name, self.fail = name, fail

    def detect(self, segment):
        if self.fail:
            raise ScanError("model_inference_failed")
        return [Detection(segment_id=segment.id, start=0, end=4, entity="PERSON",
                          detector=self.name)]


def test_combined_detector_keeps_each_detector_name():
    combined = CombinedDetector(NamedDetector("a/1"), NamedDetector("b/2"))
    assert combined.name == "a/1+b/2"
    assert [d.detector for d in combined.detect(seg("Anna"))] == ["a/1", "b/2"]


def test_combined_detector_failure_fails_scan():
    combined = CombinedDetector(NamedDetector("a/1"), NamedDetector("b/2", fail=True))
    with pytest.raises(ScanError):
        Pipeline(model_detector=combined).scan(b"Anna", "example.txt", ocr=False)


def test_combined_provider_requires_both_paths(monkeypatch):
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter+gliner2")
    monkeypatch.setenv("PII_OPF_MODEL_PATH", "/tmp/opf")
    monkeypatch.delenv("PII_GLINER2_MODEL_PATH", raising=False)
    with pytest.raises(ValueError, match="PII_GLINER2_MODEL_PATH"):
        load_settings()


def test_combined_provider_settings_and_factory(monkeypatch):
    import pii_app.providers as providers
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter+gliner2")
    monkeypatch.setenv("PII_OPF_MODEL_PATH", "/tmp/opf")
    monkeypatch.setenv("PII_GLINER2_MODEL_PATH", "/tmp/gliner")
    monkeypatch.setenv("PII_OPF_MODEL_REVISION", "abc123")
    monkeypatch.delenv("PII_GLINER2_MODEL_REVISION", raising=False)
    monkeypatch.setattr(providers, "OpenAIPrivacyDetector",
                        lambda path, device: NamedDetector(f"opf:{path}"))
    monkeypatch.setattr(providers, "GLiNER2Detector", lambda path: NamedDetector(f"gl:{path}"))

    settings = load_settings()
    detector = providers.build_model_detector(settings)

    assert settings.model_revision == "abc123+unpinned"
    assert detector.name == "opf:/tmp/opf+gl:/tmp/gliner"


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


def test_every_emittable_entity_has_a_policy_entry():
    emitted = (
        {e for _, e, _ in LABELED_IDS}
        | {rule.entity for rule in ids.ID_RULES}
        | set(_GLINER_ALL.values())
        | set(OPF_LABELS.values())
        | set(SENSITIVE_TERMS)
        | {"EMAIL", "PHONE", "US_SSN", "DATE_OF_BIRTH", "PAYMENT_CARD", "CARD_EXPIRY",
           "CARD_SECURITY_CODE", "IP_ADDRESS", "PRECISE_GEOLOCATION", "SECRET",
           "ONLINE_IDENTIFIER"}
    )
    assert emitted - set(ENTITY_TRAITS) == set()


@pytest.mark.parametrize(
    "entity", ["UK_NHS_NUMBER", "MEDICAL_RECORD_NUMBER", "AU_MEDICARE_NUMBER", "US_SSN",
               "IN_AADHAAR", "PASSPORT"]
)
def test_identifiers_are_not_special_category(entity):
    _, mappings = classify(entity)
    assert not any("special_category" in m.category for m in mappings)


def test_special_category_maps_across_frameworks():
    label, mappings = classify("HEALTH_DATA")
    pairs = {(m.framework, m.category) for m in mappings}

    assert label == "RESTRICTED"
    assert ("GDPR", "special_category_candidate") in pairs
    assert ("UK_GDPR", "special_category_candidate") in pairs
    assert ("LGPD_BRAZIL", "sensitive_personal_data_candidate") in pairs
    assert ("CCPA_CPRA", "sensitive_personal_information_candidate") in pairs
    assert ("APPI_JAPAN", "special_care_required_candidate") in pairs
    assert ("DPDP_INDIA", "digital_personal_data_candidate") in pairs
    assert not any(m.framework == "HIPAA" for m in mappings)


def test_political_opinion_is_not_ccpa_sensitive():
    _, mappings = classify("POLITICAL_OPINION")
    assert not any(m.framework == "CCPA_CPRA" and "sensitive" in m.category for m in mappings)


def test_hipaa_note_only_when_health_and_identifier_cooccur():
    assert document_notes({"HEALTH_DATA"}) == []
    assert document_notes({"MEDICAL_RECORD_NUMBER"}) == []
    assert sum("HIPAA" in n for n in document_notes({"HEALTH_DATA", "PERSON"})) == 1


def test_unverified_citations_are_flagged():
    _, mappings = classify("PERSON")
    by_framework = {m.framework: m.citation_verified for m in mappings}
    assert by_framework["DPDP_INDIA"] is False
    assert by_framework["UK_GDPR"] is True
    assert {f for f, (_, ok) in FRAMEWORKS.items() if not ok} == {
        "HIPAA", "DPDP_INDIA", "LGPD_BRAZIL", "PDPA_SINGAPORE"
    }


def test_broad_entities_stay_broad_in_policy():
    assert ENTITY_TRAITS["PRIVATE_DATE"] != ENTITY_TRAITS["DATE_OF_BIRTH"]
    _, mappings = classify("ACCOUNT_IDENTIFIER")
    assert not any(m.category.startswith("personal_") for m in mappings)


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------

SAMPLE = (
    "India - Aarav Sharma, DOB 1992-08-23, Aadhaar 0000 1111 2222, PAN AAAAA0000A, "
    "phone +91-00000-00000.\n"
    "UK - NHS number 000 000 0000, National Insurance number QQ123456C, "
    "diagnosis Type 2 diabetes, postcode SW1A 0AA.\n"
    "Singapore - NRIC S0000000A, ethnicity Chinese, religion Buddhist.\n"
)


def test_sample_end_to_end_without_raw_values():
    result = Pipeline().scan(SAMPLE.encode(), "sample.txt", ocr=False)
    found_entities = {f.entity for f in result.findings}

    assert {
        "DATE_OF_BIRTH", "IN_AADHAAR", "IN_PAN", "PHONE", "UK_NHS_NUMBER",
        "UK_NATIONAL_INSURANCE_NUMBER", "HEALTH_DATA", "POSTAL_CODE", "SG_NRIC",
        "RACIAL_ETHNIC_ORIGIN", "RELIGIOUS_BELIEF",
    } <= found_entities
    assert result.detection_mode == "rules_only"
    assert result.internal_label == "RESTRICTED"
    output = result.model_dump_json()
    for raw in ("0000 1111 2222", "AAAAA0000A", "QQ123456C", "S0000000A"):
        assert raw not in output


# ---------------------------------------------------------------------------
# India phones, IDs, health dates, marital status, device identifiers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,entity,value",
    [
        ("IMEI: 490154203237518", "DEVICE_IMEI", "490154203237518"),
        ("IMEI 49 015420 323751 8", "DEVICE_IMEI", "49 015420 323751 8"),
        ("Voter ID: ABC1234567", "IN_VOTER_ID", "ABC1234567"),
        ("EPIC no. XYZ9876543", "IN_VOTER_ID", "XYZ9876543"),
        ("Driving licence: MH12 20110012345", "DRIVERS_LICENSE", "MH12 20110012345"),
        ("DL No: KA0120150001234", "DRIVERS_LICENSE", "KA0120150001234"),
        ("Mobile: 98765 43210", "PHONE", "98765 43210"),
        ("Phone: 9876543210", "PHONE", "9876543210"),
        ("Landline 022-2345 6789", "PHONE", "022-2345 6789"),
        ("health insurance number HIN-12345678", "INSURANCE_ID", "HIN-12345678"),
        ("Date of admission: 2024-03-01", "DATE_OF_ADMISSION", "2024-03-01"),
        ("discharge date 05/03/2024", "DATE_OF_DISCHARGE", "05/03/2024"),
        ("Marital status: Married", "MARITAL_STATUS", "Married"),
        ("MAC 001a.2b3c.4d5e", "ONLINE_IDENTIFIER", "001a.2b3c.4d5e"),
        ("MAC: 2023.1104.0001", "ONLINE_IDENTIFIER", "2023.1104.0001"),
    ],
)
def test_india_health_device_rules(text, entity, value):
    assert entities(text).get(value) == entity


def test_labeled_imei_is_not_reported_as_payment_card():
    # A 15-digit IMEI passes Luhn; the IMEI label must win over the card rule.
    assert [e for e, _, _ in found("IMEI: 490154203237518")] == ["DEVICE_IMEI"]


def test_imei_with_bad_check_digit_is_flagged_for_review():
    assert found("IMEI: 490154203237519") == [
        ("DEVICE_IMEI", "490154203237519",
         "validation_failed_review_possible_placeholder_or_ocr")
    ]


def test_indian_licence_is_captured_whole_not_truncated_at_space():
    values = [v for e, v, _ in found("Driving licence: MH12 20110012345")
              if e == "DRIVERS_LICENSE"]
    assert values == ["MH12 20110012345"]


def test_indian_licence_with_unknown_state_is_flagged_for_review():
    assert found("Driving licence: ZZ12 20110012345") == [
        ("DRIVERS_LICENSE", "ZZ12 20110012345",
         "validation_failed_review_possible_placeholder_or_ocr")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "call 9876543210 now",          # bare 10 digits without a phone label
        "account 1234 98765 43210",     # tail of a longer digit group
        "ref 0123-4567-8901",           # 12 digits, not an 11-digit landline
        "build 2023.1104.0001",          # all-digit dot triple without MAC label
        "ABC1234567",                   # voter ID shape without a label
    ],
)
def test_india_and_device_rules_do_not_fire_without_evidence(text):
    assert not {"PHONE", "IN_VOTER_ID", "ONLINE_IDENTIFIER"} & {e for e, _, _ in found(text)}


def test_international_indian_number_is_reported_once():
    assert found("+91 98765 43210") == [
        ("PHONE", "+91 98765 43210", "international_format_candidate")
    ]


@pytest.mark.parametrize("text", ["DOA: 2024-03-01", "DOD 2024-03-05"])
def test_ambiguous_doa_dod_abbreviations_are_not_treated_as_hospital_dates(text):
    # DOA/DOD also mean "dead on arrival" / "date of death".
    assert not {"DATE_OF_ADMISSION", "DATE_OF_DISCHARGE"} & {e for e, _, _ in found(text)}


def test_marital_status_needs_label():
    assert "MARITAL_STATUS" not in {e for e, _, _ in found("She is married to the job.")}


def test_new_entities_map_without_special_category():
    for entity in ("DEVICE_IMEI", "IN_VOTER_ID", "MARITAL_STATUS",
                   "DATE_OF_ADMISSION", "DATE_OF_DISCHARGE"):
        _, mappings = classify(entity)
        assert not any("special" in m.category for m in mappings)
    assert classify("IN_VOTER_ID")[0] == "RESTRICTED"
    assert any(m.framework == "HIPAA" for m in classify("DATE_OF_ADMISSION")[1])


# ---------------------------------------------------------------------------
# Medical vocabulary, name fields, US addresses/licences, patient accounts
# ---------------------------------------------------------------------------


def sensitive(text: str) -> dict[str, str]:
    return entities(text, SensitiveTermDetector())


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("condition: hypertension", "hypertension", "MEDICAL_CONDITION"),
        ("history of rheumatoid arthritis", "rheumatoid arthritis", "MEDICAL_CONDITION"),
        ("Type 2 diabetes", "diabetes", "MEDICAL_CONDITION"),
        ("taking metformin daily", "metformin", "MEDICATION"),
        ("atorvastatin 20mg", "atorvastatin", "MEDICATION"),     # -statin stem
        ("lisinopril 10mg", "lisinopril", "MEDICATION"),         # -pril stem
        ("adalimumab injection", "adalimumab", "MEDICATION"),    # -mab stem
    ],
)
def test_medical_vocabulary(text, value, entity):
    assert sensitive(text).get(value) == entity


@pytest.mark.parametrize(
    "text", ["April showers", "Stockholm", "a survivor", "the reservoir", "Punjab"]
)
def test_drug_stems_do_not_match_ordinary_words(text):
    assert "MEDICATION" not in set(sensitive(text).values())


def test_gliner_medical_and_name_labels_map_to_specific_entities():
    assert GLINER_SENSITIVE_LABELS["medical_condition"] == "MEDICAL_CONDITION"
    assert GLINER_SENSITIVE_LABELS["medication"] == "MEDICATION"
    assert GLINER_LABELS["first_name"] == "FIRST_NAME"
    assert GLINER_LABELS["middle_name"] == "MIDDLE_NAME"
    assert GLINER_LABELS["last_name"] == "LAST_NAME"
    # OPF cannot split names; it must stay PERSON.
    assert OPF_LABELS["private_person"] == "PERSON"


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("First name: Priya", "Priya", "FIRST_NAME"),
        ("Given name = Aarav", "Aarav", "FIRST_NAME"),
        ("middle name is Kumar", "Kumar", "MIDDLE_NAME"),
        ("Last Name: O'Brien", "O'Brien", "LAST_NAME"),
        ("Surname - Müller", "Müller", "LAST_NAME"),
    ],
)
def test_name_fields(text, value, entity):
    assert entities(text).get(value) == entity


@pytest.mark.parametrize("text", ["on a first name basis", "last name: unknown"])
def test_name_fields_need_separator_and_capitalized_value(text):
    assert not {"FIRST_NAME", "LAST_NAME"} & {e for e, _, _ in found(text)}


@pytest.mark.parametrize(
    "text",
    ["PSC 1234, Box 5678, APO AE 09021", "Unit 2050 Box 4190, FPO AP 96522-4190",
     "CMR 450 Box 12, DPO AE 09001"],
)
def test_us_military_address(text):
    assert found(text) == [("ADDRESS", text, "us_military_address_format")]


@pytest.mark.parametrize(
    "text,value",
    [
        ("Driver's license: S123 456 789 012 issued by Michigan", "S123 456 789 012"),
        ("DL: D1234567", "D1234567"),
        ("driving license number 123 456 789", "123 456 789"),
    ],
)
def test_us_state_licence_formats_with_spaces(text, value):
    assert found(text) == [("DRIVERS_LICENSE", value, "label_and_us_state_format")]


def test_us_dl_states_identifies_candidate_states():
    assert "CA" in ids.us_dl_states("D1234567")
    assert ids.us_dl_states("S123 456 789 012") == ["FL", "IL", "MD", "MI", "MN"]
    assert ids.us_dl_states("5") == []           # too short
    assert ids.us_dl_states("ABCDEFGH") == []    # no digit
    assert ids.us_dl_states("11111111") == []    # placeholder


def test_indian_licence_still_wins_over_us_formats():
    assert found("Driving licence: MH12 20110012345") == [
        ("DRIVERS_LICENSE", "MH12 20110012345", "structure_and_label_only")
    ]


@pytest.mark.parametrize(
    "text,value",
    [("Patient account number: PA-889912", "PA-889912"), ("PAC: 77812345", "77812345")],
)
def test_patient_account_number(text, value):
    assert entities(text).get(value) == "PATIENT_ACCOUNT_NUMBER"


def test_new_entities_policy():
    for entity in ("MEDICAL_CONDITION", "MEDICATION"):
        _, mappings = classify(entity)
        assert any(m.framework == "GDPR" and "special" in m.category for m in mappings)
        assert not any(m.framework == "HIPAA" for m in mappings)  # health text alone
    for entity in ("FIRST_NAME", "LAST_NAME", "PATIENT_ACCOUNT_NUMBER"):
        _, mappings = classify(entity)
        assert any(m.framework == "HIPAA" for m in mappings)
        assert not any("special" in m.category for m in mappings)
    assert document_notes({"MEDICATION", "PATIENT_ACCOUNT_NUMBER"})


# ---------------------------------------------------------------------------
# CSV / XLSX: column headers as labels
# ---------------------------------------------------------------------------

CSV_SAMPLE = (
    b"First Name,DOB,MRN,HIN,Diagnosis\n"
    b"Priya,1990-01-02,MRN000123,HIN-5566,hypertension\n"
    b"John,1985-05-06,MRN000124,,asthma\n"
)


def test_csv_rows_are_scanned_with_column_headers():
    document = extract(CSV_SAMPLE, "patients.csv")
    header, row = document.segments[0], document.segments[1]
    assert header.text == "First Name\nDOB\nMRN\nHIN\nDiagnosis"
    assert row.text == (
        "First Name: Priya\nDOB: 1990-01-02\nMRN: MRN000123\nHIN: HIN-5566\n"
        "Diagnosis: hypertension"
    )
    assert [row.text[s:e] for s, e in row.label_spans] == [
        "First Name: ", "DOB: ", "MRN: ", "HIN: ", "Diagnosis: "
    ]
    assert row.anchor.path == "csv/row/2"
    assert any("CSV/XLSX" in note for note in document.warnings)


def test_csv_column_headers_drive_detection_and_are_reported_once():
    result = Pipeline().scan(CSV_SAMPLE, "patients.csv", ocr=False)
    by_row: dict[str, set[str]] = {}
    for f in result.findings:
        by_row.setdefault(f.anchor.path, set()).add(f.entity)

    assert by_row["csv/row/1"] == {"HEALTH_DATA"}  # "Diagnosis" header, once
    assert {"FIRST_NAME", "DATE_OF_BIRTH", "MEDICAL_RECORD_NUMBER", "INSURANCE_ID",
            "MEDICAL_CONDITION"} <= by_row["csv/row/2"]
    assert "HEALTH_DATA" not in by_row["csv/row/2"]
    # Empty HIN cell: the HIN label must not attach to the next column.
    assert "INSURANCE_ID" not in by_row["csv/row/3"]
    output = result.model_dump_json()
    assert "MRN000123" not in output and "Priya" not in output


def test_csv_semicolon_delimiter_is_detected():
    document = extract(b"Name;Phone\nA;98765 43210\n", "x.csv")
    assert document.segments[1].text == "Name: A\nPhone: 98765 43210"


def test_csv_must_be_utf8():
    with pytest.raises(ScanError) as error:
        extract("Name\nJosé\n".encode("latin-1"), "x.csv")
    assert error.value.code == "text_must_be_utf8"


def _xlsx(rows) -> bytes:
    import io

    import openpyxl

    workbook = openpyxl.Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_xlsx_rows_are_scanned_with_column_headers():
    import datetime

    data = _xlsx([["Date of birth", "Aadhaar", "Count"],
                  [datetime.datetime(1992, 8, 23), "2341 2341 2346", 3.0]])
    document = extract(data, "people.xlsx")
    assert document.segments[1].text == (
        "Date of birth: 1992-08-23\nAadhaar: 2341 2341 2346\nCount: 3"
    )
    assert document.segments[1].anchor.path == "xlsx/sheet/1/row/2"

    result = Pipeline().scan(data, "people.xlsx", ocr=False)
    assert {"DATE_OF_BIRTH", "IN_AADHAAR"} <= {f.entity for f in result.findings}


def test_invalid_xlsx_fails_explicitly():
    with pytest.raises(ScanError) as error:
        extract(b"not a zip file", "x.xlsx")
    assert error.value.code == "invalid_xlsx"


def test_xlsx_with_macros_is_rejected():
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/vbaProject.bin", b"\x00")
    with pytest.raises(ScanError) as error:
        extract(buffer.getvalue(), "x.xlsx")
    assert error.value.code == "macro_content_not_supported"


def test_spans_inside_label_spans_are_dropped_but_overlapping_spans_kept():
    class Fixed:
        name = "fixed"

        def detect(self, segment):
            if not segment.label_spans:  # header row segment
                return []
            return [
                Detection(segment_id=segment.id, start=0, end=9, entity="HEALTH_DATA",
                          detector=self.name),     # inside "Diagnosis: "
                Detection(segment_id=segment.id, start=0, end=15, entity="PERSON",
                          detector=self.name),     # crosses into the value
            ]

    pipeline = Pipeline()
    pipeline.detectors = [Fixed()]
    result = pipeline.scan(b"Diagnosis\nasthma\n", "x.csv", ocr=False)
    row = [f for f in result.findings if f.anchor.path == "csv/row/2"]
    assert [f.entity for f in row] == ["PERSON"]


# ---------------------------------------------------------------------------
# DOA/DOD column headers, bank context for "account number", labelled "gay"
# ---------------------------------------------------------------------------


def test_doa_dod_column_headers_are_hospital_dates():
    result = Pipeline().scan(b"DOA,DOD\n2024-03-01,2024-03-05\n", "x.csv", ocr=False)
    assert sorted((f.entity, f.validation) for f in result.findings) == [
        ("DATE_OF_ADMISSION", "column_header_and_format_only"),
        ("DATE_OF_DISCHARGE", "column_header_and_format_only"),
    ]


def test_doa_dod_in_prose_are_still_ignored():
    result = Pipeline().scan(b"DOA: 2024-03-01. DOD: 2024-03-05.", "x.txt", ocr=False)
    assert not result.findings


@pytest.mark.parametrize(
    "text",
    [
        "Bank: State Bank of India, account number: 001234567890",
        "Account number: 001234567890, IFSC SBIN0001234",
        "Account no 12345678, sort code 12-34-56",
    ],
)
def test_account_number_with_bank_context_is_bank_account(text):
    assert ("BANK_ACCOUNT", "label_and_token_with_bank_context") in {
        (e, v) for e, _, v in found(text)
    }


@pytest.mark.parametrize(
    "text", ["Account number: 001234567890", "Customer ID: C-889912, bank transfer"]
)
def test_account_number_without_bank_context_stays_generic(text):
    entities_found = {e for e, _, _ in found(text)}
    assert "ACCOUNT_IDENTIFIER" in entities_found
    assert "BANK_ACCOUNT" not in entities_found


def test_bank_context_in_csv_row():
    result = Pipeline().scan(
        b"Bank Name,Account Number\nHDFC Bank,50100123456789\n", "x.csv", ocr=False
    )
    assert "BANK_ACCOUNT" in {f.entity for f in result.findings}


@pytest.mark.parametrize("text", ["Orientation: gay", "sexual orientation is gay"])
def test_gay_counts_only_as_a_labelled_value(text):
    assert ("gay", "SEX_LIFE_OR_ORIENTATION") in sensitive(text).items()


@pytest.mark.parametrize("text", ["He is gay.", "a gay old time", "orientation session"])
def test_gay_without_label_is_not_reported(text):
    assert "gay" not in sensitive(text)


def test_gay_in_orientation_column_is_reported():
    result = Pipeline().scan(b"Name,Orientation\nA,gay\n", "x.csv", ocr=False)
    row = [f for f in result.findings if f.anchor.path == "csv/row/2"]
    assert [f.entity for f in row] == ["SEX_LIFE_OR_ORIENTATION"]


# ---------------------------------------------------------------------------
# Subnet masks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,value,validation",
    [
        ("netmask 255.255.255.0", "255.255.255.0", "contiguous_netmask_and_label"),
        ("ip 10.0.0.5 255.255.0.0", "255.255.0.0", "contiguous_netmask_format"),
        ("/25 is 255.255.255.128", "255.255.255.128", "contiguous_netmask_format"),
        ("255.0.0.0", "255.0.0.0", "contiguous_netmask_format"),
        ("Subnet mask: 255.255.255.255", "255.255.255.255", "contiguous_netmask_and_label"),
        ("mask 0.0.0.0", "0.0.0.0", "contiguous_netmask_and_label"),
    ],
)
def test_subnet_mask(text, value, validation):
    assert ("SUBNET_MASK", value, validation) in found(text)


@pytest.mark.parametrize(
    "text,value",
    [
        ("from 255.255.0.255", "255.255.0.255"),   # not contiguous
        ("from 192.168.1.10", "192.168.1.10"),
        ("broadcast 255.255.255.255", "255.255.255.255"),  # no mask label
        ("server 128.0.0.0", "128.0.0.0"),          # /1 without label: host address
    ],
)
def test_non_masks_stay_ip_addresses(text, value):
    assert entities(text).get(value) == "IP_ADDRESS"


def test_subnet_mask_is_not_personal_data():
    _, mappings = classify("SUBNET_MASK")
    assert mappings == []
    assert "IP_ADDRESS" not in {e for e, _, _ in found("netmask 255.255.255.0")}


# ---------------------------------------------------------------------------
# Regulation gaps: children, citizenship, protected classes, neural data,
# Singapore IDs, aliases, security answers, message contents, combinations
# ---------------------------------------------------------------------------

from datetime import date  # noqa: E402

from pii_app.detect import dob_ages  # noqa: E402

TODAY = date(2026, 11, 10)


def rules_on(text: str) -> list[tuple[str, str, str]]:
    return found(text, RuleDetector(today=TODAY))


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("Age: 15", "15", "CHILD_AGE"),
        ("aged 42", "42", "AGE"),
        ("a 7-year-old boy", "7", "CHILD_AGE"),
        ("18 months old", "18", "CHILD_AGE"),
        ("DOB: 2012-05-01", "2012-05-01", "CHILD_AGE"),
    ],
)
def test_age_and_child_indicators(text, value, entity):
    assert entity in {e for e, v, _ in rules_on(text) if v == value}


@pytest.mark.parametrize(
    "text", ["page 15", "average 45", "age 5 days", "DOB 1990-01-02", "Age: 200"]
)
def test_no_child_age_without_evidence(text):
    assert "CHILD_AGE" not in {e for e, _, _ in rules_on(text)}


def test_dob_ages_handles_birthdays_and_ambiguous_numeric_dates():
    assert dob_ages("2008-11-10", TODAY) == [18]      # birthday today
    assert dob_ages("2008-11-11", TODAY) == [17]      # turns 18 tomorrow
    assert dob_ages("3 March 2008", TODAY) == [18]
    assert sorted(dob_ages("05/06/2009", TODAY)) == [17, 17]
    assert dob_ages("31/31/2009", TODAY) == []        # no valid reading
    assert dob_ages("2030-01-01", TODAY) == []        # in the future


def test_dob_at_18_is_not_child_but_17_is():
    assert "CHILD_AGE" not in {e for e, _, _ in rules_on("DOB: 2008-11-10")}
    assert "CHILD_AGE" in {e for e, _, _ in rules_on("DOB: 2008-11-11")}


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("Citizenship: Indian", "Indian", "CITIZENSHIP_IMMIGRATION_STATUS"),
        ("immigration status pending", "immigration status", "CITIZENSHIP_IMMIGRATION_STATUS"),
        ("H-1B visa holder", "H-1B", "CITIZENSHIP_IMMIGRATION_STATUS"),
        ("green card holder", "green card", "CITIZENSHIP_IMMIGRATION_STATUS"),
        ("Nationality: United Kingdom", "United Kingdom", "NATIONAL_ORIGIN"),
        ("Gender: Female", "Female", "GENDER"),
        ("Sex: M", "M", "GENDER"),
        ("identifies as non-binary", "non-binary", "GENDER_IDENTITY"),
        ("veteran status", "veteran status", "VETERAN_STATUS"),
        ("EEG recording", "EEG", "NEURAL_DATA"),
        ("brain-computer interface", "brain-computer interface", "NEURAL_DATA"),
        ("philosophical beliefs", "philosophical beliefs", "RELIGIOUS_BELIEF"),
    ],
)
def test_ccpa_gap_terms(text, value, entity):
    assert sensitive(text).get(value) == entity


@pytest.mark.parametrize(
    "text", ["immigration policy debate", "sex: unknown", "Gender: tbd", "Sexton: M"]
)
def test_ccpa_gap_terms_need_status_or_label(text):
    assert not {"CITIZENSHIP_IMMIGRATION_STATUS", "GENDER"} & set(sensitive(text).values())


@pytest.mark.parametrize(
    "text,value,entity",
    [
        ("FIN: M1234567K", "M1234567K", "SG_NRIC"),
        ("Work permit no: 0123456789", "0123456789", "WORK_PERMIT_NUMBER"),
        ("Birth certificate number: T0812345A", "T0812345A", "BIRTH_CERTIFICATE_NUMBER"),
        ("RFID tag: E200-3412", "E200-3412", "ONLINE_IDENTIFIER"),
        ("Name: John Smith aka Johnny", "Johnny", "ALIAS"),
        ("Alias: Big Tony", "Big Tony", "ALIAS"),
        ("Mother's maiden name: Fernandes", "Fernandes", "SECRET"),
        ("Security answer = blue whale", "blue whale", "SECRET"),
    ],
)
def test_identifier_gap_rules(text, value, entity):
    assert entity in {e for e, v, _ in rules_on(text) if v == value}


def test_m_series_fin_needs_label():
    assert "SG_NRIC" not in {e for e, _, _ in rules_on("M1234567K")}


def test_email_header_block_marks_communication_content():
    text = "From: a@example.com\nSent: Monday\nTo: b@example.com\nSubject: Salary\n\nHi"
    spans = [(v, val) for e, v, val in rules_on(text) if e == "COMMUNICATION_CONTENT"]
    assert spans == [(text[:text.index("\n\n")], "email_header_block")]


def test_header_lines_without_from_and_subject_are_not_messages():
    text = "To: everyone\nDate: today\nCc: team\n"
    assert "COMMUNICATION_CONTENT" not in {e for e, _, _ in rules_on(text)}


def test_gap_entities_policy():
    for entity in ("CITIZENSHIP_IMMIGRATION_STATUS", "NEURAL_DATA", "COMMUNICATION_CONTENT"):
        label, mappings = classify(entity)
        assert label == "RESTRICTED"
        assert any(m.framework == "CCPA_CPRA" and "sensitive" in m.category for m in mappings)
        assert not any(m.framework == "GDPR" and "special" in m.category for m in mappings)
    for entity in ("AGE", "GENDER", "GENDER_IDENTITY", "NATIONAL_ORIGIN", "VETERAN_STATUS"):
        _, mappings = classify(entity)
        assert any(m.category == "protected_classification_candidate" for m in mappings)
        assert not any("special" in m.category for m in mappings)
    label, mappings = classify("CHILD_AGE")
    assert label == "RESTRICTED"
    assert {"DPDP_INDIA", "GDPR", "CCPA_CPRA"} <= {m.framework for m in mappings}
    assert classify("WORK_PERMIT_NUMBER")[0] == "RESTRICTED"


def test_account_and_password_combination_note():
    notes = document_notes({"USERNAME", "SECRET"})
    assert any("1798.140(ae)(1)(B)" in n for n in notes)
    assert not any("1798.140(ae)(1)(B)" in n for n in document_notes({"USERNAME"}))


def test_pdpa_significant_harm_combination_note():
    assert any("Notification of Data Breaches" in n
               for n in document_notes({"SG_NRIC", "BANK_ACCOUNT"}))
    assert any("Notification of Data Breaches" in n
               for n in document_notes({"PERSON", "CHILD_AGE"}))
    assert not any("Notification of Data Breaches" in n
                   for n in document_notes({"PERSON", "EMAIL"}))


def test_new_gliner_zero_shot_labels():
    for label, entity in [("citizenship_or_immigration_status", "CITIZENSHIP_IMMIGRATION_STATUS"),
                          ("gender", "GENDER"), ("age", "AGE"), ("nationality", "NATIONAL_ORIGIN"),
                          ("gender_identity", "GENDER_IDENTITY"),
                          ("veteran_status", "VETERAN_STATUS"), ("alias", "ALIAS")]:
        assert GLINER_SENSITIVE_LABELS[label] == entity
