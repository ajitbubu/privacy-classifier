"""Local resolution of review-band model findings (gap T25). Nothing leaves the process.

A GLiNER2 finding scored between its label's review_threshold and threshold is settled
in this order:

1. context keywords near the span (context_adjustment, applied in the detector);
2. repetition: the same value of the same entity accepted elsewhere in the document;
2b. the column prior (gap T46): in a database table, a column the column classifier labelled
   with this entity (resolution/columns.py);
3. a verifier model, when one is given;
3b. an external adjudicator, when one is plugged in (gap T49): off by default, and this
   build ships none (providers.build_adjudicator);
4. the uncertainty policy: a RESTRICTED entity is accepted, anything else stays for review.

What settled a finding is its validation code. The stored score stays the model's own.
Bump RESOLUTION_VERSION on any change to these rules. A step that is off by default and
named in the scan configuration when on (the verifier, the adjudicator) needs no bump.
"""

import re
from typing import Protocol

from ..audit.normalize import normalize
from ..schema import ScanError, Segment, StoredFinding
from .columns import column_of

RESOLUTION_VERSION = 2  # 2: the column prior (gap T46)

REVIEW = "model_candidate_below_threshold_needs_review"
BY_CONTEXT = "model_candidate_accepted_by_context"
BY_COLUMN = "model_candidate_accepted_by_column"
BY_VERIFIER = "model_candidate_accepted_by_verifier"
BY_POLICY = "model_candidate_accepted_by_policy"
BY_ADJUDICATOR = "model_candidate_accepted_by_adjudicator"  # gap T49
# web W35: a model span labelled as a number (a card, an account) with no digit in it. Not
# settled by any step here (repetition, policy...): a person decides, as for REVIEW.
NO_DIGITS = "model_candidate_no_digits_needs_review"
# gap T108: a number that passes the card checksum but begins as no card network's numbers
# do, with no card word before it (an ID's document number, an account): maybe a card, never
# settled here; a person decides, as for NO_DIGITS.
UNKNOWN_ISSUER = "card_checksum_unknown_issuer_needs_review"  # no evidence word (merge._EVIDENCE)
# gap T110: a licence's surname taken from where it is printed (the line above the given name,
# or field 1 before field 2), not from the model's own reading of it: a person decides.
LICENCE_LAYOUT = "model_candidate_licence_layout_needs_review"
# Validation codes whose findings are kept until a reviewer decides (store._resolve).
NEEDS_PERSON = frozenset({REVIEW, NO_DIGITS, UNKNOWN_ISSUER, LICENCE_LAYOUT})

CONTEXT_WORDS = 10      # either side of the span
CONTEXT_CHARS = 200     # and no further than this
POSITIVE_BOOST = 0.15
NEGATIVE_PENALTY = 0.20
VERIFIER_ACCEPT = 0.70
VERIFIER_REJECT = 0.30
ADJUDICATOR_ACCEPT = 0.70  # gap T49
ADJUDICATOR_REJECT = 0.30
# Internal label -> what happens to a finding nothing else settled. Not listed: review.
UNCERTAINTY_POLICY = {"RESTRICTED": "accept"}


class Verifier(Protocol):
    """A local model that scores how likely the span is a real value of the entity (0-1).
    Its name is part of the scan configuration."""

    name: str

    def score(self, text: str, start: int, end: int, entity: str) -> float:
        ...


class Adjudicator(Protocol):
    """gap T49 (engine plan R-DET-10): an optional external adjudicator, e.g. a self-hosted
    LLM inside the customer boundary, plugged in behind resolution. It scores (0-1) how
    likely window[start:end] is a real value of the entity. It is given only CONTEXT_CHARS
    either side of the span, never the whole segment. Its endpoint must be in the configured
    allowlist where it is wired (providers.build_adjudicator); this build ships none."""

    endpoint: str

    def adjudicate(self, window: str, start: int, end: int, entity: str) -> float:
        ...


def _mentions(window: str, keywords: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(keyword.lower())}(?!\w)", window)
               for keyword in keywords)


def context_adjustment(text: str, start: int, end: int,
                       positive: tuple[str, ...], negative: tuple[str, ...]) -> float:
    """Score change from the words around text[start:end]."""
    if not positive and not negative:
        return 0.0
    before = text[max(0, start - CONTEXT_CHARS):start].split()[-CONTEXT_WORDS:]
    after = text[end:end + CONTEXT_CHARS].split()[:CONTEXT_WORDS]
    window = " ".join([*before, "|", *after]).lower()
    return (POSITIVE_BOOST * _mentions(window, positive)
            - NEGATIVE_PENALTY * _mentions(window, negative))


def _settled(validation: str) -> bool:
    return "review" not in validation and "failed" not in validation


def resolve_document(findings: list[StoredFinding], segments: list[Segment],
                     verifier: Verifier | None = None,
                     column_labels: dict[str, list[str]] | None = None,
                     adjudicator: Adjudicator | None = None) -> list[StoredFinding]:
    """Steps 2-4 for one document's findings. A finding the verifier or the adjudicator
    rejects is dropped. column_labels: a table's column classifier output (gap T46), for
    step 2b. adjudicator (gap T49): step 3b, for what the steps before left for review."""
    if not any(item.validation == REVIEW for item in findings):
        return findings
    texts = {segment.id: segment.text for segment in segments}

    def value(item: StoredFinding) -> tuple[str, str]:
        return item.entity, normalize(item.entity, texts[item.segment_id][item.start:item.end])

    accepted = {value(item) for item in findings if _settled(item.validation)}
    resolved = []
    for item in findings:
        if item.validation != REVIEW:
            resolved.append(item)
            continue
        outcome = REVIEW
        if value(item) in accepted:
            outcome = BY_CONTEXT
        elif column_labels and item.entity in column_labels.get(column_of(item) or "", ()):
            outcome = BY_COLUMN
        elif verifier is not None:
            score = verifier.score(texts[item.segment_id], item.start, item.end, item.entity)
            if not isinstance(score, (int, float)) or not 0 <= score <= 1:
                raise ScanError("verifier_output_contract_changed")
            if score <= VERIFIER_REJECT:
                continue
            if score >= VERIFIER_ACCEPT:
                outcome = BY_VERIFIER
        if outcome == REVIEW and adjudicator is not None:  # gap T49: after the verifier
            text = texts[item.segment_id]
            offset = max(0, item.start - CONTEXT_CHARS)
            window = text[offset:item.end + CONTEXT_CHARS]
            decided = adjudicator.adjudicate(window, item.start - offset, item.end - offset,
                                             item.entity)
            if (isinstance(decided, bool) or not isinstance(decided, (int, float))
                    or not 0 <= decided <= 1):
                raise ScanError("adjudicator_output_contract_changed")
            if decided <= ADJUDICATOR_REJECT:
                continue
            if decided >= ADJUDICATOR_ACCEPT:
                outcome = BY_ADJUDICATOR
        if outcome == REVIEW and UNCERTAINTY_POLICY.get(item.internal_label) == "accept":
            outcome = BY_POLICY
        resolved.append(item.model_copy(update={"validation": outcome}))
    return resolved
