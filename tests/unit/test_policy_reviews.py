"""Policy versions and legal review sign-offs (gap T70): the content of a policy version is
locked by its fingerprint; a mapping is legally reviewed only under a sign-off that covers the
current version and its framework; none is recorded yet."""

import json
import subprocess
import sys

from pii_app.policy import policy, reviews
from pii_app.policy.policy import POLICY_VERSION, classify
from pii_app.policy.reviews import Review, policy_fingerprint, review_for, status


def test_the_current_policy_content_is_the_recorded_versions():
    """A mapping changed without a new version fails here: bump POLICY_VERSION in policy.py
    and add its fingerprint to reviews.VERSIONS (a sign-off never carries over)."""
    assert reviews.VERSIONS[POLICY_VERSION] == policy_fingerprint()


def test_a_changed_mapping_changes_the_fingerprint(monkeypatch):
    before = policy_fingerprint()
    monkeypatch.setattr(policy, "RULES", policy.RULES[:-1])
    assert policy_fingerprint() != before and status()["content_matches_version"] is False


def test_no_legal_review_is_recorded_so_every_mapping_says_so():
    assert reviews.REVIEWS == ()
    _label, mappings = classify("IN_AADHAAR")
    assert mappings and not any(m.legally_reviewed for m in mappings)
    dpdp = next(m for m in mappings if m.framework == "DPDP_INDIA")
    assert (dpdp.citation_verified, dpdp.reviewed_on) == (False, None)  # its URL was not checked


def test_a_sign_off_covers_its_framework_in_its_version_only(monkeypatch):
    monkeypatch.setattr(reviews, "REVIEWS", (
        Review(POLICY_VERSION, "DPDP_INDIA", "outside counsel, India", "2026-12-01", "s. 2(f), s. 9"),
        Review("starter-multi-jurisdiction/0.1.0", "GDPR", "counsel", "2026-01-01"),  # an older version
    ))
    _label, mappings = classify("IN_AADHAAR")
    by_framework = {m.framework: m for m in mappings}
    dpdp = by_framework["DPDP_INDIA"]
    assert (dpdp.legally_reviewed, dpdp.reviewed_on, dpdp.citation_verified) == (True, "2026-12-01", True)
    assert dpdp.status == "candidate_requires_context"  # still a candidate: context decides
    assert not by_framework["GDPR"].legally_reviewed  # the older version's sign-off does not carry over
    assert review_for("GDPR", "starter-multi-jurisdiction/0.1.0").reviewer == "counsel"
    framework_status = status()["frameworks"]
    assert framework_status["DPDP_INDIA"]["legal_review"]["reviewer"] == "outside counsel, India"
    assert framework_status["GDPR"]["legal_review"] is None


def test_every_sign_off_names_a_known_framework_and_version():
    for review in reviews.REVIEWS:
        assert review.framework in policy.FRAMEWORKS and review.version in reviews.VERSIONS


def test_the_status_command_lists_every_framework():
    out = subprocess.run([sys.executable, "-m", "pii_app.cli", "policy", "status"],
                         capture_output=True, text=True, check=True).stdout
    shown = json.loads(out)
    assert shown["policy_version"] == POLICY_VERSION and shown["content_matches_version"] is True
    assert set(shown["frameworks"]) == set(policy.FRAMEWORKS)
    assert all(f["legal_review"] is None for f in shown["frameworks"].values())
