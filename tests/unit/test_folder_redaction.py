"""Redacted copies of a folder's files in a target directory (gap T45; engine plan R-POL-6,
R-API-1): the policy file's action per finding, the format's writer, a re-scan of every copy,
never in place, only counts printed. Invented values only."""

import json
import os
import secrets
import shutil
import stat
import sys
from pathlib import Path

import pytest

from pii_app.pipeline import Pipeline
from pii_app.policy.engine import Policy, PolicyFile, load_policy
from pii_app.settings import Settings
from pii_app.transform import folder
from pii_app.transform.folder import FolderRedactionError, redact_folder

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "extract"
SETTINGS = Settings(provider="none", ocr=False)
DEFAULT = Policy(PolicyFile(version=1))


def _policy(tmp_path, text: str):
    path = tmp_path / "policy.yaml"
    path.write_text(text)
    return load_policy(path)


@pytest.fixture
def share(tmp_path, monkeypatch):
    # The PDF and image writers read the settings themselves: the same ones as SETTINGS.
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    source = tmp_path / "share"
    (source / "hr" / "2026").mkdir(parents=True)
    (source / "notes.txt").write_text("Write to asha.rao@example.org or call +91 98765 43210.\n")
    (source / "hr" / "people.csv").write_text("name,email\nAsha,asha.rao@example.org\n")
    (source / "hr" / "2026" / "crm.json").write_bytes((FIXTURES / "crm.json").read_bytes())
    shutil.copy(FIXTURES / "letter.docx", source / "letter.docx")
    (source / "blob.bin").write_bytes(b"\x00asha.rao@example.org")  # not a supported type
    (source / "config.yaml").write_text("owner: asha.rao@example.org\n")  # no writer: not copied
    os.symlink(source / "notes.txt", source / "link.txt")  # never followed
    return source


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# gap T45
def test_every_file_is_copied_redacted_and_the_source_is_untouched(share, tmp_path):
    before = _tree(share)
    target = tmp_path / "out"
    policy = _policy(tmp_path, "version: 1\nrules:\n  - match: { label: PHONE }\n    action: allow\n")
    summary = redact_folder(share, target, Pipeline(), SETTINGS, policy)
    assert _tree(share) == before  # never written
    written = _tree(target)
    assert set(written) == {"notes.txt", "hr/people.csv", "hr/2026/crm.json", "letter.docx"}
    assert summary["files_written"] == 4 and summary["files_refused"] == {}
    assert summary["files_without_writer"] == 1
    assert summary["files_skipped"] == {"skipped_symlink": 1, "skipped_unsupported": 1,
                                        "skipped_unreadable_dir": 0}
    assert summary["findings_allowed"] >= 1 and summary["findings_transformed"]["EMAIL"] >= 2
    assert written["notes.txt"] == b"Write to [EMAIL ADDRESS] or call +91 98765 43210.\n"
    assert b"asha.rao" not in written["hr/people.csv"]
    for path in target.rglob("*"):
        if path.is_file():
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.stat().st_mode) == 0o700


# gap T45: the policy's actions per data type, for source type file.
def test_policy_actions_and_jurisdiction(share, tmp_path):
    policy = _policy(tmp_path, """version: 1
rules:
  - match: { label: EMAIL, jurisdiction: GDPR }
    action: mask
    params: { keep_last: 4 }
  - match: { label: EMAIL, source_type: sql }
    action: allow
""")
    redact_folder(share, tmp_path / "gdpr", Pipeline(), SETTINGS, policy, "GDPR",
                  include=["notes.txt"])
    masked = _tree(tmp_path / "gdpr")["notes.txt"]
    assert b"asha" not in masked and b"*" in masked and b"e.org or call" in masked
    redact_folder(share, tmp_path / "other", Pipeline(), SETTINGS, policy, include=["notes.txt"])
    assert b"[EMAIL ADDRESS]" in _tree(tmp_path / "other")["notes.txt"]  # the default


@pytest.mark.parametrize("where, code", [
    (lambda share, tmp: share / "out", "target_overlaps_source"),
    (lambda share, tmp: share, "target_overlaps_source"),
    (lambda share, tmp: share / "hr", "target_overlaps_source"),
    (lambda share, tmp: tmp, "target_overlaps_source"),  # holds the source
    (lambda share, tmp: share / "notes.txt", "target_overlaps_source"),
])
def test_the_target_never_overlaps_the_source(share, tmp_path, where, code):
    with pytest.raises(FolderRedactionError) as error:
        redact_folder(share, where(share, tmp_path), Pipeline(), SETTINGS, DEFAULT)
    assert error.value.code == code


def test_the_target_must_be_new_or_empty(share, tmp_path):
    full = tmp_path / "full"
    full.mkdir()
    (full / "old.txt").write_text("x")
    with pytest.raises(FolderRedactionError, match="target_not_empty"):
        redact_folder(share, full, Pipeline(), SETTINGS, DEFAULT)
    (tmp_path / "file").write_text("x")
    with pytest.raises(FolderRedactionError, match="target_not_a_directory"):
        redact_folder(share, tmp_path / "file", Pipeline(), SETTINGS, DEFAULT)
    with pytest.raises(FolderRedactionError, match="source_root_missing"):
        redact_folder(tmp_path / "nope", tmp_path / "out", Pipeline(), SETTINGS, DEFAULT)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert redact_folder(share, empty, Pipeline(), SETTINGS, DEFAULT)["files_written"] == 4


# gap T45: keys are checked against what the policy can reach, before any file is read.
def test_keyed_and_vault_actions_need_their_keys(share, tmp_path, monkeypatch):
    monkeypatch.setattr(folder.FsConnector, "list_assets",
                        lambda self: pytest.fail("a file was read"))
    hashed = _policy(tmp_path, "version: 1\nrules:\n  - match: { label: EMAIL }\n    action: hash\n")
    with pytest.raises(FolderRedactionError, match="pseudonym_key_not_configured"):
        redact_folder(share, tmp_path / "a", Pipeline(), SETTINGS, hashed)
    tokens = _policy(tmp_path, "version: 1\ndefault_action: tokenize\n")
    with pytest.raises(FolderRedactionError, match="vault_not_configured"):
        redact_folder(share, tmp_path / "b", Pipeline(), SETTINGS, tokens)
    # A rule for SQL only is not reachable for files.
    sql_only = _policy(tmp_path, "version: 1\nrules:\n  - match: { source_type: sql }\n"
                                 "    action: hash\n")
    monkeypatch.undo()
    assert redact_folder(share, tmp_path / "c", Pipeline(), SETTINGS, sql_only)["files_written"] == 4
    assert not (tmp_path / "a").exists()  # refused before the target was made


def _key(path: Path) -> str:
    path.write_text(secrets.token_hex(32))
    path.chmod(0o600)
    return str(path)


# gap T45 with gap T26a and T26c: hash and tokenize through the policy.
def test_hash_and_tokenize(share, tmp_path):
    from pii_app.transform.vault import build_vault

    settings = Settings(provider="none", ocr=False, pseudonym_key_file=_key(tmp_path / "p.key"),
                        vault_key_file=_key(tmp_path / "v.key"),
                        vault_url=f"sqlite:///{tmp_path / 'vault.db'}", vault_retention_days=30)
    policy = _policy(tmp_path, """version: 1
rules:
  - match: { label: EMAIL }
    action: tokenize
  - match: { label: PHONE }
    action: hash
""")
    summary = redact_folder(share, tmp_path / "out", Pipeline(), settings, policy,
                            include=["notes.txt", "hr/people.csv"])
    assert summary["files_written"] == 2, summary
    notes = _tree(tmp_path / "out")["notes.txt"].decode()
    assert "asha.rao" not in notes and "98765" not in notes
    token = notes.split("[EMAIL ADDRESS ")[1].split("]")[0]
    vault = build_vault(settings)
    try:
        assert vault.detokenize(token, "alex", "test") == "asha.rao@example.org"
    finally:
        vault.close()
    assert f"{token}]" in _tree(tmp_path / "out")["hr/people.csv"].decode()  # one per value


# gap T45: a file that fails a step is not written; the others are.
def test_refused_files_are_not_written(share, tmp_path, monkeypatch):
    (share / "broken.docx").write_bytes(b"not a zip")
    summary = redact_folder(share, tmp_path / "out", Pipeline(), SETTINGS, DEFAULT)
    assert summary["files_refused"] == {"invalid_docx": 1}
    assert "broken.docx" not in _tree(tmp_path / "out")

    from pii_app.transform.redact import Redacted

    # A writer that leaves the value: the re-scan refuses the copy.
    monkeypatch.setitem(folder.WRITERS, ".txt", lambda data, spans: Redacted(
        data, len(spans), placed=[(s.locus, s.start, s.end, s.style) for s in spans]))
    summary = redact_folder(share, tmp_path / "out2", Pipeline(), SETTINGS, DEFAULT,
                            include=["notes.txt"])
    assert summary["files_refused"] == {"residual_detection": 1}
    assert not (tmp_path / "out2" / "notes.txt").exists()


def test_a_text_pdf_becomes_pictures_with_boxes(tmp_path, monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    from test_redact_pdf import build, text_stream

    source = tmp_path / "src"
    source.mkdir()
    (source / "letter.pdf").write_bytes(build([text_stream(["Email asha.rao@example.org"])]))
    shutil.copy(FIXTURES / "two-page.pdf", source / "scanned.pdf")  # a page needs OCR
    summary = redact_folder(source, tmp_path / "out", Pipeline(), SETTINGS, DEFAULT)
    assert summary["files_written"] == 1 and summary["files_boxed"] == 1, summary
    assert summary["files_refused"] == {"file_not_fully_scanned": 1}
    copy = (tmp_path / "out" / "letter.pdf").read_bytes()
    assert copy.startswith(b"%PDF") and b"asha" not in copy


# web W110: a HEIC photo's copy in the target is a JPEG, named for it, its values boxed
def test_a_heic_photo_is_copied_as_a_jpeg(tmp_path, monkeypatch):
    pytest.importorskip("pi_heif")
    if shutil.which("tesseract") is None:
        pytest.skip("the Tesseract binary is not installed")
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "on")
    from pii_app.extract.core import extract

    source = tmp_path / "src"
    source.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "photo.heic", source / "IMG_1.heic")
    summary = redact_folder(source, tmp_path / "out", Pipeline(),
                            Settings(provider="none", ocr=True), DEFAULT)
    assert summary["files_written"] == 1 and summary["files_boxed"] == 1, summary
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["IMG_1.jpg"]
    copy = (tmp_path / "out" / "IMG_1.jpg").read_bytes()
    text = " ".join(s.text for s in extract(copy, "IMG_1.jpg", ocr=True).segments)
    assert copy[:3] == b"\xff\xd8\xff" and "555-123-4567" not in text


# gap T45 (R-API-1): the command prints counts only, never names, paths or values.
def test_the_command(share, tmp_path, monkeypatch, capsys):
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    (share / "broken.docx").write_bytes(b"not a zip")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "redact", "--source", str(share),
                                      "--target", str(tmp_path / "out")])
    with pytest.raises(SystemExit) as done:
        cli.main()
    printed = capsys.readouterr().out
    assert done.value.code == 1  # a file was refused
    summary = json.loads(printed)
    assert summary["files_written"] == 4 and summary["files_refused"] == {"invalid_docx": 1}
    for secret in ("asha", "notes", "people", "broken", "share", str(tmp_path)):
        assert secret not in printed
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "redact", "--source", str(share),
                                      "--target", str(tmp_path / "out")])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "Redact error: target_not_empty" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "redact", "--source", str(share),
                                      "--target", str(tmp_path / "x"), "--jurisdiction", "eu"])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "jurisdiction_invalid" in capsys.readouterr().err


# Regression (/review of PR #8): on a case-insensitive filesystem a target named with other
# case (SRC/out for src) passed the path check and was written inside the source.
def test_a_target_inside_the_source_under_another_case_is_refused(share, tmp_path):
    other = share.parent / share.name.upper()
    if not other.exists():
        pytest.skip("case-sensitive filesystem")
    before = _tree(share)
    with pytest.raises(FolderRedactionError, match="target_overlaps_source"):
        redact_folder(share, other / "out", Pipeline(), SETTINGS, DEFAULT)
    assert _tree(share) == before


# Regression (/review of PR #8): an existing target others can write to could have a
# subfolder swapped for a link while the copies are written.
def test_an_existing_target_must_be_private(share, tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    with pytest.raises(FolderRedactionError, match="target_not_private"):
        redact_folder(share, shared, Pipeline(), SETTINGS, DEFAULT)


def test_copies_are_never_written_through_a_link(tmp_path):
    root, elsewhere = tmp_path / "out", tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    os.symlink(elsewhere, root / "hr")
    with pytest.raises(FolderRedactionError, match="target_path_not_a_folder"):
        folder._write(root, "hr/people.csv", b"x")
    assert list(elsewhere.iterdir()) == []


# Regression (/review of PR #8): a writer that left a value and reported no position had
# its copy written; a value the policy redacts, outside every mask, now refuses the copy.
def test_a_value_left_where_no_mask_was_reported_is_refused(share, tmp_path, monkeypatch):
    from pii_app.transform.redact import Redacted

    monkeypatch.setitem(folder.WRITERS, ".txt", lambda data, spans: Redacted(data, len(spans),
                                                                            placed=[]))
    summary = redact_folder(share, tmp_path / "out", Pipeline(), SETTINGS, DEFAULT,
                            include=["notes.txt"])
    assert summary["files_refused"] == {"approved_value_left": 1}
    assert not (tmp_path / "out" / "notes.txt").exists()
    # A value the policy allows may stay.
    allow = _policy(tmp_path, "version: 1\ndefault_action: allow\n")
    assert redact_folder(share, tmp_path / "out2", Pipeline(), SETTINGS, allow,
                         include=["notes.txt"])["files_written"] == 1


def _vault_settings(tmp_path):
    return Settings(provider="none", ocr=False, vault_key_file=_key(tmp_path / "v.key"),
                    vault_url=f"sqlite:///{tmp_path / 'vault.db'}", vault_retention_days=30)


def _vault_rows(settings) -> int:
    import sqlalchemy as sa

    from pii_app.transform.vault import build_vault, tokens

    vault = build_vault(settings)
    try:
        with vault.engine.connect() as conn:
            return conn.execute(sa.select(sa.func.count()).select_from(tokens)).scalar()
    finally:
        vault.close()


TOKENIZE = "version: 1\ndefault_action: tokenize\n"


# Regression (gap T45, gap T26c; /review of PR #8, TODOS: folder tokenize): a file refused
# after its tokens were chosen left vault rows no copy refers to; now it leaves none.
def test_a_refused_file_leaves_nothing_in_the_vault(share, tmp_path, monkeypatch):
    from pii_app.transform.redact import Redacted

    settings = _vault_settings(tmp_path)
    with monkeypatch.context() as patch:
        patch.setitem(folder.WRITERS, ".txt", lambda data, spans: Redacted(data, len(spans),
                                                                          placed=[]))
        summary = redact_folder(share, tmp_path / "out", Pipeline(), settings,
                                _policy(tmp_path, TOKENIZE), include=["notes.txt"])
    assert summary["files_refused"] == {"approved_value_left": 1}
    assert _vault_rows(settings) == 0
    summary = redact_folder(share, tmp_path / "out2", Pipeline(), settings,
                            _policy(tmp_path, TOKENIZE), include=["notes.txt"])
    assert summary["files_written"] == 1 and _vault_rows(settings) == 2  # email and phone


# Same regression: when the vault no longer agrees with a copy's tokens, the file is redone
# once (/review of PR #10: another run may have saved a value first); refused twice, no copy
# is written and the file is counted as refused.
def test_a_copy_whose_tokens_the_vault_refuses_is_not_written(share, tmp_path, monkeypatch):
    from pii_app.transform.vault import TokenBatch, VaultError

    real, refusals = TokenBatch.commit, []

    def commit(self, origin):
        if refusals:
            raise VaultError(refusals.pop(0))
        return real(self, origin)

    settings = _vault_settings(tmp_path)
    monkeypatch.setattr(TokenBatch, "commit", commit)
    refusals[:] = ["vault_token_conflict"] * 4
    summary = redact_folder(share, tmp_path / "out", Pipeline(), settings,
                            _policy(tmp_path, TOKENIZE), include=["notes.txt", "hr/people.csv"])
    assert summary["files_refused"] == {"vault_token_conflict": 2} and not refusals
    assert summary["files_written"] == 0 and _tree(tmp_path / "out") == {}
    assert _vault_rows(settings) == 0
    refusals[:] = ["vault_token_conflict"]  # refused once: redone, written
    summary = redact_folder(share, tmp_path / "out2", Pipeline(), settings,
                            _policy(tmp_path, TOKENIZE), include=["notes.txt"])
    assert summary["files_written"] == 1 and _vault_rows(settings) == 2
    refusals[:] = ["vault_value_erased"] * 2  # an erasure meanwhile: never redone
    summary = redact_folder(share, tmp_path / "out3", Pipeline(), settings,
                            _policy(tmp_path, TOKENIZE), include=["notes.txt"])
    assert summary["files_refused"] == {"vault_value_erased": 1} and len(refusals) == 1


# /review of PR #10: a write that fails partway (a full disk) leaves no part of a copy.
def test_a_write_that_fails_partway_leaves_nothing(tmp_path, monkeypatch):
    class Full:
        def __init__(self, handle, mode):
            os.close(handle)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write(self, data):
            raise OSError(28, "No space left on device")

    root = tmp_path / "out"
    root.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(os, "fdopen", Full)
        with pytest.raises(OSError):
            folder._write(root, "hr/notes.txt", b"copy")
    assert _tree(root) == {}


# /review of PR #10: tokens are saved before the copy is written, so an interrupted write can
# leave rows that expire but never a copy whose tokens were never saved; and a file with no
# token does not need the vault at all.
def test_tokens_are_saved_before_the_copy_and_only_when_there_are_some(share, tmp_path,
                                                                        monkeypatch):
    from pii_app.transform.vault import Vault, VaultError

    settings = _vault_settings(tmp_path)
    real_write, rows_at_write = folder._write, []

    def write(root, relative, data):
        rows_at_write.append(_vault_rows(settings))
        raise KeyboardInterrupt  # killed between the commit and the copy

    monkeypatch.setattr(folder, "_write", write)
    with pytest.raises(KeyboardInterrupt):
        redact_folder(share, tmp_path / "out", Pipeline(), settings,
                      _policy(tmp_path, TOKENIZE), include=["notes.txt"])
    assert rows_at_write == [2] and _tree(tmp_path / "out") == {}

    def down(self, conn):
        raise VaultError("vault_unavailable")

    monkeypatch.setattr(folder, "_write", real_write)
    monkeypatch.setattr(Vault, "_check_key", down)
    (share / "clean.txt").write_text("Nothing personal in here.\n")
    summary = redact_folder(share, tmp_path / "out2", Pipeline(), settings,
                            _policy(tmp_path, TOKENIZE), include=["clean.txt", "notes.txt"])
    assert summary["files_written"] == 1  # the vault is down: only the file with no token
    assert summary["files_refused"] == {"vault_unavailable": 1}


def _email(*attachments: tuple[str, bytes]) -> bytes:
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "sender@example.org"
    message["Subject"] = "Files"
    message.set_content("See the files.\n")
    for name, payload in attachments:
        message.add_attachment(payload, maintype="application", subtype="octet-stream",
                               filename=name)
    return message.as_bytes()


# ui eng D15 (/review of PR #8): only an attachment the email writer leaves out may go
# unscanned; one it would copy (it has a writer) makes the file not fully scanned.
def test_which_unscanned_parts_a_writer_leaves_out():
    from pii_app.transform.redact import unscanned_kept

    data = _email(("notes.txt", b"hello\n"), ("archive.zip", b"PK"), ("scan.pdf", b"%PDF"))
    assert not unscanned_kept(".eml", data, [])
    assert not unscanned_kept(".eml", data, ["eml/attachment/2", "eml/attachment/3/pdf/page/1"])
    assert unscanned_kept(".eml", data, ["eml/attachment/1"])
    assert unscanned_kept(".eml", data, ["eml/body/1"])
    assert unscanned_kept(".pdf", b"%PDF", ["pdf/page/2"])


# Regression (/review of PR #8): folder redaction never looked at what extraction skipped,
# so an attachment that failed extraction but has a writer was copied unscanned.
def test_an_unscanned_attachment_the_writer_would_copy_is_refused(tmp_path, monkeypatch):
    import pii_app.extract.core as core
    from pii_app.schema import ScanError

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    real = core.extract

    def failing(data, filename, **kwargs):
        if filename == "attachment.txt":
            raise ScanError("document_parse_failed")
        return real(data, filename, **kwargs)

    monkeypatch.setattr(core, "extract", failing)
    source = tmp_path / "mail"
    source.mkdir()
    (source / "a.eml").write_bytes(_email(("notes.txt", b"asha.rao@example.org\n")))
    (source / "b.eml").write_bytes(_email(("archive.zip", b"PK")))  # dropped: still redacted
    summary = redact_folder(source, tmp_path / "out", Pipeline(), SETTINGS, DEFAULT)
    assert summary["files_refused"] == {"file_not_fully_scanned": 1}
    assert set(_tree(tmp_path / "out")) == {"b.eml"}


# Regression (/review of PR #8): copies keep their relative path, and names were never
# scanned, so a file or folder named after a value kept it in the "redacted" copy.
def test_a_file_whose_path_holds_a_value_is_not_copied(tmp_path, monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    source = tmp_path / "share"
    (source / "asha.rao@example.org").mkdir(parents=True)
    (source / "asha.rao@example.org" / "notes.txt").write_text("nothing here\n")
    (source / "call 98765 43210.txt").write_text("nothing here\n")
    (source / "plain.txt").write_text("Write to sam.lee@example.net\n")
    allow_phone = _policy(tmp_path, "version: 1\nrules:\n  - match: { label: PHONE }\n"
                                    "    action: allow\n")
    summary = redact_folder(source, tmp_path / "out", Pipeline(), SETTINGS, allow_phone)
    assert summary["files_refused"] == {"path_holds_value": 1}
    assert set(_tree(tmp_path / "out")) == {"call 98765 43210.txt", "plain.txt"}  # allowed
