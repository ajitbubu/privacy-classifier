import argparse
import json
import os
import sys
from pathlib import Path

from .dictionary import DictionaryError
from .extract import MAX_BYTES
from .pipeline import Pipeline
from .providers import build_extra_detectors, build_model_detector, build_ocr_engine
from .schema import ScanError
from .settings import load_settings

COMMANDS = {"migrate", "run", "report", "serve"}


def main():
    if len(sys.argv) > 1 and sys.argv[1] in COMMANDS:
        return ops_main(sys.argv[1:])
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
            extra_detectors=build_extra_detectors(settings),
            ocr_engine=build_ocr_engine(settings),
        )

        result = pipeline.scan(
            data,
            args.file.name,
            ocr=not args.no_ocr and settings.ocr,
            force_pdf_ocr=args.force_pdf_ocr,
            ocr_lang=settings.ocr_lang,
        )

        print(result.model_dump_json(indent=2))

    except DictionaryError as exc:
        parser.exit(2, f"Dictionary error: {exc.code} {' '.join(exc.fields)}\n")
    except ScanError as exc:
        parser.exit(2, f"Scan failed: {exc.code}\n")
    except Exception:
        parser.exit(2, "Scan failed; document content was not logged.\n")


def ops_main(argv: list[str]) -> None:
    """Scheduled-scan commands. Errors print fixed codes and field names only."""
    from . import jobs
    from .alerts import AlertConfigError
    from .keys import KeyConfigError
    from .store import Store, StoreError, migrate

    parser = argparse.ArgumentParser(prog="privacy-scan")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="create or upgrade the store schema")
    run = sub.add_parser("run", help="run one scan job")
    run.add_argument("--job", required=True)
    serve = sub.add_parser("serve", help="run jobs continuously on their interval_minutes")
    serve.add_argument("--job", action="append", required=True)
    report = sub.add_parser("report", help="write the inventory CSV for a job's source")
    report.add_argument("--job", required=True)
    report.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    store_url = os.getenv("PII_STORE_URL", "")
    try:
        if args.command == "migrate":
            migrate(store_url)
            print(json.dumps({"migrated": True}))
            return

        if args.command == "serve":
            return _serve(args.job, store_url)

        job = jobs.load_job(args.job)
        store = Store(store_url)
        try:
            if args.command == "report":
                from .report import write_csv

                source_id = store.ensure_source(job.name, job.source.kind)
                if args.out:
                    with args.out.open("w", newline="", encoding="utf-8") as handle:
                        rows = write_csv(store, source_id, handle)
                    print(json.dumps({"rows": rows}))
                else:
                    write_csv(store, source_id, sys.stdout)
                return

            outcome = _job_runner(store)(job)
            _print_outcome(job, outcome)
            sys.exit(outcome.exit_code)
        finally:
            store.close()
    except DictionaryError as exc:
        parser.exit(2, f"Dictionary error: {exc.code} {' '.join(exc.fields)}\n")
    except jobs.JobConfigError as exc:
        parser.exit(2, f"Job error: {exc.code} {' '.join(exc.fields)}\n")
    except KeyConfigError as exc:
        parser.exit(2, f"Key error: {exc.code}\n")
    except AlertConfigError as exc:
        parser.exit(2, f"Alert error: {exc.code}\n")
    except StoreError as exc:
        parser.exit(3, f"Store error: {exc.code}\n")
    except ValueError as exc:  # settings errors name env vars only
        parser.exit(2, f"Configuration error: {exc}\n")


def _job_runner(store):
    """Build the pipeline, key ring and runner config once; return job -> outcome."""
    from . import jobs
    from .keys import load_keyring

    settings = load_settings()
    pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        ocr_engine=build_ocr_engine(settings),
    )
    keyring = load_keyring(os.getenv("PII_HMAC_KEYRING"))
    config = jobs.RunnerConfig.from_env()
    return lambda job: jobs.run_job(job, store=store, pipeline=pipeline, keyring=keyring,
                                    settings=settings, config=config)


def _print_outcome(job, outcome) -> None:
    if outcome is None:
        print(json.dumps({"job": job.name, "status": "crashed"}), flush=True)
    else:
        print(json.dumps({"job": job.name, "run_id": outcome.run_id, "status": outcome.status,
                          "summary": outcome.summary}), flush=True)


def stop_handler(stop):
    """Signal handler that sets `stop` from a helper thread. Handlers run in
    the main thread; if the signal lands while the main thread is inside
    stop.wait() holding the event's internal lock, calling stop.set() there
    would wait on that lock forever."""
    import threading

    return lambda *_: threading.Thread(target=stop.set, daemon=True).start()


def _serve(job_paths: list[str], store_url: str) -> None:
    import signal
    import threading

    from . import jobs
    from .alerts import WebhookSink
    from .scheduler import Scheduler, check_jobs
    from .store import Store

    loaded = [jobs.load_job(path) for path in job_paths]
    check_jobs(loaded)  # before loading the model or keys
    for job in loaded:  # fail at startup, not at the first run
        for alert in job.alerts:
            WebhookSink.from_secret_file(alert.url_secret)
    store = Store(store_url)
    try:
        scheduler = Scheduler(loaded, store, _job_runner(store), on_outcome=_print_outcome)
        stop = threading.Event()
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, stop_handler(stop))
        scheduler.serve(stop)
    finally:
        store.close()


if __name__ == "__main__":
    main()
