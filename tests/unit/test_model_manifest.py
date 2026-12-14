"""Model checksum manifest: a model directory that differs from its manifest is
never loaded. The "model" here is a few invented files; no model is loaded."""

import json

import pytest

from pii_app import cli, providers
from pii_app.detectors.model_manifest import differences, load_manifest, verify, write_manifest
from pii_app.schema import ScanError
from pii_app.settings import load_settings


@pytest.fixture(autouse=True)
def _cpu(monkeypatch):
    # The detector is replaced; PII_DEVICE=auto would import torch only to look for a GPU.
    monkeypatch.setenv("PII_DEVICE", "cpu")


@pytest.fixture
def model(tmp_path):
    directory = tmp_path / "model"
    (directory / "tokenizer").mkdir(parents=True)
    (directory / "weights.bin").write_bytes(b"\x00\x01" * 1000)
    (directory / "config.json").write_text('{"labels": 8}')
    (directory / "tokenizer" / "vocab.txt").write_text("a\nb\n")
    manifest = tmp_path / "manifest.json"
    assert write_manifest(directory, manifest) == 3
    return directory, manifest


def ops(capsys, *argv):
    with pytest.raises(SystemExit) as exit_info:
        cli.ops_main(list(argv))
    captured = capsys.readouterr()
    return exit_info.value.code, captured.out, captured.err


def test_an_unchanged_model_directory_verifies(model):
    directory, manifest = model
    assert set(load_manifest(manifest)) == {"weights.bin", "config.json", "tokenizer/vocab.txt"}
    verify(directory, manifest)
    assert differences(directory, manifest) == {"changed": [], "missing": [], "added": []}


@pytest.mark.parametrize("change, kind, name", [
    (lambda d: (d / "weights.bin").write_bytes(b"\x00\x02" * 1000), "changed", "weights.bin"),
    (lambda d: (d / "tokenizer" / "vocab.txt").unlink(), "missing", "tokenizer/vocab.txt"),
    (lambda d: (d / "extra.py").write_text("x = 1"), "added", "extra.py"),
])
def test_a_changed_missing_or_added_file_fails(model, change, kind, name):
    directory, manifest = model
    change(directory)
    assert differences(directory, manifest)[kind] == [name]
    with pytest.raises(ScanError) as error:
        verify(directory, manifest)
    assert error.value.code == "model_files_differ_from_manifest"


@pytest.mark.parametrize("content, code", [
    (None, "model_manifest_unavailable"),
    ("not json", "model_manifest_invalid"),
    (json.dumps({"algorithm": "md5", "files": {"a": "0" * 64}}), "model_manifest_invalid"),
    (json.dumps({"algorithm": "sha256", "files": {}}), "model_manifest_invalid"),
    (json.dumps({"algorithm": "sha256", "files": {"a": "short"}}), "model_manifest_invalid"),
    (json.dumps(["sha256"]), "model_manifest_invalid"),
])
def test_an_unusable_manifest_fails_explicitly_and_never_passes(model, tmp_path, content, code):
    directory, _ = model
    manifest = tmp_path / "other.json"
    if content is not None:
        manifest.write_text(content)
    with pytest.raises(ScanError) as error:
        verify(directory, manifest)
    assert error.value.code == code


def test_a_missing_or_empty_model_directory_fails(tmp_path, model):
    _, manifest = model
    (tmp_path / "empty").mkdir()
    for directory, code in ((tmp_path / "nope", "model_directory_unavailable"),
                            (tmp_path / "empty", "model_directory_empty")):
        with pytest.raises(ScanError) as error:
            verify(directory, manifest)
        assert error.value.code == code


# --- the model is not loaded when the check fails -----------------------------------

def test_a_model_that_differs_from_its_manifest_is_not_loaded(model, monkeypatch):
    directory, manifest = model
    loaded = []
    monkeypatch.setattr(providers, "GLiNER2Detector",
                        lambda path, device: loaded.append(path) or "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(directory))
    monkeypatch.setenv("PII_MODEL_MANIFEST", str(manifest))

    assert providers.build_model_detector(load_settings()) == "detector"
    (directory / "weights.bin").write_bytes(b"tampered")
    loaded.clear()
    with pytest.raises(ScanError) as error:
        providers.build_model_detector(load_settings())
    assert error.value.code == "model_files_differ_from_manifest"
    assert loaded == []


def test_without_a_manifest_the_directory_is_not_checked(model, monkeypatch):
    directory, _ = model
    monkeypatch.setattr(providers, "GLiNER2Detector", lambda path, device: "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(directory))
    monkeypatch.delenv("PII_MODEL_MANIFEST", raising=False)
    (directory / "weights.bin").write_bytes(b"anything")
    assert providers.build_model_detector(load_settings()) == "detector"


# --- commands -----------------------------------------------------------------------

def test_the_commands_write_and_check_a_manifest(model, tmp_path, capsys):
    directory, _ = model
    out = tmp_path / "written.json"
    code, output, _ = ops(capsys, "model", "manifest", "--path", str(directory), "--out", str(out))
    assert (code, json.loads(output)) == (0, {"files": 3})

    code, output, _ = ops(capsys, "model", "verify", "--path", str(directory),
                          "--manifest", str(out))
    assert code == 0 and json.loads(output)["verified"] is True

    (directory / "config.json").write_text("{}")
    code, output, _ = ops(capsys, "model", "verify", "--path", str(directory),
                          "--manifest", str(out))
    assert code == 1
    assert json.loads(output) == {"verified": False, "changed": ["config.json"],
                                  "missing": [], "added": []}


def test_the_manifest_is_not_written_into_the_model_directory(model, capsys):
    directory, _ = model
    code, _, error = ops(capsys, "model", "manifest", "--path", str(directory),
                         "--out", str(directory / "manifest.json"))
    assert code == 2 and "outside the model directory" in error
    assert not (directory / "manifest.json").exists()


def test_a_command_on_a_missing_directory_reports_a_code(tmp_path, capsys):
    code, _, error = ops(capsys, "model", "verify", "--path", str(tmp_path / "nope"),
                         "--manifest", str(tmp_path / "nope.json"))
    assert (code, error) == (2, "Model error: model_manifest_unavailable\n")


# Regressions (TODOS "Smaller items", 2026-11-16 /review of PR #2).
def test_a_linked_folder_in_the_model_directory_is_refused(model, tmp_path):
    # Its files would be loaded but never checked: rglob does not enter it.
    directory, manifest = model
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "extra_weights.bin").write_bytes(b"\x07" * 10)
    (directory / "adapters").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ScanError) as error:
        verify(directory, manifest)
    assert error.value.code == "model_directory_has_linked_folder"


def test_a_linked_file_is_read_through_its_link(model, tmp_path):
    directory, manifest = model
    real = tmp_path / "blob"
    real.write_bytes((directory / "weights.bin").read_bytes())
    (directory / "weights.bin").unlink()
    (directory / "weights.bin").symlink_to(real)  # as the Hugging Face cache lays it out
    verify(directory, manifest)


def test_a_manifest_without_a_model_path_fails_with_a_code(model):
    _, manifest = model
    with pytest.raises(ScanError) as error:
        verify(None, manifest)
    assert error.value.code == "model_manifest_without_model_path"


# --- gap T52c: the revision, and adapters and the verifier pinned too ----------------------

def _part(tmp_path, name: str):
    directory = tmp_path / name
    directory.mkdir()
    (directory / "adapter_model.safetensors").write_bytes(b"\x07" * 64)
    manifest = tmp_path / f"{name}.manifest.json"
    write_manifest(directory, manifest)
    return directory, manifest


def _gliner2(monkeypatch, directory, manifest=None):
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(directory))
    for name in ("PII_MODEL_MANIFEST", "PII_MODEL_REVISION", "PII_MODEL_ADAPTER_PATH",
                 "PII_MODEL_ADAPTER_MANIFEST", "PII_VERIFIER_PATH", "PII_VERIFIER_MANIFEST"):
        monkeypatch.delenv(name, raising=False)
    if manifest:
        monkeypatch.setenv("PII_MODEL_MANIFEST", str(manifest))


def test_the_manifest_records_the_revision_and_scans_report_it(model, monkeypatch, tmp_path):
    from pii_app.detectors.model_manifest import manifest_revision
    from pii_app.pipeline import Pipeline

    directory, _ = model
    pinned = tmp_path / "pinned.json"
    write_manifest(directory, pinned, revision="3f2c9a1")
    assert manifest_revision(pinned) == "3f2c9a1" and load_manifest(pinned)
    _gliner2(monkeypatch, directory, pinned)
    settings = load_settings()
    assert settings.model_revision == "3f2c9a1"
    assert Pipeline(model_revision=settings.model_revision,
                    model_detector=type("D", (), {"name": "gliner2/2.1.0",
                                                  "detect": lambda self, s: []})()
                    ).model_reference == "gliner2/2.1.0@3f2c9a1"
    monkeypatch.setenv("PII_MODEL_REVISION", "3f2c9a1")
    assert load_settings().model_revision == "3f2c9a1"
    monkeypatch.setenv("PII_MODEL_REVISION", "other")
    with pytest.raises(ValueError, match="differs"):
        load_settings()
    with pytest.raises(ScanError, match="model_revision_invalid"):
        write_manifest(directory, tmp_path / "bad.json", revision="has space")


def test_the_command_writes_a_revision(model, tmp_path, capsys):
    directory, _ = model
    out = tmp_path / "with-revision.json"
    code, printed, _err = ops(capsys, "model", "manifest", "--path", str(directory),
                              "--out", str(out), "--revision", "v1.2")
    assert code in (0, None) and json.loads(out.read_text())["revision"] == "v1.2"


def test_an_adapter_is_checked_against_its_manifest(model, monkeypatch, tmp_path):
    directory, manifest = model
    adapter, adapter_manifest = _part(tmp_path, "adapter")
    monkeypatch.setattr(providers, "GLiNER2Detector", lambda path, device, **o: "detector")
    _gliner2(monkeypatch, directory, manifest)
    monkeypatch.setenv("PII_MODEL_ADAPTER_PATH", str(adapter))
    with pytest.raises(ScanError, match="adapter_manifest_missing"):  # the base is pinned
        providers.build_model_detector(load_settings())
    monkeypatch.setenv("PII_MODEL_ADAPTER_MANIFEST", str(adapter_manifest))
    assert providers.build_model_detector(load_settings()) == "detector"
    (adapter / "adapter_model.safetensors").write_bytes(b"tampered")
    with pytest.raises(ScanError, match="model_files_differ_from_manifest"):
        providers.build_model_detector(load_settings())
    _gliner2(monkeypatch, directory)  # no base manifest: an unpinned adapter is allowed
    monkeypatch.setenv("PII_MODEL_ADAPTER_PATH", str(adapter))
    assert providers.build_model_detector(load_settings()) == "detector"


def test_a_verifier_is_checked_against_its_manifest(model, monkeypatch, tmp_path):
    from pii_app.resolution import verifier as verifier_module

    directory, manifest = model
    part, part_manifest = _part(tmp_path, "verifier")
    monkeypatch.setattr(verifier_module, "LocalVerifier", lambda path, device: "verifier")
    _gliner2(monkeypatch, directory, manifest)
    monkeypatch.setenv("PII_VERIFIER_PATH", str(part))
    with pytest.raises(ScanError, match="verifier_manifest_missing"):
        providers.build_verifier(load_settings())
    monkeypatch.setenv("PII_VERIFIER_MANIFEST", str(part_manifest))
    assert providers.build_verifier(load_settings()) == "verifier"
    (part / "extra.bin").write_bytes(b"x")
    with pytest.raises(ScanError, match="model_files_differ_from_manifest"):
        providers.build_verifier(load_settings())
