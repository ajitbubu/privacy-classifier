"""Model checksum manifest: a model directory that differs from its manifest is
never loaded. The "model" here is a few invented files; no model is loaded."""

import json

import pytest

from pii_app import cli, providers
from pii_app.model_manifest import differences, load_manifest, verify, write_manifest
from pii_app.schema import ScanError
from pii_app.settings import load_settings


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
    monkeypatch.setattr(providers, "OpenAIPrivacyDetector",
                        lambda path, device: loaded.append(path) or "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter")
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
    monkeypatch.setattr(providers, "OpenAIPrivacyDetector", lambda path, device: "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter")
    monkeypatch.setenv("PII_MODEL_PATH", str(directory))
    monkeypatch.delenv("PII_MODEL_MANIFEST", raising=False)
    (directory / "weights.bin").write_bytes(b"anything")
    assert providers.build_model_detector(load_settings()) == "detector"


def test_the_combined_provider_checks_each_model_against_its_own_manifest(
        model, tmp_path, monkeypatch):
    directory, manifest = model
    second = tmp_path / "gliner2"
    second.mkdir()
    (second / "model.bin").write_bytes(b"g")
    second_manifest = tmp_path / "gliner2.json"
    write_manifest(second, second_manifest)
    monkeypatch.setattr(providers, "OpenAIPrivacyDetector", lambda path, device: "opf")
    monkeypatch.setattr(providers, "GLiNER2Detector", lambda path: "gliner2")
    monkeypatch.setattr(providers, "CombinedDetector", lambda a, b: (a, b))
    for name, value in (("PII_NER_PROVIDER", "openai_privacy_filter+gliner2"),
                        ("PII_OPF_MODEL_PATH", str(directory)),
                        ("PII_GLINER2_MODEL_PATH", str(second)),
                        ("PII_OPF_MODEL_MANIFEST", str(manifest)),
                        ("PII_GLINER2_MODEL_MANIFEST", str(second_manifest))):
        monkeypatch.setenv(name, value)

    assert providers.build_model_detector(load_settings()) == ("opf", "gliner2")
    (second / "model.bin").write_bytes(b"changed")
    with pytest.raises(ScanError):
        providers.build_model_detector(load_settings())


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
