"""Finding folders no job scans (gap C3). Invented names only."""

import json
import secrets
import sys

import pytest
import yaml

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import SourceError
from pii_app.jobs.discover import discover, write_jobs
from pii_app.jobs.jobs import EXIT_PARTIAL, Job, load_job


def job(root, name="share"):
    return Job.model_validate({"version": 1, "name": name, "full_rescan_every": 3,
                               "source": {"kind": "fs", "root": str(root), "exclude": ["*.tmp"]}})


@pytest.fixture
def keyring(tmp_path):
    path = tmp_path / "keyring.json"
    path.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    return load_keyring(str(path))


@pytest.fixture
def parent(tmp_path):
    root = tmp_path / "shares"
    for name in ("finance", "hr", "legal/contracts", "payroll alex@example.com"):
        (root / name).mkdir(parents=True)
    (root / "readme.txt").write_text("a loose file, not a folder")
    (root / "linked").symlink_to(tmp_path)  # must not be followed
    (root / "hr" / "staff.csv").write_text("name,email\nSam,sam@example.com\n")
    return root


def states(folders):
    return {folder.name: folder.state for folder in folders}


def test_folders_are_covered_partly_covered_or_unscanned(parent, keyring):
    jobs = [job(parent / "finance"), job(parent / "legal" / "contracts", "contracts")]
    folders, symlinks = discover(str(parent), jobs, keyring.fingerprint)
    assert symlinks == 1
    named = states(folders)
    assert named["finance"] == "covered"
    assert named["legal"] == "partly"       # a job scans legal/contracts only
    assert named["hr"] == "unscanned"
    assert len(folders) == 4                # folders only: not the file, not the link


def test_a_job_on_the_parent_covers_everything(parent, keyring):
    folders, _ = discover(str(parent), [job(parent)], keyring.fingerprint)
    assert set(states(folders).values()) == {"covered"}
    assert set(states(discover(str(parent), [], keyring.fingerprint)[0]).values()) == {"unscanned"}


def test_folder_names_are_masked_and_nothing_is_read(parent, keyring, monkeypatch):
    opened = []
    real_open = open
    monkeypatch.setattr("builtins.open", lambda *a, **k: opened.append(a[0]) or real_open(*a, **k))
    folders, _ = discover(str(parent), [], keyring.fingerprint)
    assert opened == []  # names only: no file is opened
    names = [folder.name for folder in folders]
    assert not any("alex@example.com" in name for name in names)
    assert any(name.startswith("payroll [EMAIL#") for name in names)
    assert all(len(folder.id) == 8 for folder in folders)


def test_a_missing_parent_fails_with_a_code(tmp_path, keyring):
    with pytest.raises(SourceError) as error:
        discover(str(tmp_path / "nope"), [], keyring.fingerprint)
    assert error.value.code == "source_root_missing"


def test_job_files_are_written_only_for_unscanned_folders_and_never_overwritten(parent, keyring,
                                                                             tmp_path):
    template = job("/placeholder", "nightly")
    folders, _ = discover(str(parent), [job(parent / "finance")], keyring.fingerprint)
    out_dir = tmp_path / "jobs"
    created, existing = write_jobs(folders, template, out_dir)
    assert len(created) == 3 and existing == []  # hr, legal and payroll; not finance
    assert all(name.startswith("nightly-") and name.endswith(".yaml") for name in created)
    assert not any("payroll" in name or "example" in name for name in created)  # not the folder name

    by_root = {load_job(str(out_dir / name)).source.root: load_job(str(out_dir / name))
               for name in created}
    hr = by_root[str((parent / "hr").resolve())]
    assert hr.name == f"nightly-{next(f.id for f in folders if f.name == 'hr')}"
    assert (hr.full_rescan_every, hr.source.exclude) == (3, ["*.tmp"])  # the template's settings

    first = out_dir / created[0]
    first.write_text("edited by an operator\n")
    again_created, again_existing = write_jobs(folders, template, out_dir)
    assert again_created == [] and sorted(again_existing) == sorted(created)
    assert first.read_text() == "edited by an operator\n"


def run_cli(monkeypatch, capsys, *args):
    from pii_app.cli import main

    monkeypatch.setattr(sys, "argv", ["privacy-scan", *args])
    try:
        main()
        code = 0
    except SystemExit as exit_info:
        code = exit_info.code or 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cli_discover_reports_and_writes_jobs_only_when_asked(parent, tmp_path, monkeypatch,
                                                             capsys):
    ring = tmp_path / "keyring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    monkeypatch.setenv("PII_HMAC_KEYRING", str(ring))
    monkeypatch.delenv("PII_STORE_URL", raising=False)  # no store is needed
    known = tmp_path / "finance.yaml"
    known.write_text(yaml.safe_dump(job(parent / "finance").model_dump(mode="json", exclude_none=True)))

    code, out, _err = run_cli(monkeypatch, capsys, "sources", "discover", "--parent", str(parent),
                              "--job", str(known))
    result = json.loads(out)
    assert code == 0
    assert (result["folders"], result["covered"], result["skipped_symlinks"]) == (4, 1, 1)
    assert sorted(item["name"] for item in result["unscanned"])[:2] == ["hr", "legal"]
    assert "created" not in result and not (tmp_path / "jobs").exists()  # report only by default
    assert str(parent) not in out and "alex@example.com" not in out

    code, out, _err = run_cli(monkeypatch, capsys, "sources", "discover", "--parent", str(parent),
                              "--job", str(known), "--template", str(known),
                              "--out-dir", str(tmp_path / "jobs"))
    result = json.loads(out)
    assert code == 0 and len(result["created"]) == 3 and result["already_there"] == []
    assert sorted(result["created"]) == sorted(p.name for p in (tmp_path / "jobs").iterdir())
    assert str(parent) not in out

    code, _out, err = run_cli(monkeypatch, capsys, "sources", "discover", "--parent", str(parent),
                              "--template", str(known))
    assert code == 2 and "--template and --out-dir together" in err
    code, out, _err = run_cli(monkeypatch, capsys, "sources", "discover", "--parent",
                              str(tmp_path / "nope"))
    assert (code, json.loads(out)["error"]) == (EXIT_PARTIAL, "source_root_missing")
