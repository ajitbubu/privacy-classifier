import argparse
from pathlib import Path

from .extract import MAX_BYTES
from .pipeline import Pipeline
from .providers import build_model_detector
from .schema import ScanError
from .settings import load_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--force-pdf-ocr", action="store_true")
    args = parser.parse_args()

    # Settings messages name only env vars and their values, never document data.
    try:
        settings = load_settings()
    except ValueError as exc:
        parser.exit(2, f"Configuration error: {exc}\n")

    # Never print exception text from here on: it can carry document content.
    try:
        # Read at most the limit plus one byte, including for growing files.
        with args.file.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)

        pipeline = Pipeline(
            model_detector=build_model_detector(settings),
            model_revision=settings.model_revision,
        )

        result = pipeline.scan(
            data,
            args.file.name,
            ocr=not args.no_ocr and settings.ocr,
            force_pdf_ocr=args.force_pdf_ocr,
            ocr_lang=settings.ocr_lang,
        )

        print(result.model_dump_json(indent=2))

    except ScanError as exc:
        parser.exit(2, f"Scan failed: {exc.code}\n")
    except Exception:
        parser.exit(2, "Scan failed; document content was not logged.\n")


if __name__ == "__main__":
    main()
