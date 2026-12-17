"""Policy versions and legal review sign-offs (gap T70).

Every regulatory mapping is a candidate (policy.py) until someone qualified reviews it. This
module records two things, in code so each change is in the repository's history:

- VERSIONS: each policy version and the SHA-256 of its content (the frameworks and their
  citations, entity traits, rules and the restricted set). The current content must match the
  current version's entry (a test), so a mapping changed without a new version is caught, and a
  sign-off always names exact content.
- REVIEWS: sign-offs. Each names a policy version, a framework, who reviewed it and when. A
  mapping counts as legally reviewed only when a sign-off covers the current version and its
  framework; a new version needs a new sign-off. Empty: no legal review has been recorded.

To record one, a reviewer's sign-off is added to REVIEWS with the version it covers. Nothing
here makes a mapping more than a candidate: applicability still depends on who holds the data,
where and why.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

# policy version -> SHA-256 of policy_fingerprint()'s content
VERSIONS: dict[str, str] = {
    "starter-multi-jurisdiction/0.2.0":
        "6795bbcfcbe1b63b9de1eb735e9f6bef4ea9abfdc37dd78167cb3e3d2c9dccbc",
    # gap T72: PCI DSS and GLBA added
    "starter-multi-jurisdiction/0.3.0":
        "445d6a5fc7f217615b0c0d5261456f9b11695693ce0cef7b330fe2f578370934",
    # gap T95: Malaysia, Thailand, Quebec, US state laws, COPPA, BIPA
    "starter-multi-jurisdiction/0.4.0":
        "af41b7f8741153af200fbf2f9f45c6824647811dad5e676cd2798443c94d7153",
    # gap T87: CA_HEALTH_CARD
    "starter-multi-jurisdiction/0.4.1":
        "1cbb73bea446a16af9ace52c4be091890e0225006096ea53d5a21d80de8f7872",
    # gap T89: MY_NRIC, TH_NATIONAL_ID
    "starter-multi-jurisdiction/0.4.2":
        "f7dd0b5fdad343f0c5d487b899caff6ef47d4a7b597e0f8a98ce33d897200a0d",
    # gap T148: IN_MMID
    "starter-multi-jurisdiction/0.4.3":
        "a3a26f207342b71a40dd9e198ce90d962e5b6ad6a4df4854041716b1b2ad6149",
}


@dataclass(frozen=True)
class Review:
    version: str  # a key of VERSIONS
    framework: str  # a key of policy.FRAMEWORKS
    reviewer: str  # who signed off: a name or a role ("outside counsel, India")
    reviewed_on: str  # YYYY-MM-DD
    note: str = ""  # what was checked, and any limit on it


REVIEWS: tuple[Review, ...] = ()


def policy_fingerprint() -> str:
    """SHA-256 of the policy's content, in a stable form."""
    from .policy import ENTITY_TRAITS, FRAMEWORKS, RESTRICTED, RULES

    content = {
        "frameworks": {name: list(value) for name, value in sorted(FRAMEWORKS.items())},
        "traits": {entity: sorted(traits) for entity, traits in sorted(ENTITY_TRAITS.items())},
        "rules": [list(rule) for rule in RULES],
        "restricted": sorted(RESTRICTED),
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def review_for(framework: str, version: str | None = None) -> Review | None:
    """The sign-off covering this framework in this policy version (default: the current one),
    or None. The latest wins when there are several."""
    from .policy import POLICY_VERSION

    version = version or POLICY_VERSION
    covering = [r for r in REVIEWS if r.version == version and r.framework == framework]
    return max(covering, key=lambda r: r.reviewed_on) if covering else None


def status() -> dict[str, Any]:
    """The current version, whether its content matches the recorded one, and per framework
    whether its citation URL was checked and whether a sign-off covers it."""
    from .policy import FRAMEWORKS, POLICY_VERSION

    fingerprint = policy_fingerprint()
    return {
        "policy_version": POLICY_VERSION,
        "content_matches_version": VERSIONS.get(POLICY_VERSION) == fingerprint,
        "frameworks": {
            name: {"citation_url_checked": checked,
                   "legal_review": None if (review := review_for(name)) is None else
                   {"reviewer": review.reviewer, "reviewed_on": review.reviewed_on,
                    "note": review.note}}
            for name, (_url, checked) in sorted(FRAMEWORKS.items())},
    }
