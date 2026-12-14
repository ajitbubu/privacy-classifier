import argparse
import json
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from .detectors.dictionary import DictionaryError
from .extract.core import MAX_BYTES
from .pipeline import Pipeline
from .providers import (
    build_adjudicator,
    build_extra_detectors,
    build_model_detector,
    build_ocr_engine,
    build_verifier,
)
from .schema import ScanError
from .settings import load_settings

COMMANDS = {"migrate", "run", "report", "serve", "runs", "sources", "model", "datagen", "train",
            "transform", "train-verifier", "export-reviews", "detokenize", "vault", "policy",
            "redact", "eval"}


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in COMMANDS:
        return ops_main(sys.argv[1:])
    parser = argparse.ArgumentParser()
    # gap T51c (engine plan R-ING-1): "-" reads raw text from stdin. Never an argument:
    # a value on the command line lands in shell history and the process list.
    parser.add_argument("file", type=Path, help='a file, or "-" for text on stdin')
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
        if str(args.file) == "-":
            data, name = sys.stdin.buffer.read(MAX_BYTES + 1), "stdin.txt"
        else:
            with args.file.open("rb") as handle:
                data = handle.read(MAX_BYTES + 1)
            name = args.file.name

        pipeline = Pipeline(
            model_detector=build_model_detector(settings),
            model_revision=settings.model_revision,
            extra_detectors=build_extra_detectors(settings),
            verifier=build_verifier(settings),  # gap T28d
            adjudicator=build_adjudicator(settings),  # gap T49
            ocr_engine=build_ocr_engine(settings),
        )

        result = pipeline.scan(
            data,
            name,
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
    from .audit.keys import KeyConfigError
    from .jobs import jobs
    from .jobs.alerts import AlertConfigError
    from .store.store import Store, StoreError, migrate

    parser = argparse.ArgumentParser(prog="privacy-scan")
    sub = parser.add_subparsers(dest="command", required=True)
    mig = sub.add_parser("migrate", help="create or upgrade the store schema")
    # redesign E-O1: roll back to an older revision after reverting a release (drops what the
    # newer migrations added, so it asks for --yes)
    mig.add_argument("--to", default=None, help="the revision to move to (default: the latest)")
    mig.add_argument("--yes", action="store_true", help="confirm a move to an older revision")
    run = sub.add_parser("run", help="run one scan job")
    run.add_argument("--job", required=True)
    # gap T114: queue the run in the task ledger (PostgreSQL) for `python -m pii_app.worker
    # --role all` workers instead of reading it here; prints the run and returns at once
    how = run.add_mutually_exclusive_group()  # gap T126: a changes run is a plain run
    how.add_argument("--ledger", action="store_true")
    # gap T117 S9c: one changes run from the job's change feed (changes: delta) now
    how.add_argument("--changes", action="store_true")
    serve = sub.add_parser("serve", help="run jobs continuously on their interval_minutes")
    serve.add_argument("--job", action="append", required=True)
    # gap T129: due full runs queued in the task ledger for the workers; changes runs stay here
    serve.add_argument("--ledger", action="store_true")
    report = sub.add_parser("report", help="write the inventory report for a job's source")
    report.add_argument("--job", required=True)
    report.add_argument("--out", type=Path)
    # gap T48: jsonl, one finding per line (R-OUT-1); summary, counts as JSON (R-OUT-3)
    report.add_argument("--format", choices=("csv", "html", "jsonl", "summary"), default="csv")
    runs = sub.add_parser("runs", help="list a job's recent runs, newest first")
    runs.add_argument("--job", required=True)
    runs.add_argument("--limit", type=int, default=20)
    sources = sub.add_parser("sources", help="source checks")
    actions = sources.add_subparsers(dest="action", required=True)
    test = actions.add_parser(
        "test", help="check that a job's source can be listed and read; scans nothing")
    test.add_argument("--job", required=True)
    estate = actions.add_parser(  # gap T111
        "estate", help="count each job's objects and listed bytes; reads no content, scans nothing")
    estate.add_argument("--job", action="append", required=True,
                        help="a job file (repeat for each)")
    found = actions.add_parser(
        "discover", help="list a parent folder's folders that no job scans; scans nothing")
    found.add_argument("--parent", required=True)
    found.add_argument("--job", action="append", default=[],
                       help="a job file in use (repeat for each)")
    found.add_argument("--template", help="write a job file for each unscanned folder, from this job")
    found.add_argument("--out-dir", type=Path, help="where to write them (with --template)")
    model = sub.add_parser("model", help="model checksum manifest; loads no model")
    model_actions = model.add_subparsers(dest="action", required=True)
    manifest = model_actions.add_parser(
        "manifest", help="write the checksums of a provisioned model directory")
    manifest.add_argument("--path", required=True, help="the model directory")
    manifest.add_argument("--out", required=True, type=Path,
                          help="where to write it; keep it outside the model directory")
    manifest.add_argument("--revision", help="the revision it was provisioned at (recorded; "
                                             "scans report it as the model's revision)")
    check = model_actions.add_parser(
        "verify", help="compare a model directory with its manifest")
    check.add_argument("--path", required=True)
    check.add_argument("--manifest", required=True)
    # gap T28a
    datagen = sub.add_parser(
        "datagen", help="write synthetic training data (JSONL); loads no model, reads no source")
    datagen.add_argument("--n", type=int, required=True, help="number of documents")
    datagen.add_argument("--hard-negative-ratio", type=float, default=0.25)
    datagen.add_argument("--seed", type=int, default=1)
    datagen.add_argument("--out", type=Path, required=True)
    datagen.add_argument("--dev", action="store_true",  # gap T80b
                         help="the held-out dev split: values training never uses")
    datagen.add_argument("--weights", default="",  # gap T109
                         help="families whose share differs, e.g. bank_letter=0,us_licence=3")
    # gap T28c
    train = sub.add_parser(
        "train", help="fine-tune the local model with LoRA (needs the train extra)")
    train.add_argument("--config", type=Path, required=True)
    # gap T28d
    train_verifier = sub.add_parser(
        "train-verifier", help="train the local verifier (needs the train extra)")
    train_verifier.add_argument("--config", type=Path, required=True)
    # gap T28d2
    export_reviews = sub.add_parser(
        "export-reviews", help="reviewer decisions as verifier examples (writes real values)")
    export_reviews.add_argument("--out", type=Path, required=True)
    export_reviews.add_argument("--uploads", action="store_true",
                                help="Redact decisions of upload scans (needs PII_DATA_DIR)")
    export_reviews.add_argument("--job", action="append", default=[],
                                help="false-positive marks of this job's source; repeatable")
    # gap T44: what a policy file gives each data type.
    policy = sub.add_parser("policy", help="check a policy file and show each data type's action")
    policy_sub = policy.add_subparsers(dest="action", required=True)
    policy_check = policy_sub.add_parser("check")
    policy_check.add_argument("--policy", type=Path, required=True)
    policy_check.add_argument("--source-type", default="file")
    policy_check.add_argument("--jurisdiction")
    policy_sub.add_parser("status")  # gap T70: the policy version and its legal review sign-offs
    # gap T26c: the tokenize vault, for an operator on the host. Audited like the API.
    detokenize = sub.add_parser("detokenize", help="the value behind one vault token (audited)")
    detokenize.add_argument("--token", required=True)
    detokenize.add_argument("--reason", required=True)
    vault = sub.add_parser("vault", help="vault upkeep: sweep expired rows, erase a value")
    vault_sub = vault.add_subparsers(dest="action", required=True)
    vault_sub.add_parser("sweep", help="delete rows past PII_VAULT_RETENTION_DAYS")
    # gap T52d: stop the API and the worker first; afterwards point PII_VAULT_KEY_FILE at it.
    rotate = vault_sub.add_parser("rotate-key", help="re-encrypt every row under a new key")
    rotate.add_argument("--new-key-file", required=True,
                        help="32 raw bytes or 64 hex characters, readable by its owner only")
    rotate.add_argument("--reason", required=True)
    erase = vault_sub.add_parser("erase", help="delete a value's row; the value is read from stdin")
    erase.add_argument("--entity", required=True)
    erase.add_argument("--reason", required=True)
    # gap T45: redacted copies of a folder's files, never in place.
    redact = sub.add_parser("redact", help="write redacted copies of a folder's files to a target")
    redact.add_argument("--source", type=Path, required=True)
    redact.add_argument("--target", type=Path, required=True,
                        help="an empty or new directory outside the source")
    redact.add_argument("--policy", type=Path,
                        help="policy file (default: every finding gets the Label style)")
    redact.add_argument("--jurisdiction")
    redact.add_argument("--include", action="append", help="pattern; repeatable (default: all)")
    redact.add_argument("--exclude", action="append", default=[], help="pattern; repeatable")
    # gap T47: span-level scores against gold JSONL (engine plan §6.3).
    evaluate = sub.add_parser("eval", help="span-level precision, recall and F1 against gold JSONL")
    evaluate.add_argument("--gold", type=Path,
                          help="gold JSONL (default: data/gold/spans/gold.jsonl in a checkout)")
    evaluate.add_argument("--format", choices=("json", "markdown"), default="json")
    # gap T27a
    transform = sub.add_parser(
        "transform", help="write a transformed copy of a SQL source's tables to its target")
    transform.add_argument("--job", required=True)
    args = parser.parse_args(argv)

    store_url = os.getenv("PII_STORE_URL", "")
    try:
        if args.command == "model":
            sys.exit(_model(args))

        if args.command == "datagen":
            from .train import datagen as generator

            weights = {name.strip(): float(share) for name, _, share in
                       (item.partition("=") for item in args.weights.split(",") if item.strip())}
            print(json.dumps(generator.write(args.out, args.n, args.hard_negative_ratio,
                                             args.seed, "dev" if args.dev else "train", weights)))
            return

        if args.command == "train":
            from .train import finetune

            print(json.dumps(finetune.finetune(finetune.load_config(args.config))))
            return

        if args.command == "train-verifier":
            from .train import verifier as verifier_training

            print(json.dumps(verifier_training.train_verifier(
                verifier_training.load_config(args.config), _pipeline())))
            return

        if args.command == "policy" and args.action == "status":  # gap T70
            from .policy.reviews import status

            print(json.dumps(status(), indent=1))
            return
        if args.command == "policy":
            from .policy.catalog import DATA_TYPES
            from .policy.engine import PolicyError, check_run, load_policy

            try:
                check_run(args.source_type, args.jurisdiction)
                checked = load_policy(args.policy)
            except PolicyError as exc:
                parser.exit(2, f"Policy error: {exc.code} {' '.join(exc.fields)}\n")
            per_type = {entity: checked.resolve(entity, args.source_type, args.jurisdiction).action
                        for entity in sorted(DATA_TYPES)}
            print(json.dumps({"rules": len(checked.document.rules),
                              "default_action": checked.default.action, "actions": per_type},
                             indent=1))
            return

        if args.command in ("detokenize", "vault"):
            sys.exit(_vault_command(args, parser))

        if args.command == "export-reviews":
            sys.exit(_export_reviews(args, store_url, parser))

        if args.command == "eval":
            from .eval.spans import GOLD_SPANS, GoldError, load_gold, markdown, score

            try:
                documents = load_gold(args.gold or GOLD_SPANS)
            except GoldError as exc:
                parser.exit(2, f"Gold error: {exc}\n")
            scored = score(_pipeline(), documents)
            print(markdown(scored) if args.format == "markdown"
                  else json.dumps(scored, indent=1, sort_keys=True))
            return

        if args.command == "redact":
            sys.exit(_redact_folder(args, parser))

        if args.command == "transform":
            from .transform.sql_copy import TransformError, transform_job

            try:
                summary = transform_job(jobs.load_job(args.job), _pipeline(), load_settings())
            except TransformError as exc:
                parser.exit(2, f"Transform error: {exc.code}\n")
            print(json.dumps(summary, sort_keys=True))
            # /review of PR #10: a failed drop of an old copy is partial, as a refusal is
            sys.exit(1 if summary["tables_refused"] or summary["drop_failures"] else 0)

        if args.command == "migrate":
            if args.to is not None and not args.yes:
                parser.exit(2, "Store error: migrate_to_needs_yes (a move to another revision can drop "
                               "columns; add --yes)\n")
            reached = migrate(store_url, args.to or "head")
            print(json.dumps({"migrated": True, "revision": reached}))
            return

        if args.command == "serve":
            return _serve(args.job, store_url, ledger=args.ledger)

        if args.command == "sources" and args.action == "discover":
            if bool(args.template) != bool(args.out_dir):
                parser.exit(2, "Use --template and --out-dir together.\n")
            sys.exit(_discover(args))

        if args.command == "sources" and args.action == "estate":
            sys.exit(_estate(args.job))

        job = jobs.load_job(args.job)
        if args.command == "sources":
            sys.exit(_test_source(job))
        store = Store(store_url)
        try:
            if args.command == "runs":
                source_id = store.source_id(job.name)
                rows = store.runs_for_source(source_id, args.limit) if source_id else []
                print(json.dumps({"job": job.name, "runs": [
                    {"run_id": row.id, "status": row.status, "started": _utc(row.started_ms),
                     "finished": _utc(row.finished_ms), "error_code": row.error_code,
                     "summary": row.summary,
                     # gap T120: a full run's scope digest, cutoff and consistency method
                     **({"baseline": row.versions["baseline"]}
                        if "baseline" in (row.versions or {}) else {})} for row in rows]},
                    indent=2))
                return

            if args.command == "report":
                from .jobs.report import summary as summary_counts
                from .jobs.report import write_csv, write_html, write_jsonl

                source_id = store.ensure_source(job.name, job.source.kind)

                def write(handle: TextIO) -> int:
                    if args.format == "html":
                        return write_html(store, source_id, job.name, handle)
                    if args.format == "jsonl":
                        return write_jsonl(store, job.name, source_id, handle)
                    if args.format == "summary":
                        handle.write(json.dumps(summary_counts(store, job.name, source_id), indent=1,
                                                sort_keys=True) + "\n")
                        return 1
                    return write_csv(store, source_id, handle)

                if args.out:
                    # Owner-only: findings carry keyed value digests, the identifier
                    # /v1/lookup matches on (gap T48; /review of PR #8).
                    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                        written = write(handle)
                    print(json.dumps({"rows": written}))
                else:
                    write(sys.stdout)
                return

            if args.ledger or (job.ledger and not args.changes):  # gap T114, T130
                outcome = _ledger_start(store, job)
            elif args.changes:  # gap T117 S9c
                outcome = _job_runner(store)(job, delta=True)
            else:
                outcome = _job_runner(store)(job)
            _print_outcome(job, outcome)
            sys.exit(outcome.exit_code)
        finally:
            store.close()
    except DictionaryError as exc:
        parser.exit(2, f"Dictionary error: {exc.code} {' '.join(exc.fields)}\n")
    except ScanError as exc:
        parser.exit(2, f"Model error: {exc.code}\n")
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


def _model(args: argparse.Namespace) -> int:
    """Write or check a model checksum manifest. Prints model file names only."""
    from .detectors import model_manifest

    if args.action == "manifest":
        if Path(args.path).resolve() in args.out.resolve().parents:
            print("Keep the manifest outside the model directory.", file=sys.stderr)
            return 2
        print(json.dumps({"files": model_manifest.write_manifest(args.path, args.out,
                                                                 args.revision)}))
        return 0
    found = model_manifest.differences(args.path, args.manifest)
    print(json.dumps({"verified": not any(found.values()), **found}, indent=2))
    return 1 if any(found.values()) else 0


def _utc(ms: int | None) -> str | None:
    from datetime import UTC, datetime

    return None if ms is None else datetime.fromtimestamp(ms / 1000, UTC).isoformat(
        timespec="seconds")


def _test_source(job: Any) -> int:
    """`sources test`: list the source, read its first asset, and read the alert
    secrets. Scans nothing, stores nothing, sends nothing; prints counts and
    fixed codes only, never a path. Returns the exit code."""
    from .jobs import jobs
    from .jobs.alerts import build_sink

    for alert in job.alerts:
        build_sink(alert)  # AlertConfigError -> exit 2
    connector = jobs.build_connector(job)
    result = {"job": job.name, "kind": job.source.kind}
    probe = jobs.probe_source(connector)
    if "error" in probe:
        print(json.dumps({**result, "status": "failed", "error": probe["error"]}))
        return jobs.EXIT_PARTIAL
    print(json.dumps({**result, "status": probe["status"], "assets": probe["assets"],
                      "first_asset_read": probe["first_asset_read"],
                      "connector": getattr(connector, "stats", {}),
                      "alert_secrets_readable": len(job.alerts)}))
    return jobs.EXIT_OK if probe["status"] == "ok" else jobs.EXIT_PARTIAL


def _estate(paths: list[str]) -> int:
    """`sources estate` (gap T111): one JSON line per job with its listing counted, then the
    total. Counts, shapes and extensions only, never a name or a path. Exit 5 when a listing
    failed part way (its line says how far it got)."""
    from .jobs import estate, jobs

    rows = []
    for path in paths:
        job = jobs.load_job(path)
        row = {"job": job.name, "kind": job.source.kind,
               **estate.measure(jobs.build_connector(job), job.source.kind)}
        print(json.dumps(row), flush=True)
        rows.append(row)
    print(json.dumps({"total": estate.total(rows)}))
    return jobs.EXIT_OK if all(r["complete"] for r in rows) else jobs.EXIT_PARTIAL


def _discover(args: argparse.Namespace) -> int:
    """`sources discover`: prints counts, masked folder names and generated file
    names; never a path."""
    from .audit.keys import load_keyring
    from .connectors.base import SourceError
    from .jobs import jobs
    from .jobs.discover import discover, write_jobs

    known = [jobs.load_job(path) for path in args.job]
    template = jobs.load_job(args.template) if args.template else None
    keyring = load_keyring(os.getenv("PII_HMAC_KEYRING"))
    try:
        folders, symlinks = discover(args.parent, known, keyring.fingerprint)
    except SourceError as exc:
        print(json.dumps({"status": "failed", "error": exc.code}))
        return jobs.EXIT_PARTIAL
    by_state = {state: [f for f in folders if f.state == state]
                for state in ("covered", "partly", "unscanned")}

    def listed(items: list[Any]) -> list[dict[str, Any]]:
        return [{"id": f.id, "name": f.name} for f in items]

    result = {"status": "ok", "folders": len(folders), "skipped_symlinks": symlinks,
              "covered": len(by_state["covered"]), "partly_covered": listed(by_state["partly"]),
              "unscanned": listed(by_state["unscanned"])}
    if template is not None:
        created, existing = write_jobs(folders, template, args.out_dir)
        result.update(created=created, already_there=existing)
    print(json.dumps(result, indent=2))
    return jobs.EXIT_OK


def _vault_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """gap T26c. The caller is the operating-system user ("cli:<name>"). A detokenized
    value is printed once; nothing else prints a value or a token."""
    import getpass

    from .transform.vault import VaultError, build_vault

    vault = build_vault(load_settings())
    if vault is None:
        parser.exit(2, "The vault is off: set PII_VAULT_KEY_FILE, PII_VAULT_URL and "
                       "PII_VAULT_RETENTION_DAYS.\n")
    actor = f"cli:{getpass.getuser()}"
    try:
        if args.command == "detokenize":
            print(vault.detokenize(args.token, actor, args.reason))
        elif args.action == "sweep":
            print(json.dumps({"deleted": vault.sweep()}))
        elif args.action == "rotate-key":
            from .audit.keys import KeyConfigError, load_vault_key

            try:
                new_key = load_vault_key(args.new_key_file)
            except KeyConfigError as exc:
                parser.exit(2, f"Vault error: {exc.code}\n")
            rows, key_id = vault.rotate(new_key, actor, args.reason)
            print(json.dumps({"rotated": rows, "key_id": key_id}))
        else:
            from .policy.catalog import is_data_type

            if not is_data_type(args.entity):
                parser.exit(2, "Vault error: unknown_data_type\n")
            value = sys.stdin.read().rstrip("\n")  # never an argument: shell history
            print(json.dumps({"erased": vault.erase(args.entity, value, actor, args.reason)}))
    except VaultError as exc:
        parser.exit(2, f"Vault error: {exc.code}\n")
    finally:
        vault.close()
    return 0


def _export_reviews(args: argparse.Namespace, store_url: str,
                    parser: argparse.ArgumentParser) -> int:
    """gap T28d2: counts only; the file holds the values."""
    from .audit.keys import load_keyring
    from .jobs import jobs
    from .store.store import Store
    from .train.export_reviews import ExportError, export_reviews

    if not args.uploads and not args.job:
        parser.exit(2, "Name --uploads, --job, or both.\n")
    settings = load_settings()
    selected = [jobs.load_job(path) for path in args.job]
    storage = limits = None
    if args.uploads:
        from .store.storage import EncryptedStorage, load_key
        from .transform.preview import PreviewLimits

        if not settings.data_dir:
            parser.exit(2, "--uploads needs PII_DATA_DIR and PII_STORAGE_KEY_FILE.\n")
        storage = EncryptedStorage(settings.data_dir, load_key(settings.storage_key_file))
        limits = PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb)
    store = Store(store_url)
    try:
        summary = export_reviews(args.out, store=store, pipeline=_pipeline(),
                                 keyring=load_keyring(os.getenv("PII_HMAC_KEYRING")),
                                 settings=settings, storage=storage, limits=limits, jobs=selected)
    except ExportError as exc:
        parser.exit(2, f"Export error: {exc.code}\n")
    finally:
        store.close()
    print(json.dumps(summary, sort_keys=True))
    return 0


def _redact_folder(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """gap T45: counts only; exit 1 when a file was refused."""
    from .policy.engine import Policy, PolicyError, PolicyFile, check_run, load_policy
    from .transform.folder import FolderRedactionError, redact_folder

    try:
        check_run("file", args.jurisdiction)
    except PolicyError as exc:
        parser.exit(2, f"Redact error: {exc.code}\n")
    try:
        policy = load_policy(args.policy) if args.policy else Policy(PolicyFile(version=1))
    except PolicyError as exc:
        parser.exit(2, f"Policy error: {exc.code} {' '.join(exc.fields)}\n")
    try:
        summary = redact_folder(args.source, args.target, _pipeline(), load_settings(), policy,
                                args.jurisdiction, args.include, args.exclude)
    except FolderRedactionError as exc:
        parser.exit(2, f"Redact error: {exc.code}\n")
    print(json.dumps(summary, sort_keys=True))
    return 1 if summary["files_refused"] else 0


def _pipeline() -> Pipeline:
    settings = load_settings()
    return Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        verifier=build_verifier(settings),  # gap T28d
        adjudicator=build_adjudicator(settings),  # gap T49
        ocr_engine=build_ocr_engine(settings),
    )


def _job_runner(store: Any, pipeline: Any = None) -> Callable[..., Any]:
    """Build the pipeline, key ring and runner config once; return job -> outcome."""
    from .audit.keys import load_keyring
    from .jobs import jobs

    settings = load_settings()
    pipeline = pipeline or _pipeline()
    keyring = load_keyring(os.getenv("PII_HMAC_KEYRING"))
    config = jobs.RunnerConfig.from_env()
    return lambda job, only=None, started_by=None, delta=False: jobs.run_job(
        job, store=store, pipeline=pipeline, keyring=keyring, settings=settings, config=config,
        only=only, started_by=started_by, delta=delta)


def _ledger_start(store: Any, job: Any) -> Any:
    """gap T114: the run queued in the task ledger (needs PostgreSQL and PII_LEDGER_KEY_FILE)."""
    from .audit.keys import load_keyring, load_ledger_key
    from .jobs import jobs
    from .jobs.ledger import start_ledger_run

    store.require_ledger()  # before any key or model is loaded
    settings = load_settings()
    return start_ledger_run(job, store=store, pipeline=_pipeline(),
                            keyring=load_keyring(os.getenv("PII_HMAC_KEYRING")),
                            settings=settings, config=jobs.RunnerConfig.from_env(),
                            ledger_key=load_ledger_key(settings.ledger_key_file))


def _print_outcome(job: Any, outcome: Any) -> None:
    if outcome is None:
        print(json.dumps({"job": job.name, "status": "crashed"}), flush=True)
    elif not outcome.run_id:  # sap R18 (review N4): skipped, no run (source_revoked)
        print(json.dumps({"job": job.name, "status": outcome.status,
                          "code": outcome.summary.get("code")}), flush=True)
    else:
        print(json.dumps({"job": job.name, "run_id": outcome.run_id, "status": outcome.status,
                          "summary": outcome.summary}), flush=True)


def stop_handler(stop: threading.Event) -> Callable[..., None]:
    """Signal handler that sets `stop` from a helper thread. Handlers run in
    the main thread; if the signal lands while the main thread is inside
    stop.wait() holding the event's internal lock, calling stop.set() there
    would wait on that lock forever."""
    import threading

    return lambda *_: threading.Thread(target=stop.set, daemon=True).start()


def _start_watchers(watchers: dict[str, Any]) -> dict[str, Any]:
    """Start each job's change watch; return the ones that started. One that
    fails (a root that is gone, the OS's limit on watches) is reported and left
    out: its job keeps its full runs every interval_minutes, and every other job
    keeps its watch. The error's message can hold a path, so only its type is shown."""
    started = {}
    for name, watcher in watchers.items():
        try:
            watcher.start()
        except Exception as exc:
            print(json.dumps({"job": name, "watch": "not_started",
                              "error_type": type(exc).__name__}), file=sys.stderr)
            continue
        started[name] = watcher
    return started


def _ledger_starter(store: Any, pipeline: Any) -> Callable[..., Any]:
    """gap T129: job -> its full run queued in the task ledger, keys and settings loaded once."""
    from .audit.keys import load_keyring, load_ledger_key
    from .jobs import jobs
    from .jobs.ledger import start_ledger_run

    settings = load_settings()
    config = jobs.RunnerConfig.from_env()
    keyring = load_keyring(os.getenv("PII_HMAC_KEYRING"))
    ledger_key = load_ledger_key(settings.ledger_key_file)
    return lambda job, started_by=None: start_ledger_run(
        job, store=store, pipeline=pipeline, keyring=keyring, settings=settings, config=config,
        ledger_key=ledger_key, started_by=started_by)


def _serve(job_paths: list[str], store_url: str, ledger: bool = False) -> None:
    import signal
    import threading

    from .jobs import jobs
    from .jobs.alerts import build_sink
    from .jobs.scheduler import Scheduler, check_jobs
    from .store.store import Store

    loaded = [jobs.load_job(path) for path in job_paths]
    check_jobs(loaded)  # before loading the model or keys
    for job in loaded:  # fail at startup, not at the first run
        for alert in job.alerts:
            build_sink(alert)
    # Before the model loads: a job that asks for a watch this install cannot do
    # fails here (JobConfigError), not at its first change.
    from .jobs.jobs import FsSource
    from .jobs.watch import ChangeWatcher

    # The job schema allows `watch` on folder sources only (Job._watch_needs_folder).
    watchers = {job.name: ChangeWatcher(job.source.root) for job in loaded
                if job.watch and isinstance(job.source, FsSource)}
    queued = {job.name for job in loaded if ledger or job.ledger}  # gap T129, T130
    if queued:  # what a ledger run refuses fails here, before any key or model
        from .jobs.ledger import check_ledger_job

        for job in loaded:
            if job.name in queued:
                check_ledger_job(job)
    store = Store(store_url)
    try:
        if queued:
            store.require_ledger()
        pipeline = _pipeline()  # loaded once, for the full runs and the changes runs alike
        runner = _job_runner(store, pipeline)
        full = runner
        if queued:
            start = _ledger_starter(store, pipeline)

            def full(job: Any, started_by: str | None = None) -> Any:
                run = start if job.name in queued else runner
                return run(job, started_by=started_by)
        stop = threading.Event()
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, stop_handler(stop))
        watchers = _start_watchers(watchers)
        scheduler = Scheduler(loaded, store, full, on_outcome=_print_outcome,
                              watchers=watchers, run_changes=runner,
                              run_delta=lambda job: runner(job, delta=True),  # gap T117 S9c
                              stale_after_ms=int(jobs.RunnerConfig.from_env()
                                                 .stale_after_seconds * 1000))
        scheduler.serve(stop)
    finally:
        for watcher in watchers.values():
            watcher.stop()
        store.close()


if __name__ == "__main__":
    main()
