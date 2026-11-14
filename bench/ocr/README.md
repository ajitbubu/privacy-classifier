# OCR engine comparison (English + Hindi)

Dev-only benchmark. It is not part of the scanner and is not imported by `pii_app`.
It compares Tesseract, EasyOCR and PaddleOCR on synthetic form pages
(printed and handwriting-style fonts, clean and degraded "scan" variants,
English / Hindi / mixed).

Every value on the generated pages is fake. Never put real customer documents
in `samples/`.

## Setup (once)

```bash
brew install tesseract libraqm            # libraqm: correct Devanagari shaping in Pillow
uv venv .venv-ocrbench --python 3.12
uv pip install --python .venv-ocrbench/bin/python \
  pillow pypdfium2 pytesseract easyocr paddlepaddle paddleocr

# fonts (OFL) + Tesseract "best" language data
mkdir -p bench/ocr/.cache/fonts bench/ocr/.cache/tessdata
G=https://github.com/google/fonts/raw/main/ofl
curl -sfL -o bench/ocr/.cache/fonts/Hind-Regular.ttf  $G/hind/Hind-Regular.ttf
curl -sfL -o bench/ocr/.cache/fonts/Kalam-Regular.ttf $G/kalam/Kalam-Regular.ttf
curl -sfL -o bench/ocr/.cache/fonts/Caveat.ttf        "$G/caveat/Caveat%5Bwght%5D.ttf"
T=https://github.com/tesseract-ocr/tessdata_best/raw/main
curl -sfL -o bench/ocr/.cache/tessdata/hin.traineddata $T/hin.traineddata
curl -sfL -o bench/ocr/.cache/tessdata/eng.traineddata $T/eng.traineddata

# download EasyOCR / Paddle models into bench/ocr/.cache (the only step that downloads)
.venv-ocrbench/bin/python bench/ocr/compare.py provision
```

## Run

```bash
DYLD_LIBRARY_PATH=/opt/homebrew/lib .venv-ocrbench/bin/python bench/ocr/make_samples.py
.venv-ocrbench/bin/python bench/ocr/compare.py run                 # all engines
.venv-ocrbench/bin/python bench/ocr/compare.py run paddle_hi,easyocr_hi+en
```

Results: `bench/ocr/out/summary.md` (table) and `bench/ocr/out/results.json`
(per page, including OCR text).

## Your own test pages

Put `<id>.png|jpg|tif|pdf` in `bench/ocr/samples/custom/` with `<id>.txt`
(exact ground-truth text) and optionally `<id>.pii.txt` (one expected value per
line). Real handwriting written by you on a blank form, with made-up values, is
the most useful addition: the handwriting fonts here are far neater than real
handwriting.

## Engines

| name | what |
|---|---|
| `tesseract_eng` | current production setting (system tessdata, English only) |
| `tesseract_hin+eng` | Tesseract with tessdata_best Hindi + English |
| `easyocr_hi+en` | EasyOCR 1.7, Hindi + English reader |
| `paddle_en` | PaddleOCR 3.x, `lang="en"` (PP-OCRv6 medium) |
| `paddle_hi` | PaddleOCR 3.x, `lang="hi"` (PP-OCRv5 det + Devanagari rec) |

## Metrics and limits

- CER: edit distance / reference length on whitespace-normalised NFC text. Line
  order matters, so layout mistakes count as errors.
- PII recall: an expected value counts as found only if it appears exactly
  (ignoring whitespace and case). One wrong digit is a miss.
- 12 synthetic pages are a smoke test, not an evaluation corpus. Treat small
  differences as noise.
