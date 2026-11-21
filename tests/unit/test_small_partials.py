"""Small partial requirements (gap T51): raw text on stdin (gap T51c; engine plan R-ING-1), a
maximum file size per folder job (gap T51d; R-ING-5) and a GPU when one is available (gap T51e;
R-NFR-1). Invented values only; fake torch and gliner2 modules stand in."""

import io
import json
import secrets
import sys
from types import SimpleNamespace

import pytest

from pii_app.schema import ScanError


# gap T51c
def test_raw_text_on_stdin_is_scanned(monkeypatch, capsys):
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(
        buffer=io.BytesIO(b"Write to asha.rao@example.org, SSN 123-45-6789.\n")))
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "-"])
    cli.main()
    printed = capsys.readouterr().out
    result = json.loads(printed)
    assert {f["entity"] for f in result["findings"]} >= {"EMAIL", "US_SSN"}
    assert "asha.rao" not in printed and "6789" not in printed  # never the values


# gap T51d
def test_a_folder_job_limits_file_size(tmp_path):
    from pii_app.audit.keys import load_keyring
    from pii_app.jobs.jobs import Job, RunnerConfig, run_job
    from pii_app.pipeline import Pipeline
    from pii_app.settings import Settings
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    root = tmp_path / "share"
    root.mkdir()
    (root / "small.txt").write_text("mail asha.rao@example.org\n")
    (root / "large.txt").write_text("mail ravi@example.org\n" + "filler line\n" * 20)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        job = Job.model_validate({"version": 1, "name": "share", "source": {
            "kind": "fs", "root": str(root), "max_file_bytes": 100}})
        run_job(job, store=store, keyring=load_keyring(str(ring)), pipeline=Pipeline(),
                settings=Settings(provider="none", ocr=False), config=RunnerConfig(60, 120, 300))
        source_id = store.ensure_source("share", "fs")
        coverage = {a.locator: a.coverage for a in store.assets_for_source(source_id)}
        assert coverage == {"small.txt": "full", "large.txt": "failed:file_size_limit"}
    finally:
        store.close()
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "x", "source": {
            "kind": "fs", "root": str(root), "max_file_bytes": 0}})


def _torch(cuda: bool):
    return SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda))


# gap T51e
def test_the_device_setting(monkeypatch):
    from pii_app.providers import resolve_device
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.delenv("PII_DEVICE", raising=False)
    assert load_settings().device == "auto"
    monkeypatch.setenv("PII_DEVICE", " CUDA ")
    assert load_settings().device == "cuda"
    monkeypatch.setenv("PII_DEVICE", "tpu")
    with pytest.raises(ValueError, match="PII_DEVICE"):
        load_settings()

    monkeypatch.setitem(sys.modules, "torch", _torch(cuda=True))
    assert (resolve_device("auto"), resolve_device("cuda"), resolve_device("cpu")) == (
        "cuda", "cuda", "cpu")
    monkeypatch.setitem(sys.modules, "torch", _torch(cuda=False))
    assert resolve_device("auto") == "cpu"
    with pytest.raises(ScanError, match="device_unavailable"):  # never the CPU unasked
        resolve_device("cuda")


# gap T51e: the model is moved to the device; on the CPU it is left where it loads.
@pytest.mark.parametrize("device, moves", [("cuda", ["cuda"]), ("cpu", [])])
def test_the_model_goes_to_the_device(tmp_path, monkeypatch, device, moves):
    from pii_app.detectors.detect import GLiNER2Detector

    moved = []

    class Model:
        def to(self, where):
            moved.append(where)
            return self

        def eval(self):
            return self

    monkeypatch.setitem(sys.modules, "gliner2", SimpleNamespace(
        AutoExtractor=SimpleNamespace(from_pretrained=lambda *a, **k: Model())))
    GLiNER2Detector(str(tmp_path), device=device)
    assert moved == moves


# Regression (/review of PR #8): scores can differ on a GPU, so a model moved off the CPU
# forces rescans; on the CPU the hash is the one runs had before the device setting existed.
def test_the_device_is_part_of_the_scan_configuration():
    from pii_app.jobs.jobs import scan_config_hash
    from pii_app.pipeline import Pipeline
    from pii_app.settings import Settings

    class Model:
        name = "fake-model/1"
        device = "cpu"

        def detect(self, segment):
            return []

    settings = Settings(provider="none", ocr=False)
    model = Model()
    on_cpu = scan_config_hash(Pipeline(model_detector=model, model_revision="t"), settings)
    model.device = "cuda"
    on_gpu = scan_config_hash(Pipeline(model_detector=model, model_revision="t"), settings)
    del Model.device
    model.__dict__.pop("device")
    unset = scan_config_hash(Pipeline(model_detector=model, model_revision="t"), settings)
    assert on_cpu == unset != on_gpu
