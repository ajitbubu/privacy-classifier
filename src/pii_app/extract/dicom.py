"""DICOM medical images, scan only (web W125; PRD U2).

Read through pydicom (MIT, the `dicom` extra); without it a .dcm file fails as
format_extra_missing, never as zero findings.

- The header: every text element (names, long and short strings, texts, dates, ages; in
  sequences too, and private elements under their tag) as one "Keyword: value" line, the keyword
  a label span. A person's name is written given name first ("Asha Rao", not "Rao^Asha"), a date
  as YYYY-MM-DD, so detection reads them as it reads any text. Codes (CS), times, numbers, UIDs
  and binary values are not text and are left out; the file meta group is not read.
- The pixels: burned-in text (a name or an ID printed on the image) read with OCR, one segment
  per frame, from uncompressed monochrome or RGB pixel data. Compressed pixel data, other colour
  spaces, frames past MAX_PAGES, or OCR turned off: recorded as dicom_pixels_not_read with why,
  never silently skipped.
"""

import io
from typing import Any

from ..schema import ScanError

TEXT_VRS = {"PN", "LO", "SH", "ST", "LT", "UT", "UC", "UR", "DA", "DT", "AS"}


def read(data: bytes) -> Any:
    try:
        import pydicom
        from pydicom.errors import InvalidDicomError
    except ImportError:
        raise ScanError("format_extra_missing") from None
    try:
        return pydicom.dcmread(io.BytesIO(data))
    except InvalidDicomError:
        raise ScanError("dicom_invalid") from None


def _value(element: Any) -> str:
    values = element.value if element.VM > 1 else [element.value]
    out = []
    for value in values:
        if value is None:
            continue
        if element.VR == "PN":
            parts = (value.given_name, value.middle_name, value.family_name)
            text = " ".join(p for p in parts if p) or str(value).replace("^", " ")
        elif element.VR == "DA" and len(str(value)) == 8 and str(value).isdigit():
            text = f"{str(value)[:4]}-{str(value)[4:6]}-{str(value)[6:]}"
        else:
            text = str(value)
        text = " ".join(text.split())
        if text:
            out.append(text)
    return ", ".join(out)


def header(dataset: Any) -> tuple[str, list[tuple[int, int]]]:
    """The header's text elements as "Keyword: value" lines and the label spans."""
    text = ""
    labels: list[tuple[int, int]] = []
    for element in dataset.iterall():
        if element.VR not in TEXT_VRS or element.tag.group == 0x0002:
            continue
        value = _value(element)
        if not value:
            continue
        name = element.keyword or f"({element.tag.group:04X},{element.tag.element:04X})"
        if text:
            text += "\n"
        labels.append((len(text), len(text) + len(name)))
        text += f"{name}: {value}"
    return text, labels


def frames(dataset: Any, limit: int, ocr: bool) -> tuple[list[Any], str | None]:
    """The frames to read as 8-bit PIL images, and why some or all were not read (None: all
    are read, or there are no pixels)."""
    if "PixelData" not in dataset:
        return [], None
    if not ocr:
        return [], "ocr_off"
    if dataset.file_meta.TransferSyntaxUID.is_compressed:
        return [], "compressed"
    space = str(dataset.get("PhotometricInterpretation", ""))
    if space not in ("MONOCHROME1", "MONOCHROME2", "RGB"):
        return [], f"color_space:{space or 'unknown'}"
    count = int(dataset.get("NumberOfFrames", 1) or 1)
    try:
        pixels = dataset.pixel_array
    except Exception:
        return [], "unreadable"
    images = [_image(pixels[index] if count > 1 else pixels, space)
              for index in range(min(count, limit))]
    return images, f"frames_over_limit:{count - limit}" if count > limit else None


def _image(frame: Any, space: str) -> Any:
    """One frame stretched to 8 bits (burned-in text is drawn at the extremes), white text on
    black or black on white as the photometric interpretation says."""
    import numpy
    from PIL import Image

    low, high = float(frame.min()), float(frame.max())
    scaled = ((frame.astype(numpy.float64) - low) * (255.0 / (high - low)) if high > low
              else numpy.zeros(frame.shape))
    if space == "MONOCHROME1":  # zero is white
        scaled = 255.0 - scaled
    return Image.fromarray(scaled.astype(numpy.uint8), "RGB" if space == "RGB" else "L")
