"""Compare OCR engines on synthetic (and optional custom) English/Hindi pages.

  python bench/ocr/compare.py provision   # one-time: download EasyOCR/Paddle models
  python bench/ocr/compare.py run         # offline: score every engine on every page

Pages: samples/generated/ (from make_samples.py) and samples/custom/ (your own
synthetic scans: <id>.png|jpg|tif|pdf + <id>.txt ground truth + optional
<id>.pii.txt with one expected value per line). Never put real customer
documents here.

PDFs are rendered with pypdfium2 at scale=2, the same as src/pii_app/extract/core.py.
Metrics: CER (character error rate, lower is better) and PII recall (share of
expected values found verbatim, ignoring whitespace and case).
"""

import json
import os
import statistics
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).parent
CACHE = HERE / ".cache"
SAMPLES = HERE / "samples"
OUT = HERE / "out"

# Keep all engine model files inside the bench cache, never in ~ or models/.
os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(CACHE / "paddlex"))

import numpy as np  # noqa: E402
import pypdfium2 as pdfium  # noqa: E402
from PIL import Image  # noqa: E402

# ---------------------------------------------------------------- engines

def order_lines(items: list[tuple[list, str]]) -> list[str]:
    """Group (box, text) detections into visual lines, top-to-bottom, left-to-right."""
    rows: list[list[tuple[float, float, float, str]]] = []
    for box, text in items:
        pts = np.asarray(box, dtype=float).reshape(-1, 2)
        y0, y1 = pts[:, 1].min(), pts[:, 1].max()
        entry = ((y0 + y1) / 2, pts[:, 0].min(), y1 - y0, text)
        for row in rows:
            if abs(row[0][0] - entry[0]) < 0.5 * max(row[0][2], entry[2]):
                row.append(entry)
                break
        else:
            rows.append([entry])
    rows.sort(key=lambda r: statistics.mean(e[0] for e in r))
    return [" ".join(e[3] for e in sorted(r, key=lambda e: e[1])) for r in rows]


class Tesseract:
    def __init__(self, lang: str, tessdata: Path | None, provision: bool):
        import pytesseract

        self.pt, self.lang = pytesseract, lang
        self.config = f'--tessdata-dir "{tessdata}"' if tessdata else ""

    def __call__(self, img: Image.Image) -> list[str]:
        text = self.pt.image_to_string(img, lang=self.lang, config=self.config, timeout=120)
        return [ln for ln in text.splitlines() if ln.strip()]


class EasyOCR:
    def __init__(self, provision: bool):
        import easyocr

        self.reader = easyocr.Reader(
            ["hi", "en"], gpu=False, verbose=False,
            model_storage_directory=str(CACHE / "easyocr"),
            download_enabled=provision,
        )

    def __call__(self, img: Image.Image) -> list[str]:
        res = self.reader.readtext(np.asarray(img))
        return order_lines([(box, text) for box, text, _conf in res])


class Paddle:
    def __init__(self, lang: str, provision: bool):
        if not provision:
            os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        from paddleocr import PaddleOCR

        self.ocr = PaddleOCR(
            lang=lang,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

    def __call__(self, img: Image.Image) -> list[str]:
        items = []
        for res in self.ocr.predict(np.asarray(img)[:, :, ::-1]):  # paddle expects BGR
            items += list(zip(res["rec_polys"], res["rec_texts"]))
        return order_lines(items)


ENGINES = {
    # Current production setting: system tessdata, English only.
    "tesseract_eng": lambda p: Tesseract("eng", None, p),
    "tesseract_hin+eng": lambda p: Tesseract("hin+eng", CACHE / "tessdata", p),
    "easyocr_hi+en": lambda p: EasyOCR(p),
    "paddle_en": lambda p: Paddle("en", p),
    "paddle_hi": lambda p: Paddle("hi", p),
}


# ---------------------------------------------------------------- data

def load_image(path: Path) -> Image.Image:
    if path.suffix.lower() == ".pdf":
        doc = pdfium.PdfDocument(str(path))
        try:
            page = doc[0]
            bitmap = page.render(scale=2)  # same as extract.py
            img = bitmap.to_pil().convert("RGB")
            bitmap.close()
            page.close()
            return img
        finally:
            doc.close()
    return Image.open(path).convert("RGB")


def load_pages() -> list[dict]:
    pages = []
    for meta_path in sorted((SAMPLES / "generated").glob("*.json")):
        meta = json.loads(meta_path.read_text())
        pages.append({
            "id": meta_path.stem, "path": meta_path.with_suffix(".pdf"),
            "group": f"{meta['style']}/{meta['lang']}", "quality": meta["quality"],
            "ref": meta["text"], "pii": meta["pii"],
        })
    custom = SAMPLES / "custom"
    for gt in sorted(custom.glob("*.txt")) if custom.exists() else []:
        if gt.name.endswith(".pii.txt"):
            continue
        src = next((gt.with_suffix(s) for s in (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
                    if gt.with_suffix(s).exists()), None)
        if src is None:
            sys.exit(f"custom ground truth {gt.name} has no matching image/PDF")
        pii_file = gt.with_name(gt.stem + ".pii.txt")
        pii_vals = [v.strip() for v in pii_file.read_text().splitlines() if v.strip()] if pii_file.exists() else []
        pages.append({
            "id": f"custom/{gt.stem}", "path": src, "group": "custom", "quality": "custom",
            "ref": gt.read_text().splitlines(), "pii": {f"value{i + 1}": v for i, v in enumerate(pii_vals)},
        })
    if not pages:
        sys.exit("no pages found; run make_samples.py first")
    return pages


# ---------------------------------------------------------------- metrics

def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def squash(text: str) -> str:
    return "".join(unicodedata.normalize("NFC", text).split()).casefold()


def score(ref_lines: list[str], hyp_lines: list[str], pii: dict) -> dict:
    ref, hyp = norm(" ".join(ref_lines)), norm(" ".join(hyp_lines))
    found = {k: squash(v) in squash(hyp) for k, v in pii.items()}
    return {
        "cer": levenshtein(ref, hyp) / max(len(ref), 1),
        "pii_found": sum(found.values()), "pii_total": len(found),
        "pii_missed": [k for k, ok in found.items() if not ok],
    }


# ---------------------------------------------------------------- main

def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if mode not in ("provision", "run"):
        sys.exit(__doc__)
    only = sys.argv[2].split(",") if len(sys.argv) > 2 else list(ENGINES)
    provision = mode == "provision"

    if provision:
        for name in only:
            print(f"provisioning {name} ...", flush=True)
            ENGINES[name](True)
        print("done; now run: compare.py run")
        return

    pages = load_pages()
    images = {p["id"]: load_image(p["path"]) for p in pages}
    results = {}
    for name in only:
        print(f"\n== {name}", flush=True)
        t0 = time.perf_counter()
        try:
            engine = ENGINES[name](False)
        except Exception as exc:  # report, never treat as an empty result
            print(f"   LOAD FAILED: {type(exc).__name__}: {exc}")
            results[name] = {"error": f"load: {type(exc).__name__}: {exc}"}
            continue
        load_s = time.perf_counter() - t0
        rows = []
        for p in pages:
            t = time.perf_counter()
            try:
                hyp = engine(images[p["id"]])
            except Exception as exc:
                print(f"   {p['id']}: FAILED {type(exc).__name__}: {exc}")
                rows.append({"id": p["id"], "group": p["group"], "quality": p["quality"],
                             "error": f"{type(exc).__name__}: {exc}"})
                continue
            row = {"id": p["id"], "group": p["group"], "quality": p["quality"],
                   "secs": time.perf_counter() - t, "hyp": hyp, **score(p["ref"], hyp, p["pii"])}
            rows.append(row)
            print(f"   {p['id']:<22} CER {row['cer']:.3f}  PII {row['pii_found']}/{row['pii_total']}"
                  f"  {row['secs']:.1f}s", flush=True)
        results[name] = {"load_secs": load_s, "pages": rows}

    OUT.mkdir(exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    report = summarise(results, pages)
    (OUT / "summary.md").write_text(report)
    print("\n" + report)


def summarise(results: dict, pages: list[dict]) -> str:
    groups = sorted({p["group"] for p in pages}) + ["ALL"]
    lines = ["CER, lower is better (PII recall). Failed pages count as CER 1.0 and 0 PII.", ""]
    lines.append("| engine | " + " | ".join(groups) + " | s/page | load s |")
    lines.append("|---" * (len(groups) + 3) + "|")
    for name, res in results.items():
        if "error" in res:
            lines.append(f"| {name} | " + " | ".join("LOAD FAILED" for _ in groups) + " | - | - |")
            continue
        cells = []
        for g in groups:
            rows = [r for r in res["pages"] if g == "ALL" or r["group"] == g]
            cer = statistics.mean(r.get("cer", 1.0) for r in rows)
            found = sum(r.get("pii_found", 0) for r in rows)
            total = sum(p["pii"].__len__() for p in pages if g == "ALL" or p["group"] == g)
            cells.append(f"{cer:.2f} ({found}/{total})")
        ok = [r["secs"] for r in res["pages"] if "secs" in r]
        lines.append(f"| {name} | " + " | ".join(cells)
                     + f" | {statistics.mean(ok) if ok else float('nan'):.1f} | {res['load_secs']:.0f} |")
    for quality in ("clean", "scan"):
        lines += ["", f"{quality} pages only:", ""]
        lines.append("| engine | CER | PII |")
        lines.append("|---|---|---|")
        for name, res in results.items():
            rows = [r for r in res.get("pages", []) if r["quality"] == quality]
            if rows:
                lines.append(f"| {name} | {statistics.mean(r.get('cer', 1.0) for r in rows):.2f} | "
                             f"{sum(r.get('pii_found', 0) for r in rows)}/"
                             f"{sum(len(p['pii']) for p in pages if p['quality'] == quality)} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
