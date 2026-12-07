import ipaddress
import os
import re
from dataclasses import dataclass
from typing import Any

# gap T29: GLiNER2 PII is the only model; "none" is rules-only, an explicit choice.
PROVIDERS = {"gliner2", "none"}
OCR_ENGINES = {"tesseract", "paddle"}


@dataclass(frozen=True)
class Settings:
    provider: str = "gliner2"  # gap T22: the default model
    model_path: str | None = None
    model_revision: str | None = None
    # Checksum manifest of the model directory (model_manifest.py). Unset: the
    # directory is not checked.
    model_manifest: str | None = None
    # gap T23: GLiNER2 label configuration (model_labels.py). Unset: the built-in labels.
    gliner2_labels_path: str | None = None
    # gap T28c: a LoRA adapter directory from `privacy-scan train`. Unset: the stock model.
    model_adapter_path: str | None = None
    # gap T28d: the local verifier for review-band model findings; needs a model.
    verifier_path: str | None = None
    # gap T52c: checksum manifests of the adapter and the verifier directories. With
    # model_manifest set, an adapter or verifier in use must have its own.
    model_adapter_manifest: str | None = None
    verifier_manifest: str | None = None
    device: str = "auto"  # gap T51e: auto | cpu | cuda
    # gap T49 (engine plan R-DET-10): an external adjudicator for review-band findings.
    # Off by default; when on, only endpoints in the allowlist (exact match) may be called.
    external_adjudicator: bool = False
    external_adjudicator_allowlist: tuple[str, ...] = ()
    ocr: bool = True
    force_pdf_ocr: bool = False
    ocr_lang: str = "eng"  # Tesseract only
    ocr_engine: str = "tesseract"
    # PaddleOCR (PII_OCR_ENGINE=paddle): directory holding one subdirectory per
    # model below. Chosen by bench/ocr: best English + Hindi accuracy measured.
    ocr_model_path: str | None = None
    ocr_det_model: str = "PP-OCRv5_server_det"
    ocr_rec_model: str = "devanagari_PP-OCRv5_mobile_rec"
    dictionary_path: str | None = None
    # Upload scans (UI): encrypted storage root, master key file, and how long
    # originals and redacted outputs are kept before deletion.
    data_dir: str | None = None
    storage_key_file: str | None = None
    # gap T26a: key of the hash and pseudonymize redaction styles; unset: they are refused.
    pseudonym_key_file: str | None = None
    # gap T26c: the tokenize vault. All three or none (load_settings checks).
    vault_key_file: str | None = None
    vault_url: str | None = None
    vault_retention_days: int | None = None
    retention_days: int = 7
    # web W17 (PRD S6): a scan paused longer than this is stopped, with a notice
    pause_limit_days: int = 7
    # gap T59: the folders the web UI's folder picker may show (and folder sources read);
    # empty: any folder the server process can read.
    scan_roots: tuple[str, ...] = ()
    # web W24: the key of credentials saved in the web UI (unset: sources that need one cannot
    # be saved or run), and the hosts a saved source may name (empty: any host).
    source_key_file: str | None = None
    ledger_key_file: str | None = None  # gap T114: PII_LEDGER_KEY_FILE
    source_hosts: tuple[str, ...] = ()
    # web W43b: what a saved source may name instead of a pasted secret: environment variables
    # with this prefix, and files in this folder. Unset: no references.
    secret_ref_prefix: str | None = None
    secret_ref_dir: str | None = None
    # web W121: the policy file whose verdict tags a confirmed data element (policy/engine.py);
    # unset: no tags. Tags drive nothing else.
    policy_path: str | None = None
    # Worker limits for one file's extraction, run in a child process.
    file_timeout_seconds: int = 300
    file_memory_mb: int = 2048

    @property
    def model_enabled(self) -> bool:
        return self.provider != "none"


def _required(name: str, provider: str) -> str:
    value = os.getenv(name) or None
    if not value:
        raise ValueError(
            f"{name} must point to the locally downloaded model directory "
            f"when PII_NER_PROVIDER={provider!r}"
        )
    return value


DEVICES = ("auto", "cpu", "cuda")


def _device() -> str:
    """gap T51e (engine plan R-NFR-1): auto (default) uses a CUDA GPU when torch sees one,
    else the CPU; cpu forces the CPU; cuda requires a GPU (providers.resolve_device)."""
    device = os.getenv("PII_DEVICE", "auto").strip().lower()
    if device not in DEVICES:
        raise ValueError(f"unknown PII_DEVICE {device!r}; expected one of {list(DEVICES)}")
    return device


def secret_ref_prefix(raw: str) -> str | None:
    """web W43b: PII_SECRET_REF_PREFIX, the start of every environment variable a saved
    source may name for a secret (SCANNER_SECRET_). Never PII_: the server's own settings
    and key paths would then be within reach of anyone who can add a source."""
    prefix = raw.strip()
    if not prefix:
        return None
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,31}_", prefix) or prefix.startswith("PII_"):
        raise ValueError("PII_SECRET_REF_PREFIX must be upper case, end in _, and not start with PII_")
    return prefix


def source_hosts(raw: str) -> tuple[str, ...]:
    """web W24 (/cso of W24): PII_SOURCE_HOSTS, comma-separated. Each entry is an IP range
    (an address or CIDR: 10.0.4.0/24, 10.0.4.7, fd00::/8), kept normalized, or a host name
    pattern (db.internal, *.corp.example). A wildcard that looks like an IP (10.0.4.*) is
    refused: as a name pattern it would also match a name such as 10.0.4.x.example, which
    resolves wherever its owner says."""
    entries = []
    for entry in (part.strip().lower() for part in raw.split(",")):
        if not entry:
            continue
        try:
            entries.append(str(ipaddress.ip_network(entry, strict=False)))
            continue
        except ValueError:
            pass
        if re.fullmatch(r"[0-9.*:/\[\]]+", entry) and re.search(r"[0-9]", entry):
            raise ValueError(f"PII_SOURCE_HOSTS: write IP ranges as CIDR (10.0.4.0/24), not {entry}")
        if not re.fullmatch(r"[a-z0-9*][a-z0-9*.-]*", entry):
            raise ValueError("PII_SOURCE_HOSTS: an entry is neither an IP range nor a host name pattern")
        entries.append(entry)
    return tuple(entries)


def load_settings() -> Settings:
    provider = os.getenv("PII_NER_PROVIDER", "gliner2").strip().lower()

    if provider not in PROVIDERS:
        raise ValueError(
            f"unknown PII_NER_PROVIDER {provider!r}; expected one of {sorted(PROVIDERS)}"
        )

    model_path = model_manifest = None
    model_revision = os.getenv("PII_MODEL_REVISION") or None

    if provider != "none":
        model_path = _required("PII_MODEL_PATH", provider)
        model_manifest = os.getenv("PII_MODEL_MANIFEST") or None
    if model_manifest:  # gap T52c: the revision the manifest records is the scan's
        from .detectors.model_manifest import manifest_revision

        pinned = manifest_revision(model_manifest)
        if model_revision and pinned and model_revision != pinned:
            raise ValueError("PII_MODEL_REVISION differs from the revision in PII_MODEL_MANIFEST")
        model_revision = model_revision or pinned

    ocr_engine = os.getenv("PII_OCR_ENGINE", "tesseract").strip().lower()
    if ocr_engine not in OCR_ENGINES:
        raise ValueError(
            f"unknown PII_OCR_ENGINE {ocr_engine!r}; expected one of {sorted(OCR_ENGINES)}"
        )
    ocr_model_path = os.getenv("PII_OCR_MODEL_PATH") or None
    if ocr_engine == "paddle" and not ocr_model_path:
        raise ValueError(
            "PII_OCR_MODEL_PATH must point to the locally downloaded OCR model "
            "directory when PII_OCR_ENGINE='paddle'"
        )

    retention = os.getenv("PII_RETENTION_DAYS", "7").strip()
    if not retention.isdigit() or int(retention) < 1:
        raise ValueError("PII_RETENTION_DAYS must be a whole number of days, at least 1")
    pause_limit = os.getenv("PII_PAUSE_LIMIT_DAYS", "7").strip()
    if not pause_limit.isdigit() or int(pause_limit) < 1:
        raise ValueError("PII_PAUSE_LIMIT_DAYS must be a whole number of days, at least 1")

    # gap T26c: the vault is on only with its key, its database and a retention period.
    vault = {name: os.getenv(name, "").strip() or None
             for name in ("PII_VAULT_KEY_FILE", "PII_VAULT_URL", "PII_VAULT_RETENTION_DAYS")}
    if any(vault.values()) and not all(vault.values()):
        raise ValueError("PII_VAULT_KEY_FILE, PII_VAULT_URL and PII_VAULT_RETENTION_DAYS "
                         "are set together or not at all")
    days = vault["PII_VAULT_RETENTION_DAYS"]
    if days is not None and (not days.isdigit() or int(days) < 1):
        raise ValueError("PII_VAULT_RETENTION_DAYS must be a whole number of days, at least 1")

    # gap T49: the external adjudicator is an explicit choice, never on unasked.
    adjudicator = os.getenv("PII_EXTERNAL_ADJUDICATOR", "off").strip().lower()
    if adjudicator not in ("on", "off"):
        raise ValueError("PII_EXTERNAL_ADJUDICATOR must be on or off")
    allowlist = tuple(item for item in
                      os.getenv("PII_EXTERNAL_ADJUDICATOR_ALLOWLIST", "").replace(",", " ").split()
                      if item)
    if adjudicator == "on" and not allowlist:
        raise ValueError("PII_EXTERNAL_ADJUDICATOR=on needs PII_EXTERNAL_ADJUDICATOR_ALLOWLIST: "
                         "an adjudicator may call only the endpoints listed there")

    limits: dict[str, Any] = {}
    for env, field, default in (("PII_FILE_TIMEOUT_SECONDS", "file_timeout_seconds", "300"),
                                ("PII_FILE_MEMORY_MB", "file_memory_mb", "2048")):
        raw = os.getenv(env, default).strip()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{env} must be a whole number, at least 1")
        limits[field] = int(raw)

    roots = tuple(os.path.normpath(root) for root in
                  os.getenv("PII_SCAN_ROOTS", "").split(os.pathsep) if root.strip())
    if any(not os.path.isabs(root) for root in roots):
        raise ValueError("PII_SCAN_ROOTS must list absolute paths")
    hosts = source_hosts(os.getenv("PII_SOURCE_HOSTS", ""))
    ref_dir = os.getenv("PII_SECRET_REF_DIR", "").strip() or None
    if ref_dir is not None and not (os.path.isabs(ref_dir) and os.path.isdir(ref_dir)):
        raise ValueError("PII_SECRET_REF_DIR must be an existing folder, named by its absolute path")

    return Settings(
        provider=provider,
        model_path=model_path,
        model_revision=model_revision,
        model_manifest=model_manifest,
        gliner2_labels_path=os.getenv("PII_GLINER2_LABELS_PATH") or None,
        model_adapter_path=os.getenv("PII_MODEL_ADAPTER_PATH") or None,
        verifier_path=os.getenv("PII_VERIFIER_PATH") or None,
        model_adapter_manifest=os.getenv("PII_MODEL_ADAPTER_MANIFEST") or None,
        verifier_manifest=os.getenv("PII_VERIFIER_MANIFEST") or None,
        device=_device(),
        external_adjudicator=adjudicator == "on",
        external_adjudicator_allowlist=allowlist,
        ocr=os.getenv("PII_OCR", "on") == "on",
        force_pdf_ocr=os.getenv("PII_FORCE_PDF_OCR", "off") == "on",
        ocr_lang=os.getenv("PII_OCR_LANG", "eng"),
        ocr_engine=ocr_engine,
        ocr_model_path=ocr_model_path,
        dictionary_path=os.getenv("PII_DICTIONARY_PATH") or None,
        data_dir=os.getenv("PII_DATA_DIR") or None,
        storage_key_file=os.getenv("PII_STORAGE_KEY_FILE") or None,
        pseudonym_key_file=os.getenv("PII_PSEUDONYM_KEY_FILE") or None,
        vault_key_file=vault["PII_VAULT_KEY_FILE"],
        vault_url=vault["PII_VAULT_URL"],
        vault_retention_days=int(days) if days else None,
        retention_days=int(retention),
        pause_limit_days=int(pause_limit),
        scan_roots=roots,
        source_key_file=os.getenv("PII_SOURCE_KEY_FILE") or None,
        ledger_key_file=os.getenv("PII_LEDGER_KEY_FILE") or None,
        source_hosts=hosts,
        secret_ref_prefix=secret_ref_prefix(os.getenv("PII_SECRET_REF_PREFIX", "")),
        secret_ref_dir=os.path.realpath(ref_dir) if ref_dir else None,
        policy_path=os.getenv("PII_POLICY_PATH") or None,
        **limits,
    )
