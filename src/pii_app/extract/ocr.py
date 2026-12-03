"""OCR engines. Selected only in providers.build_ocr_engine from settings;
extract.ocr_image applies the pixel limit, error handling and digit
normalization around whichever engine is configured.

An engine is a callable RGB PIL image -> text with a ``name`` attribute.
"""

import os
import statistics
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from ..schema import ScanError

# gap T107: an image whose longer side is under this many pixels (an ID card or a phone crop,
# often around 500) is read gray and twice as large. Tesseract reads such small text poorly:
# a field's label is lost while its value is kept, and the model needs the label. Measured
# in bench/ocr/small_images.py. Larger images, and PDF pages rendered for OCR, are read as
# before.
SMALL_EDGE = 1000
SMALL_FACTOR = 2


def tesseract_input(image: Image.Image) -> tuple[Image.Image, int]:
    """gap T107: the image Tesseract is given, and how many times larger it is than the
    original. One rule for reading text (scanning) and reading word boxes (image
    redaction), so both read the same words; boxes are divided by the factor."""
    if max(image.size) >= SMALL_EDGE:
        return image.convert("RGB"), 1
    gray = ImageOps.grayscale(image)
    return gray.resize((gray.width * SMALL_FACTOR, gray.height * SMALL_FACTOR),
                       Image.Resampling.LANCZOS), SMALL_FACTOR


class TesseractOCR:
    """Local Tesseract binary via pytesseract (the default engine)."""

    def __init__(self, lang: str = "eng"):
        self.lang = lang
        self.name = f"tesseract/{lang}"

    def __call__(self, image: Image.Image) -> str:
        import pytesseract

        prepared, _factor = tesseract_input(image)  # gap T107
        return str(pytesseract.image_to_string(prepared, lang=self.lang, timeout=30))


def order_lines(items: list[tuple[Any, str]]) -> list[str]:
    """Group (polygon, text) detections into visual lines: top-to-bottom, then
    left-to-right within a line."""
    rows: list[list[tuple[float, float, float, str]]] = []
    for poly, text in items:
        xs = [float(point[0]) for point in poly]
        ys = [float(point[1]) for point in poly]
        entry = ((min(ys) + max(ys)) / 2, min(xs), max(ys) - min(ys), text)
        for row in rows:
            if abs(row[0][0] - entry[0]) < 0.5 * max(row[0][2], entry[2]):
                row.append(entry)
                break
        else:
            rows.append([entry])
    rows.sort(key=lambda row: statistics.mean(e[0] for e in row))
    return [" ".join(e[3] for e in sorted(row, key=lambda e: e[1])) for row in rows]


class PaddleOCREngine:
    """PaddleOCR loaded only from local model directories; never downloads.

    ``model_path`` must contain one subdirectory per model, named after the
    model (the layout PaddleOCR's own cache uses: official_models/<name>/).
    """

    def __init__(self, model_path: str, det_model: str, rec_model: str):
        root = Path(model_path)
        for model in (det_model, rec_model):
            if not (root / model / "inference.yml").is_file():
                raise ScanError("ocr_model_missing")

        # Skip PaddleX's start-up connectivity check; explicit model dirs below
        # mean nothing is fetched. Must be set before paddleocr is imported.
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        try:
            import numpy as np
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise ScanError("ocr_engine_not_installed") from exc

        self._np = np
        self._ocr = PaddleOCR(
            text_detection_model_name=det_model,
            text_detection_model_dir=str(root / det_model),
            text_recognition_model_name=rec_model,
            text_recognition_model_dir=str(root / rec_model),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
        self.name = f"paddleocr/{det_model}+{rec_model}"

    def __call__(self, image: Image.Image) -> str:
        bgr = self._np.asarray(image)[:, :, ::-1]  # PaddleOCR expects BGR
        items: list[tuple[Any, str]] = []
        for result in self._ocr.predict(bgr):
            items.extend(zip(result["rec_polys"], result["rec_texts"]))
        return "\n".join(order_lines(items))
