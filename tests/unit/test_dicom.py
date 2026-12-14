"""DICOM medical images, scan only (web W125; PRD U2). Synthetic files only, written here with
pydicom; OCR is a fake engine that records what it was given."""

import io
import sys

import pytest

pytest.importorskip("pydicom")

from pydicom.dataset import Dataset, FileMetaDataset  # noqa: E402
from pydicom.encaps import encapsulate  # noqa: E402
from pydicom.uid import (  # noqa: E402
    ExplicitVRLittleEndian,
    JPEGBaseline8Bit,
    SecondaryCaptureImageStorage,
    generate_uid,
)

from pii_app.extract import core  # noqa: E402
from pii_app.extract.core import extract  # noqa: E402
from pii_app.schema import ScanError  # noqa: E402
from pii_app.transform.preview import place_of  # noqa: E402


def _dicom(pixels: bytes | None = None, *, compressed: bool = False, photometric: str = "MONOCHROME2",
           frames: int = 1, size: tuple[int, int] = (4, 2)) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = JPEGBaseline8Bit if compressed else ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = SecondaryCaptureImageStorage
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyTime = "101500"
    ds.PatientName = "Rao^Asha"
    ds.PatientID = "MRN-0042317"
    ds.PatientBirthDate = "19800214"
    ds.PatientSex = "F"
    other = Dataset()
    other.PatientID = "ALT-77"
    ds.OtherPatientIDsSequence = [other]
    ds.add_new(0x00110010, "LO", "ACME")
    ds.add_new(0x00111010, "LO", "note asha.rao@example.com")
    if pixels is not None or compressed:
        ds.Columns, ds.Rows = size
        ds.SamplesPerPixel = 3 if photometric == "RGB" else 1
        ds.PhotometricInterpretation = photometric
        ds.BitsAllocated = ds.BitsStored = 8
        ds.HighBit = 7
        ds.PixelRepresentation = 0
        if photometric == "RGB":
            ds.PlanarConfiguration = 0
        if frames > 1:
            ds.NumberOfFrames = frames
        ds.PixelData = encapsulate([b"\xff\xd8\xff\xd9"]) if compressed else pixels
    out = io.BytesIO()
    ds.save_as(out, enforce_file_format=True)
    return out.getvalue()


class FakeOCR:
    def __init__(self) -> None:
        self.seen: list[tuple[int, int, tuple[int, ...]]] = []

    def __call__(self, image):
        self.seen.append((image.width, image.height, image.getpixel((0, 0))))
        return f"Burned in: Asha Rao frame {len(self.seen)}"


HEADER = ["PatientName: Asha Rao", "PatientID: MRN-0042317", "PatientBirthDate: 1980-02-14",
          "PatientID: ALT-77", "(0011,0010): ACME", "(0011,1010): note asha.rao@example.com"]


def test_the_header_is_its_text_elements_as_keyword_value_lines():
    document = extract(_dicom(), "study.dcm", ocr=False)
    [segment] = document.segments
    assert segment.anchor.path == "dicom/header"
    assert segment.text.split("\n") == HEADER  # codes, times and UIDs are not text
    assert [segment.text[a:b] for a, b in segment.label_spans][:3] == [
        "PatientName", "PatientID", "PatientBirthDate"]
    assert document.skipped == []  # no pixels: nothing left unread
    assert ".dcm" in core.ALLOWED


def test_text_burned_into_uncompressed_pixels_is_read_with_ocr():
    engine = FakeOCR()
    pixels = bytes([0, 50, 100, 200, 10, 20, 30, 40])  # 4 x 2, 8-bit monochrome
    document = extract(_dicom(pixels), "study.dcm", ocr=True, ocr_engine=engine)
    assert [s.anchor.path for s in document.segments] == ["dicom/header", "dicom/frame/1"]
    assert document.segments[1].text == "Burned in: Asha Rao frame 1"
    assert engine.seen == [(4, 2, (0, 0, 0))]  # stretched to 8 bits: the darkest pixel is black
    assert document.skipped == []


def test_monochrome1_is_inverted_and_every_frame_is_read():
    engine = FakeOCR()
    pixels = bytes([0, 9, 9, 9, 9, 9, 9, 9]) * 2  # two frames, zero means white
    document = extract(_dicom(pixels, photometric="MONOCHROME1", frames=2), "series.dcm",
                       ocr=True, ocr_engine=engine)
    assert [s.anchor.path for s in document.segments][1:] == ["dicom/frame/1", "dicom/frame/2"]
    assert [pixel for _w, _h, pixel in engine.seen] == [(255, 255, 255)] * 2


@pytest.mark.parametrize("kwargs, ocr, why", [
    ({"compressed": True}, True, "compressed"),
    ({"pixels": bytes(8)}, False, "ocr_off"),
    ({"pixels": bytes(8), "photometric": "PALETTE COLOR"}, True, "color_space:PALETTE COLOR"),
])
def test_pixels_not_read_are_recorded_and_the_header_still_scanned(kwargs, ocr, why):
    document = extract(_dicom(**kwargs), "study.dcm", ocr=ocr, ocr_engine=FakeOCR())
    assert [s.anchor.path for s in document.segments] == ["dicom/header"]
    assert [(s.code, s.locus, s.detail) for s in document.skipped] == [
        ("dicom_pixels_not_read", "dicom/pixels", why)]


def test_frames_past_the_page_limit_are_recorded(monkeypatch):
    monkeypatch.setattr(core, "MAX_PAGES", 2)
    engine = FakeOCR()
    document = extract(_dicom(bytes(8) * 3, frames=3), "series.dcm", ocr=True, ocr_engine=engine)
    assert len(engine.seen) == 2
    assert [(s.code, s.detail) for s in document.skipped] == [
        ("dicom_pixels_not_read", "frames_over_limit:1")]


def test_a_file_without_the_dicom_marker_is_refused():
    with pytest.raises(ScanError) as error:
        extract(b"\0" * 128 + b"NOPE" + b"\0" * 64, "study.dcm", ocr=False)
    assert error.value.code == "file_type_mismatch"


def test_without_the_extra_a_dicom_file_fails_and_never_scans_as_empty(monkeypatch):
    monkeypatch.setitem(sys.modules, "pydicom", None)
    with pytest.raises(ScanError) as error:
        extract(_dicom(), "study.dcm", ocr=False)
    assert error.value.code == "format_extra_missing"


def test_findings_are_placed_in_the_header_or_a_frame():
    assert place_of("dicom/header").label == "Header"
    assert place_of("dicom/frame/2").where == "Page 2 · read from the picture"
