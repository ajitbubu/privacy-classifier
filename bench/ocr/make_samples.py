"""Generate synthetic English/Hindi OCR test pages with ground truth.

Every value is fake and randomly generated. Output: samples/generated/
  <id>.pdf   image-only PDF (exercises the same render-then-OCR path as extract.py)
  <id>.png   the same page, for viewing
  <id>.json  {"text": [...lines], "pii": {label: value}, "style": ..., "lang": ...}

Run with the bench venv; Devanagari needs Pillow built with libraqm shaping:
  DYLD_LIBRARY_PATH=/opt/homebrew/lib .venv-ocrbench/bin/python bench/ocr/make_samples.py
"""

import io
import json
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

HERE = Path(__file__).parent
FONTS = HERE / ".cache" / "fonts"
OUT = HERE / "samples" / "generated"
PAGE = (1654, 2339)  # A4 at 200 dpi

NAMES = [
    ("राहुल वर्मा", "Rahul Verma"), ("सुनीता शर्मा", "Sunita Sharma"),
    ("अमित कुमार", "Amit Kumar"), ("प्रिया सिंह", "Priya Singh"),
    ("विकास गुप्ता", "Vikas Gupta"), ("अंजलि मेहता", "Anjali Mehta"),
]
STREETS = [("गांधी नगर", "Gandhi Nagar"), ("शिव कॉलोनी", "Shiv Colony"), ("नेहरू मार्ग", "Nehru Marg")]
CITIES = [("जयपुर", "Jaipur"), ("लखनऊ", "Lucknow"), ("भोपाल", "Bhopal"), ("पटना", "Patna")]


def fake_values(rng: random.Random) -> dict:
    (name_hi, name_en), (father_hi, father_en) = rng.sample(NAMES, 2)
    street_hi, street_en = rng.choice(STREETS)
    city_hi, city_en = rng.choice(CITIES)
    house = rng.randint(2, 98)
    first = name_en.split()[0].lower()
    return {
        "name_hi": name_hi, "name_en": name_en,
        "father_hi": father_hi, "father_en": father_en,
        "dob": f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/{rng.randint(1960, 2004)}",
        "phone": f"+91 {rng.randint(6, 9)}{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}",
        "aadhaar": f"{rng.randint(2, 9)}{rng.randint(100, 999)} {rng.randint(1000, 9999)} {rng.randint(1000, 9999)}",
        "pan": "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(5))
        + f"{rng.randint(1000, 9999)}" + rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ"),
        "email": f"{first}.{rng.randint(10, 99)}@example.com",
        "addr_hi": f"मकान नं. {house}, {street_hi}, {city_hi}",
        "addr_en": f"House No. {house}, {street_en}, {city_en}",
        "city_hi": city_hi, "city_en": city_en,
    }


def page_content(lang: str, v: dict) -> tuple[list[str], dict]:
    if lang == "en":
        lines = [
            "APPLICATION FORM",
            f"Name: {v['name_en']}",
            f"Father's Name: {v['father_en']}",
            f"Date of Birth: {v['dob']}",
            f"Address: {v['addr_en']}",
            f"Phone: {v['phone']}",
            f"Email: {v['email']}",
            f"PAN: {v['pan']}",
            "I certify that the above information is correct.",
        ]
        pii = {k: v[k] for k in ("name_en", "father_en", "dob", "phone", "email", "pan", "city_en")}
    elif lang == "hi":
        lines = [
            "आवेदन पत्र",
            f"नाम: {v['name_hi']}",
            f"पिता का नाम: {v['father_hi']}",
            f"जन्म तिथि: {v['dob']}",
            f"पता: {v['addr_hi']}",
            f"मोबाइल: {v['phone']}",
            f"आधार संख्या: {v['aadhaar']}",
            "मैं प्रमाणित करता हूँ कि उपरोक्त जानकारी सही है।",
        ]
        pii = {k: v[k] for k in ("name_hi", "father_hi", "dob", "phone", "aadhaar", "city_hi")}
    else:  # mixed: Hindi labels, values in both scripts
        lines = [
            "आवेदन पत्र / APPLICATION FORM",
            f"नाम / Name: {v['name_hi']} ({v['name_en']})",
            f"पिता का नाम: {v['father_hi']}",
            f"जन्म तिथि / DOB: {v['dob']}",
            f"पता: {v['addr_hi']}",
            f"Email: {v['email']}",
            f"मोबाइल / Mobile: {v['phone']}",
            f"आधार / Aadhaar: {v['aadhaar']}",
            f"PAN: {v['pan']}",
        ]
        pii = {k: v[k] for k in (
            "name_hi", "name_en", "father_hi", "dob", "email", "phone", "aadhaar", "pan", "city_hi",
        )}
    return lines, pii


def font_for(style: str, lang: str, size: int) -> ImageFont.FreeTypeFont:
    if style == "print":
        name = "Hind-Regular.ttf"
    elif lang == "en":
        name = "Caveat.ttf"
    else:
        name = "Kalam-Regular.ttf"  # Kalam covers Latin and Devanagari
    return ImageFont.truetype(str(FONTS / name), size, layout_engine=ImageFont.Layout.RAQM)


def render(lines: list[str], style: str, lang: str, rng: random.Random) -> Image.Image:
    page = Image.new("RGB", PAGE, (250, 249, 245) if style == "hand" else "white")
    draw = ImageDraw.Draw(page)
    size = 46 if style == "print" else (64 if lang == "en" else 52)
    font = font_for(style, lang, size)
    step = int(size * 2.1)
    y = 180
    if style == "hand":  # faint ruled lines like a paper form
        for ry in range(y + size + 20, PAGE[1] - 150, step):
            draw.line([(120, ry), (PAGE[0] - 120, ry)], fill=(190, 205, 230), width=2)
    for line in lines:
        if style == "print":
            draw.text((140, y), line, font=font, fill="black")
        else:  # per-line jitter: offset, slight slant, ink colour
            ink = rng.choice([(20, 30, 90), (15, 15, 20), (30, 40, 110)])
            box = font.getbbox(line)
            layer = Image.new("RGBA", (box[2] + 40, box[3] + 40), (0, 0, 0, 0))
            ImageDraw.Draw(layer).text((20, 20), line, font=font, fill=ink + (255,))
            layer = layer.rotate(rng.uniform(-1.8, 1.8), resample=Image.BICUBIC, expand=True)
            page.paste(layer, (140 + rng.randint(-15, 25), y + rng.randint(-8, 8)), layer)
        y += step
    return page


def degrade(img: Image.Image, rng: random.Random) -> Image.Image:
    """Simulate a poor scan: skew, resolution loss, blur, noise, JPEG artefacts."""
    img = img.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC, fillcolor=(235, 235, 230))
    w, h = img.size
    img = img.resize((int(w * 0.55), int(h * 0.55)), Image.BILINEAR).resize((w, h), Image.BILINEAR)
    img = img.filter(ImageFilter.GaussianBlur(0.9))
    arr = np.asarray(img).astype(np.int16)
    arr += np.random.default_rng(rng.randint(0, 2**32 - 1)).normal(0, 12, arr.shape).astype(np.int16)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=35)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")


def main() -> None:
    if not features.check("raqm"):
        sys.exit(
            "Pillow has no libraqm text shaping; Devanagari would render incorrectly.\n"
            "Install it (brew install libraqm) and run with DYLD_LIBRARY_PATH=/opt/homebrew/lib."
        )
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261111)
    count = 0
    for style in ("print", "hand"):
        for lang in ("en", "hi", "mixed"):
            for quality in ("clean", "scan"):
                lines, pii = page_content(lang, fake_values(rng))
                img = render(lines, style, lang, rng)
                if quality == "scan":
                    img = degrade(img, rng)
                sid = f"{style}_{lang}_{quality}"
                img.save(OUT / f"{sid}.png")
                img.save(OUT / f"{sid}.pdf", "PDF", resolution=200)
                meta = {"text": lines, "pii": pii, "style": style, "lang": lang, "quality": quality}
                (OUT / f"{sid}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
                count += 1
    print(f"wrote {count} synthetic pages to {OUT}")


if __name__ == "__main__":
    main()
