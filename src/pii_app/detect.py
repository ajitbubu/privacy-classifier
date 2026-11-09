"""Entity detection.

Two kinds of detectors:

- ``RuleDetector``: deterministic regex + validators. Always active.
- Model adapters (``OpenAIPrivacyDetector``, ``GLiNER2Detector``): optional,
  loaded from a local model directory chosen via ``PII_NER_PROVIDER``.

All detectors return spans with EXACT Python character offsets relative to the
segment text. Never reconstruct spans with ``text.find()``.
"""

import ipaddress
import json
import math
import re
from pathlib import Path
from typing import Protocol

from .schema import Detection, ScanError, Segment


class Detector(Protocol):
    """Common contract implemented by every detector provider."""

    name: str

    def detect(self, segment: Segment) -> list[Detection]:
        ...


def luhn(value: str) -> bool:
    digits = [int(char) for char in value if char in "0123456789"]

    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False

    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            digit = digit - 9 if digit > 9 else digit
        total += digit

    return total % 10 == 0


class RuleDetector:
    name = "rules/0.1.0"

    def detect(self, segment: Segment) -> list[Detection]:
        text = segment.text
        results: list[Detection] = []

        def add(match, entity: str, validation: str, group: int = 0):
            start, end = match.span(group)
            results.append(
                Detection(
                    segment_id=segment.id,
                    start=start,
                    end=end,
                    entity=entity,
                    detector=self.name,
                    validation=validation,
                )
            )

        patterns = [
            (
                r"(?<![\w.+-])[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
                r"@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
                r"\.[A-Za-z]{2,63}(?![\w-])",
                "EMAIL",
                "format_candidate",
            ),
            (
                r"(?<!\w)(?:\+?1[ .-]?)?(?:\([0-9]{3}\)|[0-9]{3})"
                r"[ .-][0-9]{3}[ .-][0-9]{4}(?!\d)",
                "PHONE",
                "north_american_format_candidate",
            ),
        ]

        for pattern, entity, validation in patterns:
            for match in re.finditer(pattern, text):
                add(match, entity, validation)

        for match in re.finditer(r"(?<!\d)[0-9]{3}-[0-9]{2}-[0-9]{4}(?!\d)", text):
            area, group, serial = match.group().split("-")
            plausible = (
                area not in {"000", "666"}
                and int(area) < 900
                and group != "00"
                and serial != "0000"
            )
            add(
                match,
                "US_SSN",
                "structure_plausible_not_issuance_verified"
                if plausible
                else "invalid_structure_review_possible_ocr",
            )

        for match in re.finditer(
            r"(?i)\b(?:DOB|date\s+of\s+birth)\s*[:=]\s*"
            r"([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}/[0-9]{1,2}/[0-9]{4})\b",
            text,
        ):
            add(match, "DATE_OF_BIRTH", "context_and_format_only", group=1)

        for match in re.finditer(
            r"(?<![0-9])(?:[0-9][ -]?){12,18}[0-9](?![0-9])", text
        ):
            if luhn(match.group()):
                add(match, "PAYMENT_CARD", "luhn_pass_not_issuance_verified")
            elif re.search(
                r"(?i)\b(card|credit|debit|pan)\b",
                text[max(0, match.start() - 40):match.start()],
            ):
                add(match, "PAYMENT_CARD", "luhn_failed_review_possible_ocr")

        for match in re.finditer(
            r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])", text
        ):
            try:
                ipaddress.ip_address(match.group())
            except ValueError:
                continue
            add(match, "IP_ADDRESS", "ipv4_format_valid")

        for match in re.finditer(
            r"(?i)\b(password|api[_ -]?key|access[_ -]?token)\s*[:=]\s*"
            r"([^\s;,]{4,})",
            text,
        ):
            add(match, "SECRET", "credential_context_candidate", group=2)

        return results


# ---------------------------------------------------------------------------
# OpenAI Privacy Filter (openai/privacy-filter) — DEFAULT model provider.
# Apache 2.0, self-hosted. No OpenAI API key or paid service is required.
# Model card: https://huggingface.co/openai/privacy-filter
# ---------------------------------------------------------------------------

# Native OPF categories -> application entities. The native categories are
# BROAD by design; do NOT invent finer subtypes (e.g. treat a private_date as
# a date of birth, or an account_number as an SSN) without added evidence.
OPF_LABELS = {
    "private_person": "PERSON",
    "private_address": "ADDRESS",
    "private_email": "EMAIL",
    "private_phone": "PHONE",
    "private_url": "PRIVATE_URL",
    "private_date": "PRIVATE_DATE",
    "account_number": "ACCOUNT_IDENTIFIER",
    "secret": "SECRET",
}


def _opf_entity_from_tag(tag: str) -> str | None:
    """Map a BIOES tag like 'B-private_person' to an application entity."""
    label = tag[2:] if len(tag) > 2 and tag[1] == "-" and tag[0] in "BIES" else tag
    label = label.lower()
    for native, entity in OPF_LABELS.items():
        if label == native or label.startswith(native):
            return entity
    return None


def _decode_opf_spans(
    offsets: list[tuple[int, int]], tags: list[str], text: str
) -> list[tuple[str, int, int]]:
    """Decode per-token BIOES tags into (entity, start, end) character spans.

    B/S start a new span, E/S close it, I continues it. Offsets come from the
    tokenizer; byte-level BPE offsets can include a leading space, so each span
    is trimmed of surrounding whitespace by index (never by searching text).
    """
    spans: list[tuple[str, int, int]] = []
    current: list | None = None  # [entity, start, end]

    def flush():
        nonlocal current
        if current is not None:
            entity, start, end = current
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            if start < end:
                spans.append((entity, start, end))
        current = None

    for (token_start, token_end), tag in zip(offsets, tags):
        if token_start == token_end:
            continue  # special token

        entity = _opf_entity_from_tag(tag)
        if entity is None:
            flush()
            continue

        prefix = tag[0] if len(tag) > 2 and tag[1] == "-" else ""
        if current is None or prefix in ("B", "S") or current[0] != entity:
            flush()
            current = [entity, token_start, token_end]
        else:
            current[2] = token_end

        if prefix in ("E", "S"):
            flush()

    flush()
    return spans


# transformers uses a huge sentinel (int(1e30)) when model_max_length is unset.
_UNSET_MAX_LENGTH = 1_000_000_000


def _context_limit(tokenizer, config) -> int:
    """Return the max token count the model accepts; fail if it is unknown."""
    limits = []
    tokenizer_limit = getattr(tokenizer, "model_max_length", None)
    if isinstance(tokenizer_limit, int) and 0 < tokenizer_limit < _UNSET_MAX_LENGTH:
        limits.append(tokenizer_limit)
    position_limit = getattr(config, "max_position_embeddings", None)
    if isinstance(position_limit, int) and position_limit > 0:
        limits.append(position_limit)
    if not limits:
        raise ScanError("model_context_length_unknown")
    return min(limits)


# Constrained BIOES Viterbi decoding, following the rules of the official runtime
# (openai/privacy-filter, opf/_core/decoding.py, Apache-2.0). Unlike that runtime,
# every degenerate case raises instead of falling back to argmax or zero biases.
VITERBI_CALIBRATION_FILE = "viterbi_calibration.json"
VITERBI_BIAS_KEYS = (
    "transition_bias_background_stay",
    "transition_bias_background_to_start",
    "transition_bias_inside_to_continue",
    "transition_bias_inside_to_end",
    "transition_bias_end_to_background",
    "transition_bias_end_to_start",
)
_FORBIDDEN = -1e9


def _load_viterbi_biases(path: Path) -> dict[str, float]:
    """Read the default operating point's transition biases; fail if absent or malformed."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ScanError("viterbi_calibration_missing") from None
    except (OSError, ValueError):
        raise ScanError("viterbi_calibration_invalid") from None

    try:
        biases = payload["operating_points"]["default"]["biases"]
    except (KeyError, TypeError):
        raise ScanError("viterbi_calibration_invalid") from None
    if not isinstance(biases, dict) or set(biases) != set(VITERBI_BIAS_KEYS):
        raise ScanError("viterbi_calibration_invalid")

    resolved = {}
    for key in VITERBI_BIAS_KEYS:
        value = biases[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ScanError("viterbi_calibration_invalid")
        if not math.isfinite(value):
            raise ScanError("viterbi_calibration_invalid")
        resolved[key] = float(value)
    return resolved


def _parse_bioes(label: str) -> tuple[str, str | None]:
    """Split 'B-private_email' into ('B', 'private_email'); 'O' into ('O', None)."""
    if label == "O":
        return "O", None
    if len(label) > 2 and label[0] in "BIES" and label[1] == "-":
        return label[0], label[2:]
    raise ScanError("model_label_space_unexpected")


def _viterbi_tables(
    labels: list[str], biases: dict[str, float]
) -> tuple[list[float], list[float], list[list[float]]]:
    """Build start, end and transition scores; forbidden moves get _FORBIDDEN."""
    parsed = [_parse_bioes(label) for label in labels]
    if ("O", None) not in parsed:
        raise ScanError("model_label_space_unexpected")

    start = [0.0 if tag in "OBS" else _FORBIDDEN for tag, _ in parsed]
    end = [0.0 if tag in "OES" else _FORBIDDEN for tag, _ in parsed]
    transitions = [[_FORBIDDEN] * len(parsed) for _ in parsed]

    for i, (prev_tag, prev_span) in enumerate(parsed):
        for j, (next_tag, next_span) in enumerate(parsed):
            if prev_tag in "OES":
                if next_tag == "O":
                    key = (
                        "transition_bias_background_stay"
                        if prev_tag == "O"
                        else "transition_bias_end_to_background"
                    )
                elif next_tag in "BS":
                    key = (
                        "transition_bias_background_to_start"
                        if prev_tag == "O"
                        else "transition_bias_end_to_start"
                    )
                else:
                    continue
            elif next_tag in "IE" and next_span == prev_span:  # prev is B or I
                key = (
                    "transition_bias_inside_to_continue"
                    if next_tag == "I"
                    else "transition_bias_inside_to_end"
                )
            else:
                continue
            transitions[i][j] = biases[key]

    return start, end, transitions


def _viterbi_decode(token_logprobs, start, end, transitions) -> list[int]:
    """Best valid label path for a [seq_len, num_labels] log-prob tensor."""
    scores = token_logprobs[0] + start
    backpointers = []
    for position in range(1, token_logprobs.shape[0]):
        best, best_prev = (scores.unsqueeze(1) + transitions).max(dim=0)
        scores = best + token_logprobs[position]
        backpointers.append(best_prev)
    scores = scores + end

    best_score = scores.max()
    if not bool(best_score.isfinite()) or float(best_score) <= _FORBIDDEN / 2:
        raise ScanError("viterbi_no_valid_path")

    path = [int(scores.argmax())]
    for best_prev in reversed(backpointers):
        path.append(int(best_prev[path[-1]]))
    return path[::-1]


class OpenAIPrivacyDetector:
    """Adapter for a locally downloaded openai/privacy-filter checkpoint.

    Loads the checkpoint from a local directory only (no network at scan
    time). Per-token log-probabilities are decoded with constrained BIOES
    Viterbi using the checkpoint's own viterbi_calibration.json, then mapped
    to character spans through tokenizer offset mappings.

    IMPORTANT: validate this adapter against the exact checkpoint revision
    you download (see tests/test_model_integration.py) — never guess spans.
    """

    # Decoding method is part of the name so results show how spans were decoded.
    name = "openai_privacy_filter/local-viterbi"

    def __init__(self, model_path: str, device: str = "cpu"):
        directory = Path(model_path).resolve()
        if not directory.is_dir():
            raise ScanError("local_model_directory_missing")

        try:
            from transformers import (
                AutoConfig,
                AutoModelForTokenClassification,
                AutoTokenizer,
            )

            self.tokenizer = AutoTokenizer.from_pretrained(
                str(directory), local_files_only=True
            )
            self.model = AutoModelForTokenClassification.from_pretrained(
                str(directory), local_files_only=True
            )
            self.config = AutoConfig.from_pretrained(
                str(directory), local_files_only=True
            )
            self.device = device
            self.model.to(device)
            self.model.eval()

            id2label = dict(self.config.id2label or {})
            if not id2label:
                raise ScanError("model_missing_label_mapping")
            if set(id2label) != set(range(len(id2label))):
                raise ScanError("model_label_space_unexpected")
            self.max_tokens = _context_limit(self.tokenizer, self.config)

            import torch

            self.labels = [str(id2label[index]) for index in range(len(id2label))]
            biases = _load_viterbi_biases(directory / VITERBI_CALIBRATION_FILE)
            self.viterbi = tuple(
                torch.tensor(table, dtype=torch.float32)
                for table in _viterbi_tables(self.labels, biases)
            )
        except ScanError:
            raise
        except Exception as exc:
            raise ScanError("local_model_load_failed") from exc

    def detect(self, segment: Segment) -> list[Detection]:
        text = segment.text
        results: list[Detection] = []

        # Chunk on whitespace so every token boundary is a real word boundary.
        words = list(re.finditer(r"\S+", text))
        if not words:
            return results

        max_words = 200

        for base in range(0, len(words), max_words):
            window = words[base:base + max_words]
            window_start = window[0].start()
            window_text = text[window_start:window[-1].end()]

            # Never truncate: tokens past the limit would get no prediction.
            encoded = self.tokenizer(
                window_text,
                return_offsets_mapping=True,
                return_tensors="pt",
                truncation=False,
            )
            if len(encoded["input_ids"][0]) > self.max_tokens:
                raise ScanError("model_input_exceeds_context")

            import torch

            offsets = encoded.pop("offset_mapping")[0].tolist()
            encoded = {k: v.to(self.device) for k, v in encoded.items()}

            with torch.inference_mode():
                logits = self.model(**encoded).logits[0]

            if logits.ndim != 2 or logits.shape[-1] != len(self.labels):
                raise ScanError("model_output_contract_changed")
            logprobs = torch.log_softmax(logits.float().cpu(), dim=-1)
            predictions = _viterbi_decode(logprobs, *self.viterbi)
            tags = [self.labels[p] for p in predictions]

            for entity, start, end in _decode_opf_spans(offsets, tags, window_text):
                results.append(
                    Detection(
                        segment_id=segment.id,
                        start=window_start + start,
                        end=window_start + end,
                        entity=entity,
                        detector=self.name,
                        validation="model_candidate",
                    )
                )

        # Validate every span against the source text before returning.
        for detection in results:
            if (
                not 0 <= detection.start < detection.end <= len(text)
                or not text[detection.start:detection.end].strip()
            ):
                raise ScanError("model_span_contract_changed")

        return results


# ---------------------------------------------------------------------------
# GLiNER2 (fastino/gliner2-privacy-filter-PII-multi) — ALTERNATIVE provider.
# Apache 2.0, self-hosted.
# ---------------------------------------------------------------------------

GLINER_LABELS = {
    "person": "PERSON",
    "full_name": "PERSON",
    "email": "EMAIL",
    "phone_number": "PHONE",
    "date_of_birth": "DATE_OF_BIRTH",
    "address": "ADDRESS",
    "government_id": "GOVERNMENT_ID",
    "passport_number": "PASSPORT",
    "drivers_license_number": "DRIVERS_LICENSE",
    "bank_account": "BANK_ACCOUNT",
    "payment_card": "PAYMENT_CARD",
    "ip_address": "IP_ADDRESS",
    "password": "SECRET",
    "api_key": "SECRET",
    "access_token": "SECRET",
}


class GLiNER2Detector:
    name = "gliner2/2.1.0"

    def __init__(self, model_path: str):
        directory = Path(model_path).resolve()
        if not directory.is_dir():
            raise ScanError("local_model_directory_missing")

        try:
            from gliner2 import AutoExtractor

            self.model = AutoExtractor.from_pretrained(
                str(directory),
                local_files_only=True,
            )
            self.model.eval()
        except Exception as exc:
            raise ScanError("local_model_load_failed") from exc

    def detect(self, segment: Segment) -> list[Detection]:
        import torch

        results: list[Detection] = []
        words = list(re.finditer(r"\S+", segment.text))

        # Overlapping windows avoid silently truncating long documents.
        for index in range(0, len(words), 240):
            window = words[index:index + 280]
            base = window[0].start()
            text = segment.text[base:window[-1].end()]

            with torch.inference_mode():
                output = self.model.extract_entities(
                    text,
                    list(GLINER_LABELS),
                    threshold=0.5,
                    include_confidence=True,
                    include_spans=True,
                )

            entities = output.get("entities")
            if not isinstance(entities, dict):
                raise ScanError("model_output_contract_changed")

            for label, values in entities.items():
                if label not in GLINER_LABELS or not isinstance(values, list):
                    raise ScanError("model_output_contract_changed")

                for item in values:
                    if not isinstance(item, dict):
                        raise ScanError("model_span_contract_changed")

                    start, end = item.get("start"), item.get("end")
                    value, confidence = item.get("text"), item.get("confidence")

                    if (
                        type(start) is not int
                        or type(end) is not int
                        or not 0 <= start < end <= len(text)
                        or text[start:end] != value
                        or not isinstance(confidence, (int, float))
                    ):
                        raise ScanError("model_span_contract_changed")

                    results.append(
                        Detection(
                            segment_id=segment.id,
                            start=base + start,
                            end=base + end,
                            entity=GLINER_LABELS[label],
                            detector=self.name,
                            score=float(confidence),
                            score_kind="model_score_not_calibrated_probability",
                            validation="model_candidate",
                        )
                    )

        return results
