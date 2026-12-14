"""Pictures inside Word and PowerPoint files, read with OCR (web W124; the user's format list).

Each picture the document stores (word/media, ppt/media) is its own segment,
<kind>/media/<n> (its position in name order: a place never carries a name from inside the
file, web W15), read with the same OCR as an image upload. A picture that is not read is
listed, never skipped silently: embedded_image_not_scanned, with why (ocr_off, type: a vector
EMF/WMF or any other format OCR cannot read, frames: an animation, too_large, unreadable, limit:
past MAX_PICTURES). The DOCX copy removes every picture (ui eng D15, redact.py), so a finding in
a picture is redacted by removal and a picture not read never leaves in a copy; PPTX is scan
only.
"""

import io
import warnings
import zipfile
from collections.abc import Iterator

from PIL import Image, UnidentifiedImageError

MEDIA = {"docx": "word/media/", "pptx": "ppt/media/"}
READABLE = {"PNG", "JPEG", "GIF", "BMP", "TIFF", "WEBP"}
MAX_PICTURES = 30


def media_entries(archive: zipfile.ZipFile, kind: str) -> list[tuple[str, str]]:
    """(locus, zip entry name) of each picture the document stores, numbered in name order."""
    folder = MEDIA[kind]
    names = sorted(name for name in archive.namelist()
                   if name.startswith(folder) and not name.endswith("/") and "/" not in name[len(folder):])
    return [(f"{kind}/media/{position}", name) for position, name in enumerate(names, start=1)]


def pictures(data: bytes, kind: str, ocr: bool, max_pixels: int
             ) -> Iterator[tuple[str, Image.Image | None, str | None]]:
    """(locus, picture to read, None) or (locus, None, why it is not read) for each picture."""
    read = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for locus, name in media_entries(archive, kind):
            if not ocr:
                yield locus, None, "ocr_off"
                continue
            picture, why = _open(archive.read(name), max_pixels)
            if picture is not None and read >= MAX_PICTURES:
                picture, why = None, "limit"
            if picture is not None:
                read += 1
            yield locus, picture, why


def _open(raw: bytes, max_pixels: int) -> tuple[Image.Image | None, str | None]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in READABLE:
                    return None, "type"
                if getattr(image, "n_frames", 1) > 1:
                    return None, "frames"
                if image.width * image.height > max_pixels:
                    return None, "too_large"
                image.load()
                return image.copy(), None
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        return None, "too_large"
    except UnidentifiedImageError:
        return None, "type"  # EMF, WMF, SVG: nothing OCR can read
    except Exception:
        return None, "unreadable"
