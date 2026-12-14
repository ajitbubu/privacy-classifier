"""GLiNER2 output shaping (gap T30): the parts of an address become one finding, a plain
date label finds ordinary dates, and one finding is kept per span and entity. A fake model
stands in; tests/integration/test_model_integration.py checks the same on the real checkpoint."""

import pytest

from pii_app.detectors.detect import DEFAULT_GLINER_LABELS, GLiNER2Detector
from pii_app.resolution.resolve import REVIEW
from pii_app.schema import Anchor, Segment

pytest.importorskip("torch")


class FakeGliner:
    def __init__(self, *hits):
        self.hits = hits  # (label, exact text, score)

    def extract_entities(self, text, labels, threshold, **kwargs):
        entities = {}
        for label, word, score in self.hits:
            if score >= threshold:
                start = text.index(word)
                entities.setdefault(label, []).append(
                    {"start": start, "end": start + len(word), "text": word, "confidence": score})
        return {"entities": entities}


def detect(text, *hits):
    detector = GLiNER2Detector.__new__(GLiNER2Detector)
    detector.model = FakeGliner(*hits)
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))
    return sorted((d.entity, text[d.start:d.end], d.score, d.validation)
                  for d in detector.detect(segment))


# gap T30
def test_a_street_and_the_parts_after_it_become_one_address():
    text = "Lives at 238 Hill Crescent, Springfield, IL 62752 now."
    found = detect(text,
                   ("street_address", "238 Hill Crescent", 1.0),
                   ("address", "238 Hill Crescent, Springfield, IL 62752", 0.6),
                   ("city", "Springfield", 0.9), ("state_or_region", "IL", 0.8),
                   ("postal_code", "62752", 1.0))
    assert found == [
        ("ADDRESS", "238 Hill Crescent, Springfield, IL 62752", 0.8, "model_candidate"),
        ("LOCATION", "IL", 0.8, "model_candidate"),
        ("LOCATION", "Springfield", 0.9, "model_candidate"),
        ("POSTAL_CODE", "62752", 1.0, "model_candidate"),
    ]


# gap T30
def test_an_address_over_several_lines_is_one_finding():
    text = "42 Lake View Road\nPune 411001\nIndia"
    found = detect(text, ("street_address", "42 Lake View Road", 1.0), ("city", "Pune", 1.0),
                   ("postal_code", "411001", 1.0), ("country", "India", 1.0))
    assert ("ADDRESS", text, 1.0, "model_candidate") in found


# gap T30
def test_an_address_with_a_part_for_review_is_for_review():
    text = "at 78 Park Avenue, Leeds LS1 1AP"
    found = detect(text, ("street_address", "78 Park Avenue", 1.0), ("city", "Leeds", 0.4),
                   ("postal_code", "LS1 1AP", 1.0))
    assert ("ADDRESS", "78 Park Avenue, Leeds LS1 1AP", 0.4, REVIEW) in found


# gap T30
def test_parts_that_do_not_follow_directly_are_not_joined():
    text = "78 Park Avenue is far from the city of Leeds. Postcode LS1 1AP."
    found = detect(text, ("street_address", "78 Park Avenue", 1.0), ("city", "Leeds", 1.0),
                   ("postal_code", "LS1 1AP", 1.0))
    assert [item for item in found if item[0] == "ADDRESS"] == [
        ("ADDRESS", "78 Park Avenue", 1.0, "model_candidate")]
    # A city with no street before it is not an address.
    assert detect("Leeds LS1 1AP", ("city", "Leeds", 1.0), ("postal_code", "LS1 1AP", 1.0)) == [
        ("LOCATION", "Leeds", 1.0, "model_candidate"),
        ("POSTAL_CODE", "LS1 1AP", 1.0, "model_candidate")]


# gap T30
def test_the_plain_date_label_is_broad_and_only_ever_for_review():
    by_label = {item.label: item for item in DEFAULT_GLINER_LABELS}
    date = by_label["date"]
    assert (date.entity, date.trained, date.review_only) == ("PRIVATE_DATE", False, True)

    text = "Born 1964-04-07. Next appointment: 6 August 2026."
    found = detect(text, ("date_of_birth", "1964-04-07", 1.0), ("date", "1964-04-07", 0.6),
                   ("date", "6 August 2026", 0.82), ("transaction_date", "6 August 2026", 0.18))
    assert found == [
        ("DATE_OF_BIRTH", "1964-04-07", 1.0, "model_candidate"),  # the narrower finding stays
        ("PRIVATE_DATE", "6 August 2026", 0.82, REVIEW),  # gap T32: never accepted alone
    ]
    # Less sure of the date of birth than of the date: both are kept, neither is dropped.
    found = detect("on 6 August 2026", ("date_of_birth", "6 August 2026", 0.8),
                   ("date", "6 August 2026", 0.86))
    assert found == [("DATE_OF_BIRTH", "6 August 2026", 0.8, "model_candidate"),
                     ("PRIVATE_DATE", "6 August 2026", 0.86, REVIEW)]


# gap T30
def test_one_finding_is_kept_per_span_and_entity():
    text = "Invoice dated 2025-06-16, due 30 June 2025."
    found = detect(text,
                   ("sensitive_date", "2025-06-16", 0.60), ("date", "2025-06-16", 0.89),
                   ("expiration_date", "30 June 2025", 0.94),
                   ("transaction_date", "30 June 2025", 0.96), ("date", "30 June 2025", 0.75))
    assert found == [
        ("PRIVATE_DATE", "2025-06-16", 0.60, "model_candidate"),    # accepted before for review
        ("PRIVATE_DATE", "30 June 2025", 0.96, "model_candidate"),  # then the higher score
    ]
    # For review only: the higher score.
    assert detect("on 2025-06-16", ("sensitive_date", "2025-06-16", 0.36),
                  ("document_date", "2025-06-16", 0.40)) == [
        ("PRIVATE_DATE", "2025-06-16", 0.40, REVIEW)]


# web W35 (found testing a filled bank form): "Debit card", a product on the form, was scored
# as a card number above the threshold and redacted by default. A number-type span with no
# digit is not accepted on its score: it is kept for a person to decide, never dropped.
def test_a_number_type_span_without_a_digit_needs_a_person():
    from pii_app.resolution.resolve import NO_DIGITS

    text = "Services: Debit card. Card 4111 1111 1111 1111. Phone: call the branch. Tel +91 98765 43210"
    found = detect(text,
                   ("payment_card", "Debit card", 0.9),
                   ("card_number", "4111 1111 1111 1111", 0.95),
                   ("phone_number", "call the branch", 0.8),
                   ("phone_number", "+91 98765 43210", 0.9))
    assert found == [
        ("PAYMENT_CARD", "4111 1111 1111 1111", 0.95, "model_candidate"),
        ("PAYMENT_CARD", "Debit card", 0.9, NO_DIGITS),
        ("PHONE", "+91 98765 43210", 0.9, "model_candidate"),
        ("PHONE", "call the branch", 0.8, NO_DIGITS),
    ]


# gap T68: a criminal record starts at the record, not at the article before it, whatever the
# fine-tuned model returns; other entities keep their span
@pytest.mark.parametrize("returned, kept", [
    ("a 2011 conviction for assault", "2011 conviction for assault"),
    ("An 2011 conviction for assault", "2011 conviction for assault"),
    ("the 2011 conviction for assault", "2011 conviction for assault"),
    ("2011 conviction for assault", "2011 conviction for assault"),  # already without one
])
def test_a_criminal_records_leading_article_is_trimmed(returned, kept):
    text = f"Records show {returned} in the file."
    [(entity, value, score, _)] = detect(text, ("criminal_record", returned, 0.9))
    assert (entity, value, score) == ("CRIMINAL_RECORD", kept, 0.9)


# gap T76: a tax ID starts at the number, not at its label, whatever the fine-tuned model
# returns; synthetic numbers
@pytest.mark.parametrize("returned, kept", [
    ("TIN 96-2784143", "96-2784143"),
    ("EIN: 10-2445759", "10-2445759"),
    ("ITIN #912-70-1234", "912-70-1234"),
    ("Tax ID No. 25-5602834", "25-5602834"),
    ("tax identification number 48-9000169", "48-9000169"),
    ("78-1456079", "78-1456079"),  # already without one
])
def test_a_tax_ids_leading_label_is_trimmed(returned, kept):
    text = f"Payee record: {returned} on file."
    [(entity, value, score, _)] = detect(text, ("tax_id", returned, 0.9))
    assert (entity, value, score) == ("TAX_ID", kept, 0.9)


def test_a_tax_id_label_without_a_number_after_it_is_left_alone():
    # nothing numeric follows the label: no trim (the digit rule decides about the span)
    assert detect("Tax ID pending", ("tax_id", "Tax ID pending", 0.9))[0][1] == "Tax ID pending"
    # another entity that starts with the same letters keeps its span
    assert detect("TIN 12 Main St", ("address", "TIN 12 Main St", 0.9))[0][1] == "TIN 12 Main St"


def test_only_criminal_records_are_trimmed():
    text = "She has a migraine; notes mention an antacid."
    found = detect(text, ("medical_condition", "a migraine", 0.9))
    assert [value for _, value, _, _ in found] == ["a migraine"]
    # a span that is only an article and a space is left alone (nothing would remain)
    assert detect("x a y", ("criminal_record", "a", 0.9))[0][1] == "a"


# gap T77: a surname the model also reads as an ethnicity is a name, not GDPR Article 9 data;
# synthetic names
def test_a_special_category_read_from_a_name_is_dropped_and_the_name_kept():
    text = "First name: Sam\nLast name: Iyer\n"
    found = detect(text, ("first_name", "Sam", 1.0), ("last_name", "Iyer", 1.0),
                   ("ethnicity", "Iyer", 0.97))
    assert [entity for entity, *_ in found] == ["FIRST_NAME", "LAST_NAME"]
    # inside a whole name too, and for a religion read from one
    found = detect("Signed: Mary Christian", ("person", "Mary Christian", 0.9),
                   ("religion", "Christian", 0.9))
    assert [entity for entity, *_ in found] == ["PERSON"]


def test_a_special_category_the_model_is_surer_of_than_the_name_stays():
    found = detect("Ethnicity: Punjabi", ("ethnicity", "Punjabi", 0.95), ("last_name", "Punjabi", 0.6))
    assert {entity for entity, *_ in found} == {"RACIAL_ETHNIC_ORIGIN", "LAST_NAME"}


def test_a_special_category_beside_a_name_is_not_touched():
    found = detect("Sunita Verma, Punjabi background", ("person", "Sunita Verma", 1.0),
                   ("ethnicity", "Punjabi", 0.8))
    assert {entity for entity, *_ in found} == {"PERSON", "RACIAL_ETHNIC_ORIGIN"}
    # a nationality is not a name reading this rule covers
    found = detect("Last name: Kenyan", ("last_name", "Kenyan", 1.0), ("nationality", "Kenyan", 0.9))
    assert {entity for entity, *_ in found} == {"LAST_NAME", "NATIONAL_ORIGIN"}


# gap T77: a card's expiry is not also a plain date, nor its security code a secret, where the
# model is at least as sure of the narrower finding; synthetic card details
def test_a_card_expiry_and_security_code_are_not_also_a_date_and_a_secret():
    text = "Card expires 06/29, security code 554."
    found = detect(text, ("card_expiry", "06/29", 1.0), ("date", "06/29", 1.0),
                   ("card_cvv", "554", 1.0), ("secret", "554", 0.69))
    assert [entity for entity, *_ in found] == ["CARD_EXPIRY", "CARD_SECURITY_CODE"]


def test_a_broad_finding_the_model_is_surer_of_stays_beside_the_narrow_one():
    found = detect("Card expires 06/29.", ("card_expiry", "06/29", 0.6), ("date", "06/29", 0.9))
    assert {entity for entity, *_ in found} == {"CARD_EXPIRY", "PRIVATE_DATE"}
    # a secret on another span is untouched
    found = detect("code 554, pin 7781", ("card_cvv", "554", 1.0), ("secret", "7781", 0.8))
    assert {entity for entity, *_ in found} == {"CARD_SECURITY_CODE", "SECRET"}


# gap T81: an email address the model also reads as a date is an email, never a date;
# synthetic addresses
def test_a_date_holding_an_at_sign_is_dropped_and_the_email_kept():
    text = "Email: sam.iyer@example.org, born 12/03/1990."
    found = detect(text, ("email", "sam.iyer@example.org", 1.0),
                   ("date", "sam.iyer@example.org", 0.83),
                   ("date_of_birth", "iyer@example", 0.6), ("date_of_birth", "12/03/1990", 1.0))
    assert [(entity, value) for entity, value, *_ in found] == [
        ("DATE_OF_BIRTH", "12/03/1990"), ("EMAIL", "sam.iyer@example.org")]


def test_a_date_without_an_at_sign_is_untouched():
    found = detect("Seen on 2024-05-01 by ops42", ("date", "2024-05-01", 0.9),
                   ("date", "ops42", 0.5))
    assert [value for _, value, *_ in found] == ["2024-05-01", "ops42"]


# gap T109: a given name the model also gives as a middle name, on the same span, is one name
def test_a_middle_name_on_a_first_or_last_names_span_is_dropped():
    found = detect("1 NOVAK\n2 YUKI\n", ("first_name", "YUKI", 1.0), ("middle_name", "YUKI", 0.9),
                   ("last_name", "NOVAK", 0.8), ("middle_name", "NOVAK", 0.8))
    assert [(entity, value) for entity, value, *_ in found] == [
        ("FIRST_NAME", "YUKI"), ("LAST_NAME", "NOVAK")]


def test_a_middle_name_the_model_is_surer_of_or_elsewhere_stays():
    found = detect("Ann Lee Park", ("first_name", "Lee", 0.5), ("middle_name", "Lee", 0.9),
                   ("middle_name", "Ann Lee", 0.9))
    assert [(entity, value) for entity, value, *_ in found] == [
        ("FIRST_NAME", "Lee"), ("MIDDLE_NAME", "Ann Lee"), ("MIDDLE_NAME", "Lee")]


# gap T110 (the user, 2026-12-03: "Licence layout rule"): on a licence the surname is where it is
# printed, for review. Synthetic card text in the two layouts of the public specimen licences.
NJ_CARD = ("NEW JERSEY\nDL X1234 56789 01234 CLASS D\nvos 03-14-1975\n"
           "iss 01-05-2022 exp 01-12-2026\nOKAFOR m\u201d \u00a2\nNORA\n\n12 MILL ROAD\n")
AAMVA_CARD = ("SEDAN. \u00b0. 87654321\nClass D\n\n1 SAMPLERS Sooo A A\n2 JANICE he P|\n"
              "15Sex16Hgt 3DOB\nF 5'-04\" 04/30/1970\n")
CARD_HITS = {NJ_CARD: [("drivers_license_number", "X1234 56789 01234", 1.0),
                       ("date_of_birth", "03-14-1975", 1.0), ("first_name", "NORA", 1.0)],
             AAMVA_CARD: [("drivers_license_number", "87654321", 1.0),
                          ("date_of_birth", "04/30/1970", 1.0), ("first_name", "JANICE", 1.0)]}


def _surnames(found):
    return [(value, score, validation) for entity, value, score, validation in found
            if entity == "LAST_NAME"]


@pytest.mark.parametrize("text, surname", [(NJ_CARD, "OKAFOR"), (AAMVA_CARD, "SAMPLERS")])
def test_a_licence_surname_is_taken_from_where_it_is_printed_for_review(text, surname):
    from pii_app.resolution.resolve import LICENCE_LAYOUT, NEEDS_PERSON

    assert _surnames(detect(text, *CARD_HITS[text])) == [(surname, None, LICENCE_LAYOUT)]
    assert LICENCE_LAYOUT in NEEDS_PERSON  # kept until a person decides, never settled alone


def test_no_licence_surname_without_a_licence_number_and_a_birth_date():
    hits = [h for h in CARD_HITS[NJ_CARD] if h[0] != "drivers_license_number"]
    assert _surnames(detect(NJ_CARD, *hits)) == []
    hits = [h for h in CARD_HITS[NJ_CARD] if h[0] != "date_of_birth"]
    assert _surnames(detect(NJ_CARD, *hits)) == []


def test_card_words_and_names_after_a_label_are_never_a_licence_surname():
    hits = CARD_HITS[NJ_CARD]
    above = NJ_CARD.replace("OKAFOR m\u201d \u00a2\n", "CLASS D NONE\n")
    assert _surnames(detect(above, *hits)) == []
    labelled = NJ_CARD.replace("\nNORA\n", "\nFirst name: NORA\n")
    assert _surnames(detect(labelled, *hits)) == []
    lower = NJ_CARD.replace("OKAFOR", "Okafor")  # not printed in capitals
    assert _surnames(detect(lower, *hits)) == []


def test_a_surname_the_model_found_is_not_added_again():
    found = detect(NJ_CARD, *CARD_HITS[NJ_CARD], ("last_name", "OKAFOR", 0.9))
    assert _surnames(found) == [("OKAFOR", 0.9, "model_candidate")]
    found = detect(NJ_CARD, *CARD_HITS[NJ_CARD], ("city", "OKAFOR", 0.9))
    assert _surnames(found) == []
