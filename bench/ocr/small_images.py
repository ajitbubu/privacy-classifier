"""gap T107: OCR on small images (ID cards, phone crops), before and after preparing them.

Dev-only, like compare.py. Every value is invented. Two sets:
  cards  licence-style cards drawn here at card size (510x324), on a patterned background,
         field labels as on a real card ("4d DL No.", "4a Iss", "3 DOB"), the DOB in red;
  pages  the generated English form pages (make_samples.py) shrunk to card width.
For each OCR variant: the share of planted values found whole in the text, and with --model
the planted card values that fall inside a model detection (needs PII_MODEL_PATH etc., as the scanner).

  python bench/ocr/small_images.py [--model]
"""

import json
import random
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).parent
FIRST = ["JANICE", "ROBERT", "MARIA", "DAVID", "AISHA", "THOMAS", "LUCIA", "KEVIN"]
LAST = ["SAMPLE", "OKAFOR", "LINDQVIST", "HARTMAN", "MORENO", "BRENNAN", "TANAKA", "WALSH"]
STREETS = ["HESSLER BOULEVARD", "MAPLE AVENUE", "RIVER ROAD", "OAK STREET", "PINE LANE",
           "HARBOR DRIVE", "CEDAR COURT", "MILL ROAD"]
CITIES = [("NEW CASTLE", "DE", "19720"), ("DOVER", "DE", "19901"), ("AUSTIN", "TX", "73301"),
          ("SALEM", "OR", "97301"), ("ALBANY", "NY", "12207"), ("BOISE", "ID", "83702"),
          ("TOPEKA", "KS", "66603"), ("HELENA", "MT", "59601")]


def card(i: int) -> tuple[Image.Image, dict[str, str]]:
    rnd = random.Random(i)
    first, last = FIRST[i % 8], LAST[(i * 3) % 8]
    city, state, zip_ = CITIES[(i * 5) % 8]
    values = {
        "dl": str(rnd.randint(10_000_000, 99_999_999)),
        "first": first, "last": last,
        "street": f"{rnd.randint(100, 9999)} {STREETS[(i * 7) % 8]}",
        "city": city, "zip": f"{zip_}-{rnd.randint(1000, 9999)}",
        "iss": f"0{rnd.randint(1, 9)}/{rnd.randint(10, 28)}/2023",
        "dob": f"{rnd.randint(10, 12)}/{rnd.randint(10, 28)}/19{rnd.randint(50, 99)}",
    }
    image = Image.new("RGB", (510, 324), (236, 230, 214))
    draw = ImageDraw.Draw(image)
    for y in range(-324, 324, 9):  # the guilloche-like background
        draw.line([(0, y), (510, y + 324)], fill=(205, 214, 230), width=1)
        draw.arc([(-60 + y, 40), (240 + y, 340)], 0, 180, fill=(222, 200, 196))
    draw.rectangle([(30, 70), (150, 230)], fill=(180, 200, 220))  # where the photo is
    small, mid = ImageFont.load_default(size=11), ImageFont.load_default(size=15)
    blue, ink, red = (40, 70, 150), (25, 25, 30), (190, 20, 20)
    rows = [((165, 70), "4d DL No.", values["dl"]), ((165, 92), "9 Class", "D"),
            ((165, 112), "4a Iss", values["iss"])]
    for (x, y), label, value in rows:
        draw.text((x, y + 3), label, fill=blue, font=small)
        draw.text((x + 62, y), value, fill=ink, font=mid)
    draw.text((165, 136), f"1 {last}", fill=ink, font=mid)
    draw.text((165, 154), f"2 {first}", fill=ink, font=mid)
    draw.text((165, 178), f"8 {values['street']}", fill=ink, font=mid)
    draw.text((177, 196), f"{city}, {state} {values['zip']}", fill=ink, font=mid)
    draw.text((370, 222), "3 DOB", fill=blue, font=small)
    draw.text((370, 236), values["dob"], fill=red, font=mid)
    draw.text((165, 222), "15 Sex  16 Hgt", fill=blue, font=small)
    draw.text((165, 236), "F  5'-04\"", fill=ink, font=mid)
    return image, values


def pages() -> list[tuple[Image.Image, dict[str, str]]]:
    out = []
    for path in sorted((HERE / "samples" / "generated").glob("*_en_*.png")):
        truth = json.loads(path.with_suffix(".json").read_text())
        image = Image.open(path).convert("RGB")
        width = 600
        image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
        out.append((image, {k: v for k, v in truth["pii"].items() if v}))
    return out


def variant(name: str, image: Image.Image) -> str:
    import pytesseract

    if name == "today":
        return str(pytesseract.image_to_string(image.convert("RGB"), lang="eng", timeout=60))
    if name == "pipeline":  # what the scanner does now (pii_app.extract.ocr)
        sys.path.insert(0, str(HERE.parent.parent / "src"))
        from pii_app.extract.ocr import TesseractOCR

        return TesseractOCR("eng")(image)
    gray = ImageOps.grayscale(image)
    factor, psm = {"gray x2": (2, ""), "gray x2 psm6": (2, "--psm 6"),
                   "gray x3": (3, ""), "gray x1": (1, "")}[name]
    if factor > 1:
        gray = gray.resize((gray.width * factor, gray.height * factor), Image.LANCZOS)
    return str(pytesseract.image_to_string(gray, lang="eng", config=psm, timeout=60))


def found(text: str, value: str) -> bool:
    squash = lambda s: re.sub(r"\s+", " ", s).strip().lower()  # noqa: E731
    return squash(value) in squash(text)


def covered(text: str, value: str, spans: list[tuple[int, int]]) -> bool:
    """A planted value read whole and inside one detection (bench scoring only)."""
    at = text.find(value)
    return at >= 0 and any(a <= at and at + len(value) <= b for a, b in spans)


def main() -> None:
    use_model = "--model" in sys.argv
    names = ["today", "gray x1", "gray x2", "gray x2 psm6", "gray x3"]
    if "--pipeline" in sys.argv:
        names.append("pipeline")
    sets = {"cards": [card(i) for i in range(8)], "pages": pages()}
    detector = None
    if use_model:
        sys.path.insert(0, str(HERE.parent.parent / "src"))
        from pii_app.providers import build_model_detector
        from pii_app.settings import load_settings
        detector = build_model_detector(load_settings())
    print("| variant | cards: values in text | pages: values in text |"
          + (" cards: values detected |" if use_model else ""))
    print("|---|---|---|" + ("---|" if use_model else ""))
    for name in names:
        cells, entities = [], 0
        for set_name, items in sets.items():
            hit = total = 0
            for image, values in items:
                text = variant(name, image)
                hit += sum(found(text, v) for v in values.values())
                total += len(values)
                if detector is not None and set_name == "cards":
                    from pii_app.schema import Anchor, Segment
                    segment = Segment(id="s", text=text, method="image_ocr",
                                      anchor=Anchor(path="image/frame/1"))
                    spans = [(d.start, d.end) for d in detector.detect(segment)]
                    entities += sum(covered(text, v, spans) for v in values.values())
            cells.append(f"{hit}/{total}")
        print(f"| {name} | " + " | ".join(cells) + (f" | {entities} |" if use_model else " |"))


if __name__ == "__main__":
    main()
