"""OCR engines. Selected only in providers.build_ocr_engine from settings;
extract.ocr_image applies the pixel limit, error handling and digit
normalization around whichever engine is configured.

An engine is a callable RGB PIL image -> text with a ``name`` attribute.
"""

import os
import statistics
from pathlib import Path
from typing import Any

from PIL import Image

from ..schema import ScanError


class TesseractOCR:
    """Local Tesseract binary via pytesseract (the default engine)."""

    def __init__(self, lang: str = "eng"):
        self.lang = lang
        self.name = f"tesseract/{lang}"

    def __call__(self, image: Image.Image) -> str:
        import pytesseract

        return str(pytesseract.image_to_string(image, lang=self.lang, timeout=30))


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
