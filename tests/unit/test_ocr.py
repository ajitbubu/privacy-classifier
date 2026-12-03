import io
import os

import pytest
from PIL import Image

from pii_app.extract.core import MAX_PIXELS, extract, ocr_image
from pii_app.extract.ocr import TesseractOCR, order_lines
from pii_app.jobs.jobs import scan_config_hash
from pii_app.pipeline import Pipeline
from pii_app.providers import build_ocr_engine
from pii_app.schema import ScanError
from pii_app.settings import Settings, load_settings

# Read before the env fixture clears it.
REAL_MODEL_PATH = os.getenv("PII_OCR_MODEL_PATH")
DEVANAGARI = str.maketrans("0123456789", "०१२३४५६७८९")


class FakeEngine:
    name = "fake"

    def __init__(self, text: str = "", error: Exception | None = None):
        self.text, self.error, self.calls = text, error, 0

    def __call__(self, image):
        self.calls += 1
        if self.error:
            raise self.error
        return self.text


def _blank(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), "white").save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def env(monkeypatch):
    for name in ("PII_OCR_ENGINE", "PII_OCR_MODEL_PATH", "PII_OCR", "PII_OCR_LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    return monkeypatch


# ------------------------------------------------------------ settings/providers

def test_default_engine_is_tesseract(env):
    env.setenv("PII_OCR_LANG", "hin+eng")
    settings = load_settings()
    assert settings.ocr_engine == "tesseract"
    engine = build_ocr_engine(settings)
    assert isinstance(engine, TesseractOCR) and engine.lang == "hin+eng"


def test_unknown_engine_is_rejected(env):
    env.setenv("PII_OCR_ENGINE", "easyocr")
    with pytest.raises(ValueError, match="PII_OCR_ENGINE"):
        load_settings()


def test_paddle_requires_local_model_path(env):
    env.setenv("PII_OCR_ENGINE", "paddle")
    with pytest.raises(ValueError, match="PII_OCR_MODEL_PATH"):
        load_settings()


def test_paddle_missing_model_fails_explicitly(env, tmp_path):
    env.setenv("PII_OCR_ENGINE", "paddle")
    env.setenv("PII_OCR_MODEL_PATH", str(tmp_path))  # empty: no model dirs
    with pytest.raises(ScanError) as exc:
        build_ocr_engine(load_settings())
    assert exc.value.code == "ocr_model_missing"


def test_ocr_off_builds_no_engine(env):
    env.setenv("PII_OCR", "off")
    env.setenv("PII_OCR_ENGINE", "paddle")
    env.setenv("PII_OCR_MODEL_PATH", "/does/not/matter")
    assert build_ocr_engine(load_settings()) is None


# ------------------------------------------------------------ extraction

def test_image_uses_configured_engine_and_normalizes_digits():
    # A PAN in Devanagari digits is missed by the [0-9] rule unless normalized.
    engine = FakeEngine("PAN: ABCPV1234K\nMobile: +91 98765 43210".translate(DEVANAGARI))
    result = Pipeline(ocr_engine=engine).scan(_blank("PNG"), "scan.png")
    assert engine.calls == 1
    assert {f.entity for f in result.findings} >= {"IN_PAN", "PHONE"}


def test_scanned_pdf_uses_configured_engine():
    engine = FakeEngine("PAN: ABCPV1234K")
    document = extract(_blank("PDF"), "scan.pdf", ocr_engine=engine)
    assert engine.calls == 1
    assert [s.method for s in document.segments] == ["pdf_ocr"]
    assert document.segments[0].text == "PAN: ABCPV1234K"


def test_digit_normalization_keeps_offsets():
    raw = "आधार: 2341 2341 2346".translate(DEVANAGARI)
    text = ocr_image(Image.new("RGB", (10, 10)), "eng", FakeEngine(raw))
    assert text == "आधार: 2341 2341 2346"
    assert len(text) == len(raw)


def test_engine_failure_is_a_scan_error_not_zero_findings():
    engine = FakeEngine(error=RuntimeError("model crashed"))
    with pytest.raises(ScanError) as exc:
        Pipeline(ocr_engine=engine).scan(_blank("PNG"), "scan.png")
    assert exc.value.code == "ocr_failed_or_unavailable"


def test_pixel_limit_applies_before_any_engine():
    engine = FakeEngine("x")
    with pytest.raises(ScanError) as exc:
        ocr_image(Image.new("L", (MAX_PIXELS // 1000 + 1, 1000)), "eng", engine)
    assert exc.value.code == "image_pixel_limit"
    assert engine.calls == 0


def test_order_lines_reads_rows_top_to_bottom_left_to_right():
    def box(x, y):
        return [(x, y), (x + 50, y), (x + 50, y + 20), (x, y + 20)]

    items = [(box(200, 102), "43210"), (box(0, 10), "Name: A"), (box(0, 100), "Mobile:")]
    assert order_lines(items) == ["Name: A", "Mobile: 43210"]


# ------------------------------------------------------------ scheduled scans

def test_engine_change_forces_rescan_but_default_hash_is_unchanged():
    import hashlib
    import json

    from pii_app.audit.normalize import NORMALIZATION_VERSION
    from pii_app.extract.core import EXTRACTION_VERSION
    from pii_app.policy.policy import POLICY_VERSION

    pipeline = Pipeline()
    settings = Settings(provider="none")
    tesseract = scan_config_hash(pipeline, settings)
    paddle = scan_config_hash(pipeline, Settings(provider="none", ocr_engine="paddle"))
    assert tesseract != paddle

    # Default settings hash exactly as before the engine option existed, so
    # upgrading does not force a rescan of every unchanged asset. The extraction
    # version is the exception, on purpose: what extraction reads changed (web W31,
    # PDF form values), so every source rescans once (review of PR #9).
    before = {
        "detectors": [getattr(d, "name", type(d).__name__) for d in pipeline.detectors],
        "model_reference": None, "policy_version": POLICY_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "ocr": True, "ocr_lang": "eng", "force_pdf_ocr": False,
        "extraction_version": EXTRACTION_VERSION,
    }
    assert tesseract == hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()


# ------------------------------------------------------------ real PaddleOCR (opt-in)

@pytest.mark.skipif(not REAL_MODEL_PATH, reason="set PII_OCR_MODEL_PATH")
def test_paddle_reads_rendered_text(env):
    pytest.importorskip("paddleocr")
    from PIL import ImageDraw, ImageFont

    env.setenv("PII_OCR_ENGINE", "paddle")
    env.setenv("PII_OCR_MODEL_PATH", REAL_MODEL_PATH)
    engine = build_ocr_engine(load_settings())

    image = Image.new("RGB", (1200, 200), "white")
    ImageDraw.Draw(image).text((40, 60), "Mobile: +91 98765 43210", fill="black",
                               font=ImageFont.load_default(size=48))
    text = ocr_image(image, "eng", engine)
    assert "+919876543210" in text.replace(" ", "")


# gap T107: Tesseract reads small images (an ID card, about 500 pixels) gray and twice as large;
# larger ones as before.
def test_tesseract_reads_a_small_image_gray_and_twice_as_large(monkeypatch):
    import pytesseract

    from pii_app.extract.ocr import SMALL_EDGE, tesseract_input

    small, factor = tesseract_input(Image.new("RGB", (510, 324), "white"))
    assert (small.size, small.mode, factor) == ((1020, 648), "L", 2)
    edge = Image.new("RGB", (SMALL_EDGE, 200), "white")
    assert tesseract_input(edge)[0].size == edge.size and tesseract_input(edge)[1] == 1
    portrait = Image.new("RGB", (300, SMALL_EDGE + 1), "white")  # the longer side counts
    assert tesseract_input(portrait)[1] == 1

    seen = []
    monkeypatch.setattr(pytesseract, "image_to_string",
                        lambda image, **kwargs: seen.append((image.size, image.mode)) or "")
    TesseractOCR("eng")(Image.new("RGB", (510, 324), "white"))
    TesseractOCR("eng")(Image.new("RGB", (1200, 900), "white"))
    assert seen == [((1020, 648), "L"), ((1200, 900), "RGB")]
