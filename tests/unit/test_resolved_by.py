"""`resolved_by` on every span (gap T51a; engine plan R-DET-11): what settled it, read from
its validation code; None while it still needs review."""

import pytest

from pii_app.resolution.resolve import (
    BY_ADJUDICATOR,
    BY_COLUMN,
    BY_CONTEXT,
    BY_POLICY,
    BY_VERIFIER,
    REVIEW,
)
from pii_app.schema import Detection, resolved_by


@pytest.mark.parametrize("validation, expected", [
    ("model_candidate", "threshold"),
    (BY_CONTEXT, "context"), (BY_COLUMN, "context"),
    (BY_VERIFIER, "verifier"), (BY_POLICY, "policy"),
    (BY_ADJUDICATOR, "adjudicator"),  # gap T49
    (REVIEW, None),
    ("keyword_only_requires_linkage_review", None),
    ("validation_failed_review_possible_placeholder_or_ocr", None),
    ("checksum_pass", "rule"), ("format_candidate", "rule"), ("dictionary_checksum_pass", "rule"),
])
def test_resolved_by_from_the_validation_code(validation, expected):
    assert resolved_by(validation) == expected
    detection = Detection(segment_id="s1", start=0, end=1, entity="EMAIL", detector="d",
                          validation=validation)
    assert detection.resolved_by == expected
    assert detection.model_dump()["resolved_by"] == expected
    assert Detection(**detection.model_dump()).validation == validation  # read back unchanged


# Regression (/review of PR #8): resolved_by added a key to every finding of the public
# result, so the result's schema version says so.
def test_the_result_schema_version_names_the_added_field():
    from pii_app.schema import ScanResult

    # 1.1 added resolved_by; 1.2 (gap T70) added legally_reviewed and reviewed_on to mappings
    assert ScanResult.model_fields["schema_version"].default == "1.2"
