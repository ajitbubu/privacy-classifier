"""The ledger's entry points (gap T114; the scale plan's S4b): `privacy-scan run --ledger` and
`python -m pii_app.worker --role all` refuse, by code, without PostgreSQL or PII_LEDGER_KEY_FILE;
the worker's default role is the upload worker as before. Invented names only."""

import sys

import pytest
import yaml

from pii_app import worker
from pii_app.store import store as store_mod


def test_run_ledger_is_refused_on_sqlite(tmp_path, monkeypatch, capsys):
    from pii_app.cli import main

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    job = tmp_path / "job.yaml"
    job.write_text(yaml.safe_dump({"version": 1, "name": "share",
                                   "source": {"kind": "fs", "root": str(tmp_path)}}))
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "run", "--job", str(job), "--ledger"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 3
    assert "ledger_needs_postgres" in capsys.readouterr().err


def test_the_ledger_worker_needs_its_key(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("PII_LEDGER_KEY_FILE", raising=False)
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    assert worker.main(["--role", "all"]) == 2
    assert "PII_LEDGER_KEY_FILE" in capsys.readouterr().err


def test_an_unknown_role_is_refused():
    with pytest.raises(SystemExit) as exit_info:
        worker.main(["--role", "infer"])  # the separate roles are S7
    assert exit_info.value.code == 2


# gap T117 S9c: `run --changes` is one changes run from the job's change feed; a job without one
# is refused by code, and nothing is read
def test_run_changes_needs_a_job_with_a_change_feed(tmp_path, monkeypatch, capsys):
    import json
    import secrets

    from pii_app.cli import main

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_HMAC_KEYRING", str(ring))
    job = tmp_path / "job.yaml"
    job.write_text(yaml.safe_dump({"version": 1, "name": "share",
                                   "source": {"kind": "fs", "root": str(tmp_path)}}))
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "run", "--job", str(job), "--changes"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code != 0 and "job_changes_off" in capsys.readouterr().err


# gap T129: `serve --ledger` queues due full runs in the ledger; it refuses, before any key or model
# loads, without PostgreSQL or with a job a ledger run refuses
def _serve(tmp_path, monkeypatch, **extra):
    from pii_app.cli import main

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    job = tmp_path / "job.yaml"
    job.write_text(yaml.safe_dump({"version": 1, "name": "share", "interval_minutes": 60,
                                   "source": {"kind": "fs", "root": str(tmp_path)}, **extra}))
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "serve", "--job", str(job), "--ledger"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    return exit_info.value.code


def test_serve_ledger_is_refused_on_sqlite(tmp_path, monkeypatch, capsys):
    assert _serve(tmp_path, monkeypatch) == 3
    assert "ledger_needs_postgres" in capsys.readouterr().err


def test_serve_ledger_refuses_a_job_copied_after_each_run(tmp_path, monkeypatch, capsys):
    (tmp_path / "source.url").write_text("sqlite:///source.db")
    (tmp_path / "target.url").write_text("sqlite:///target.db")
    code = _serve(tmp_path, monkeypatch,
                  source={"kind": "sql", "url_secret": str(tmp_path / "source.url")},
                  transform={"target_url_secret": str(tmp_path / "target.url"),
                             "after_each_run": True})
    assert code == 2 and "ledger_unsupported transform.after_each_run" in capsys.readouterr().err
