"""The local verifier (gap T28d; engine plan R-DET-7 step 2, R-DET-9).

A binary classifier, fine-tuned from microsoft/deberta-v3-small by `privacy-scan
train-verifier` (train/verifier.py), that scores how likely a review-band finding is a real
value of its data type. It reads the span with a bounded window of words either side:

    <ENTITY> [SEP] <left context> [SPAN] <candidate> [/SPAN] <right context>

`verifier_input` is the one place that format is built, for training and for scanning.

Loaded from PII_VERIFIER_PATH (an artifact's `final` directory) with local files only, on
CPU; scanning never downloads. A directory that is missing or does not load fails
explicitly, never as "no verifier". resolve.py accepts a finding scored 0.70 or more and
drops one scored 0.30 or less; the scores are not calibrated.
"""

import hashlib
from pathlib import Path

from ..detectors.model_manifest import digest_directory
from ..schema import ScanError

INPUT_VERSION = 1  # bump with any change to verifier_input
CONTEXT_WORDS = 50  # the plan's "±50 tokens", counted in words
MAX_LENGTH = 256  # tokens; the window is cut to fit, the span is kept


def verifier_input(text: str, start: int, end: int, entity: str,
                   context_words: int = CONTEXT_WORDS) -> str:
    left = " ".join(text[:start].split()[-context_words:])
    right = " ".join(text[end:].split()[:context_words])
    return f"{entity} [SEP] {left} [SPAN] {text[start:end]} [/SPAN] {right}"


class LocalVerifier:
    """resolve.Verifier backed by a local transformers sequence classifier."""

    def __init__(self, path: str, device: str = "cpu"):
        directory = Path(path)
        if not directory.is_dir():
            raise ScanError("local_verifier_directory_missing")
        digests = digest_directory(directory)  # fails on an empty or linked folder
        digest = hashlib.sha256("".join(f"{k}:{v}\n" for k, v in sorted(digests.items()))
                                .encode()).hexdigest()
        self.name = f"verifier/v{INPUT_VERSION}@{digest[:12]}"
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
        except ImportError:
            raise ScanError("verifier_dependencies_missing") from None
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(str(directory), local_files_only=True)
            self._model = AutoModelForSequenceClassification.from_pretrained(
                str(directory), local_files_only=True, dtype=torch.float32)
        except Exception:  # never the message: it can name local paths
            raise ScanError("local_verifier_unloadable") from None
        if self._model.config.num_labels != 2:
            raise ScanError("verifier_output_contract_changed")
        self._device = device  # gap T51e
        self._model.to(device).eval()
        self._torch = torch

    def score(self, text: str, start: int, end: int, entity: str) -> float:
        encoded = self._tokenizer(verifier_input(text, start, end, entity), truncation=True,
                                  max_length=MAX_LENGTH, return_tensors="pt")
        encoded = {name: tensor.to(self._device) for name, tensor in encoded.items()}
        with self._torch.no_grad():
            logits = self._model(**encoded).logits
        return float(self._torch.softmax(logits, dim=-1)[0, 1])
