"""No network at inference (gap T40; engine plan R-NFR-2, acceptance C4): the whole local
path, from extraction through detection, redaction, the re-scan and the vault, runs with
every outgoing connection and name lookup refused. tests/integration/test_model_integration.py
does the same with the model loaded."""

import socket
from pathlib import Path

import pytest

from pii_app.extract.core import extract_documents
from pii_app.pipeline import Pipeline
from pii_app.store.store import canonical_position
from pii_app.transform.redact import STYLES, WRITERS, Span, rescan
from pii_app.transform.vault import Vault

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "tok_" + "A" * 26


@pytest.fixture
def no_network(monkeypatch):
    """Every attempt to reach another machine raises and is recorded."""
    attempts = []

    def refuse(what):
        attempts.append(what)
        raise OSError("network blocked by test_no_network")

    monkeypatch.setattr(socket.socket, "connect", lambda self, address: refuse(("connect", address)))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        lambda self, address: refuse(("connect_ex", address)))
    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **k: refuse(("create", address)))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: refuse(("dns", host)))
    return attempts


def test_the_block_works(no_network):
    with pytest.raises(OSError):
        socket.create_connection(("example.org", 443))
    with pytest.raises(OSError):
        socket.getaddrinfo("example.org", 443)
    assert len(no_network) == 2


# gap T40
def test_extraction_detection_redaction_and_the_vault_never_reach_the_network(no_network, tmp_path):
    pipeline = Pipeline()
    # long.txt holds more findings than one segment may (finding_limit_exceeded, by design);
    # it is a chunking fixture, not a network one.
    files = [*(p for p in (ROOT / "tests" / "fixtures" / "extract").iterdir() if p.name != "long.txt"),
             *(ROOT / "data" / "gold" / "rules" / "corpus").iterdir()]
    found = 0
    for path in files:
        data = path.read_bytes()
        for document in extract_documents(data, path.name, ocr=False):
            findings = pipeline.scan_document_split(document)
            found += len(findings)
        writer = WRITERS.get(path.suffix)
        if writer is None or path.suffix in (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"):
            continue
        for style in STYLES:
            spans = set()
            for document in extract_documents(data, path.name, ocr=False):
                for finding in pipeline.scan_document_split(document):
                    locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                           finding.end)
                    spans.add(Span(locus, start, end, finding.entity, style,
                                   key=bytes(range(32)), token=TOKEN))
            try:
                redacted = writer(data, sorted(spans))
            except Exception:  # a layout a writer refuses is not this test's subject
                continue
            rescan(redacted, extract_documents(redacted.data, path.name, ocr=False),
                   pipeline.scan_document_split)
    assert found > 0

    vault = Vault(f"sqlite:///{tmp_path / 'vault.db'}", bytes(range(32)), 30)
    batch = vault.batch()
    token = batch.token("EMAIL", "asha.rao@example.org")
    batch.commit("test")
    assert vault.detokenize(token, "alex", "check") == "asha.rao@example.org"
    vault.close()
    assert no_network == []
