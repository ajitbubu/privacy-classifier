"""The tokenize vault (gap T26c; engine plan R-POL-4; docs/designs/tokenize-vault.md): one
random token per value, the value encrypted under the vault's own key, detokenize only with
its own permission and always audited, expiry and erasure, and the writer child never given
the vault or its key. Invented values only."""

import hashlib
import json
import logging
import sys

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from test_redaction_service import approve, scanned
from test_upload_api import KEY as API_KEY
from test_upload_api import run_worker, upload
from test_worker import env  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.audit.keys import KeyConfigError, VaultKey, load_api_permissions, load_vault_key
from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod
from pii_app.transform import vault as vault_mod
from pii_app.transform.redact import (
    MASK_SHAPES,
    Redacted,
    RedactionError,
    Span,
    mask,
    redact_txt,
)
from pii_app.transform.redaction_service import RedactionService
from pii_app.transform.vault import TOKEN_PREFIX, Vault, VaultError

EMAIL = "asha.rao@example.org"
VKEY = bytes(range(32))


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def tokenize(vault, entity, value, origin="test"):
    """One token made and saved, as a copy saves its own (gap T26c): the batch is the vault's
    only writer since /review of PR #10."""
    batch = vault.batch()
    token = batch.token(entity, value)
    batch.commit(origin)
    return token


@pytest.fixture
def vault(tmp_path):
    clock = Clock()
    made = Vault(f"sqlite:///{tmp_path / 'vault.db'}", VKEY, 30, clock=clock)
    made.clock = clock
    yield made
    made.close()


# gap T26c
def test_one_random_token_per_value_and_nothing_readable_in_the_database(vault, tmp_path):
    token = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    assert token.startswith(TOKEN_PREFIX) and len(token) == len(TOKEN_PREFIX) + 26
    assert tokenize(vault, "EMAIL", "Asha.Rao@Example.ORG", "scan:2") == token  # normalized
    assert tokenize(vault, "EMAIL", "sam.lee@example.net", "scan:1") != token
    assert tokenize(vault, "PERSON", EMAIL, "scan:1") != token  # the data type is part of it
    # The database and its write-ahead log (/review of PR #10: WAL). The whole local part, not
    # "rao" alone: random base32 tokens hold "RAO" about once in 300 runs.
    raw = b"".join(path.read_bytes() for path in tmp_path.glob("vault.db*"))
    assert b"asha.rao" not in raw.lower() and b"example.org" not in raw.lower()
    # Another vault key is refused for every use: it would mint a second token for the same
    # value and read none of the rows (/review of PR #8; it used to do both).
    other = Vault(f"sqlite:///{tmp_path / 'vault.db'}", bytes(range(1, 33)), 30)
    for use in (lambda: tokenize(other, "EMAIL", EMAIL, "scan:3"),
                lambda: other.detokenize(token, "alex", "support case 12"),
                lambda: other.erase("EMAIL", EMAIL, "alex", "request 7")):
        with pytest.raises(VaultError, match="vault_key_mismatch"):
            use()
    other.close()
    with vault.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(vault_mod.tokens)).scalar() == 3


# gap T26c
def test_detokenize_is_audited_before_it_answers_whatever_the_result(vault):
    token = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    assert vault.detokenize(token, "alex", "support case 12") == EMAIL
    for bad, code in (("tok_NOPE", "token_not_found"), ("not-a-token", "token_not_found")):
        with pytest.raises(VaultError, match=code):
            vault.detokenize(bad, "alex", "checking")
    with pytest.raises(VaultError, match="reason_required"):
        vault.detokenize(token, "alex", "  ")
    with vault.engine.connect() as conn:
        rows = conn.execute(sa.select(vault_mod.audit).order_by(vault_mod.audit.c.id)).all()
    assert [(r.actor, r.action, r.result, r.reason) for r in rows] == [
        ("alex", "detokenize", "ok", "support case 12"),
        ("alex", "detokenize", "token_not_found", "checking"),
        ("alex", "detokenize", "token_not_found", "checking")]
    assert rows[0].token == token and rows[0].entity == "EMAIL"
    assert EMAIL not in json.dumps([dict(r._mapping) for r in rows])  # no value in the audit


# gap T26c
def test_detokenize_is_rate_limited_per_caller(vault):
    token = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    for _ in range(vault_mod.RATE_LIMIT):
        vault.detokenize(token, "alex", "batch")
    with pytest.raises(VaultError, match="rate_limited"):
        vault.detokenize(token, "alex", "batch")
    assert vault.detokenize(token, "sam", "another person") == EMAIL
    vault.clock.now += vault_mod.RATE_WINDOW_S + 1
    assert vault.detokenize(token, "alex", "later") == EMAIL


# gap T26c
def test_rows_expire_after_their_last_use_and_erasure_removes_a_value(vault):
    token = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    vault.clock.now += 20 * 86_400
    assert tokenize(vault, "EMAIL", EMAIL, "scan:2") == token  # used again: renewed
    vault.clock.now += 20 * 86_400
    assert vault.sweep() == 0 and vault.detokenize(token, "alex", "still there") == EMAIL
    vault.clock.now += 11 * 86_400
    with pytest.raises(VaultError, match="token_not_found"):  # expired, not yet swept
        vault.detokenize(token, "alex", "gone")
    assert vault.sweep() == 1

    kept = tokenize(vault, "EMAIL", EMAIL, "scan:3")
    assert vault.erase("EMAIL", "ASHA.RAO@example.org", "dpo", "erasure request 7") == 1
    with pytest.raises(VaultError, match="token_not_found"):
        vault.detokenize(kept, "alex", "after erasure")
    assert vault.erase("EMAIL", EMAIL, "dpo", "again") == 0


def _rows(vault) -> int:
    with vault.engine.connect() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(vault_mod.tokens)).scalar()


# gap T26c (/review of PR #8, TODOS: folder tokenize): a batch writes nothing until commit,
# keeps one token per value, and refuses to commit when the vault changed underneath it.
def test_a_token_batch_writes_only_on_commit(vault):
    known = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    vault.clock.now += 20 * 86_400
    batch = vault.batch()
    assert batch.token("EMAIL", "ASHA.RAO@example.org") == known  # the vault's token
    new = batch.token("EMAIL", "sam.lee@example.net")
    assert new.startswith(TOKEN_PREFIX) and batch.token("EMAIL", "sam.lee@example.net") == new
    assert _rows(vault) == 1  # nothing written yet
    batch.commit("cli:redact")
    assert _rows(vault) == 2
    assert vault.detokenize(new, "alex", "check") == "sam.lee@example.net"
    vault.clock.now += 20 * 86_400  # the known row was renewed by the commit
    assert vault.sweep() == 0 and vault.detokenize(known, "alex", "renewed") == EMAIL

    # A batch never committed leaves nothing.
    vault.batch().token("EMAIL", "ravi@example.com")
    assert _rows(vault) == 2

    # The vault changed after the tokens were chosen: nothing is written.
    erased = vault.batch()
    erased.token("EMAIL", EMAIL)
    erased.token("EMAIL", "lee@example.com")
    vault.erase("EMAIL", EMAIL, "dpo", "erasure request 8")
    with pytest.raises(VaultError, match="vault_value_erased"):
        erased.commit("cli:redact")  # an erasure is never undone by a late copy
    assert _rows(vault) == 1
    raced = vault.batch()
    raced.token("EMAIL", "kim@example.com")
    tokenize(vault, "EMAIL", "kim@example.com", "scan:2")  # another process, another token
    with pytest.raises(VaultError, match="vault_token_conflict"):
        raced.commit("cli:redact")
    assert _rows(vault) == 2


# gap T26c (/review of PR #10): a copy that began before an erasure cannot put the erased value
# back, whether another process had stored it meanwhile or it was never stored at all.
def test_a_batch_never_restores_a_value_erased_while_it_was_open(vault):
    late = vault.batch()
    late.token("EMAIL", EMAIL)  # new to the vault: sealed, not yet stored
    tokenize(vault, "EMAIL", EMAIL, "scan:other")  # another process stores it...
    assert vault.erase("EMAIL", EMAIL, "dpo", "erasure request 9") == 1  # ...and it is erased
    with pytest.raises(VaultError, match="vault_value_erased"):
        late.commit("scan:1")
    assert _rows(vault) == 0

    never = vault.batch()
    never.token("EMAIL", "lee@example.com")
    assert vault.erase("EMAIL", "lee@example.com", "dpo", "erasure request 10") == 0
    with pytest.raises(VaultError, match="vault_value_erased"):
        never.commit("scan:1")  # the erasure was audited after the batch began
    assert _rows(vault) == 0

    other_type = vault.batch()
    other_type.token("PERSON", "Asha Rao")
    vault.erase("EMAIL", "kim@example.com", "dpo", "erasure request 11")
    other_type.commit("scan:1")  # an erasure of another data type does not stop it
    after = vault.batch()
    after.token("EMAIL", "lee@example.com")  # begun after the erasure: an ordinary new value
    after.commit("scan:2")
    assert _rows(vault) == 2


# gap T26c (/review of PR #10): an erasure or a sweep from another process waits for a batch's
# commit in progress and never runs inside it, so it cannot slip between the commit's read
# and its writes (on SQLite the vault's transactions take the write lock at BEGIN; on
# PostgreSQL the key row's exclusive lock does the same). Here the other process gives up.
def test_an_erase_or_a_sweep_never_runs_inside_a_commit(vault, tmp_path):
    other = Vault(f"sqlite:///{tmp_path / 'vault.db'}", VKEY, 30, busy_timeout_ms=50)
    batch = vault.batch()
    batch.token("EMAIL", EMAIL)
    refused = []

    def interleave(conn, clause, *args):
        if isinstance(clause, sa.sql.dml.Insert) and not refused:
            for attempt in (lambda: other.erase("EMAIL", EMAIL, "dpo", "erasure request 12"),
                            other.sweep):
                with pytest.raises(VaultError, match="vault_unavailable"):
                    attempt()
                refused.append(attempt)

    stop = _on(vault, "before_execute", interleave)
    try:
        batch.commit("scan:1")
    finally:
        stop()
    assert len(refused) == 2 and _rows(vault) == 1
    assert other.erase("EMAIL", EMAIL, "dpo", "erasure request 12") == 1  # after: it runs
    other.close()


def _on(vault, event, listener):
    sa.event.listen(vault.engine, event, listener)
    return lambda: sa.event.remove(vault.engine, event, listener)


# gap T26c (/review of PR #10): a renewal whose row went between the read and the write (an
# erasure or a sweep in another transaction) is a conflict, never a silent success; so is an
# insert that another writer beat.
def test_commit_refuses_a_row_gone_or_taken_meanwhile(vault):
    known = tokenize(vault, "EMAIL", EMAIL)
    batch = vault.batch()
    assert batch.token("EMAIL", EMAIL) == known

    def erase_first(conn, clause, *args):
        if isinstance(clause, sa.sql.dml.Update):
            conn.execute(vault_mod.tokens.delete())

    stop = _on(vault, "before_execute", erase_first)
    try:
        with pytest.raises(VaultError, match="vault_token_conflict"):
            batch.commit("scan:1")
    finally:
        stop()
    assert _rows(vault) == 1  # rolled back with the rest

    racing = vault.batch()
    racing.token("EMAIL", "kim@example.com")

    def taken(conn, clause, *args):
        if isinstance(clause, sa.sql.dml.Insert):
            raise sa.exc.IntegrityError("INSERT", {}, Exception("unique"))

    stop = _on(vault, "before_execute", taken)
    try:
        with pytest.raises(VaultError, match="vault_token_conflict"):
            racing.commit("scan:1")
    finally:
        stop()
    assert _rows(vault) == 1


# gap T26c (/review of PR #10): one read for the whole batch, and rows written in the order of
# their lookup, whatever order the file named them in, so two batches cannot deadlock.
def test_commit_reads_once_and_writes_in_lookup_order(vault):
    values = [f"user{n}@example.org" for n in range(6)]
    for value in values[::2]:
        tokenize(vault, "EMAIL", value)
    batch = vault.batch()
    held = {}
    for value in reversed(values):
        held[batch.token("EMAIL", value)] = vault._lookup("EMAIL", value)
    seen = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append((statement.split()[0], [p for p in parameters if p in held or
                                              p in held.values()]))

    stop = _on(vault, "before_cursor_execute", record)
    try:
        batch.commit("scan:1")
    finally:
        stop()
    reads = [s for s, _ in seen if s == "SELECT" and _]
    written = [held.get(params[0], params[0]) for s, params in seen
               if s in ("INSERT", "UPDATE") and params]
    assert len(reads) == 1 and written == sorted(held.values())
    assert _rows(vault) == 6


# gap T26c: nothing about a value or a token is logged, and the objects never print keys.
def test_nothing_is_logged_or_printed(vault, caplog):
    caplog.set_level(logging.DEBUG)
    token = tokenize(vault, "EMAIL", EMAIL, "scan:1")
    vault.detokenize(token, "alex", "case")
    assert EMAIL not in caplog.text and token not in caplog.text
    assert repr(vault) == "Vault(<hidden>)" and repr(VaultKey(VKEY)) == "VaultKey(<hidden>)"


# gap T26c
def test_settings_and_keys_are_all_or_nothing(tmp_path, monkeypatch):
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    for name in ("PII_VAULT_KEY_FILE", "PII_VAULT_URL", "PII_VAULT_RETENTION_DAYS"):
        monkeypatch.delenv(name, raising=False)
    assert load_settings().vault_url is None
    monkeypatch.setenv("PII_VAULT_URL", "sqlite:///x.db")
    with pytest.raises(ValueError, match="together"):
        load_settings()
    monkeypatch.setenv("PII_VAULT_KEY_FILE", "k")
    monkeypatch.setenv("PII_VAULT_RETENTION_DAYS", "0")
    with pytest.raises(ValueError, match="at least 1"):
        load_settings()
    monkeypatch.setenv("PII_VAULT_RETENTION_DAYS", "30")
    assert load_settings().vault_retention_days == 30

    key = tmp_path / "vault.key"
    key.write_bytes(VKEY)
    key.chmod(0o600)
    assert load_vault_key(str(key)) == VKEY
    key.chmod(0o644)
    with pytest.raises(KeyConfigError, match="vault_key_insecure"):
        load_vault_key(str(key))


# gap T26c: the permission is per person, never implied by a role.
def test_the_detokenize_permission_in_the_key_file(tmp_path):
    path = tmp_path / "keys.json"

    def entry(actor, role, **extra):
        return {hashlib.sha256(f"{actor}-key".encode()).hexdigest(): {"actor": actor, "role": role, **extra}}

    path.write_text(json.dumps({**entry("alex", "admin"),
                                **entry("dpo", "viewer", permissions=["detokenize"])}))
    assert load_api_permissions(str(path)) == {"dpo": frozenset({"detokenize"})}
    for bad in ({**entry("dpo", "viewer", permissions=["everything"])},
                {**entry("dpo", "viewer", permissions="detokenize")}):
        path.write_text(json.dumps(bad))
        with pytest.raises(KeyConfigError):
            load_api_permissions(str(path))


# gap T26c: the writer writes the token it is given; without one it refuses.
def test_the_writer_writes_tokens_and_the_shape_check_holds():
    data = f"Contact: {EMAIL}\n".encode()
    start = data.decode().index(EMAIL)
    span = Span("text", start, start + len(EMAIL), "EMAIL", "tokenize")
    with pytest.raises(RedactionError, match="vault_token_missing"):
        redact_txt(data, [span])
    token = TOKEN_PREFIX + "A" * 26
    out = redact_txt(data, [span._replace(token=token)])
    assert out.data.decode() == f"Contact: [EMAIL ADDRESS {token}]\n"
    assert MASK_SHAPES["tokenize"](f"[EMAIL ADDRESS {token}]")
    assert not MASK_SHAPES["tokenize"](EMAIL)
    assert mask(EMAIL, "EMAIL", "tokenize", token=token) == f"[EMAIL ADDRESS {token}]"
    # A writer that claims a token where it left the value is still caught.
    from test_redact import verify_rescan

    fake = Redacted(data=data, masked=1, placed=[("text", start, start + len(EMAIL), "tokenize")])
    with pytest.raises(RedactionError, match="residual_detection"):
        verify_rescan(fake, "a.txt")


# gap T26c: tokens are made in the parent; the child gets tokens, never the vault or its key.
def test_a_redaction_run_tokenizes_through_the_vault(env, tmp_path, monkeypatch):  # noqa: F811
    from pii_app.transform import redaction_service

    sent = []
    real = redaction_service.run_isolated

    def recording(context, target, args, *rest, **options):
        sent.append(args)  # what the writer child is given
        return real(context, target, args, *rest, **options)

    monkeypatch.setattr(redaction_service, "run_isolated", recording)
    store, storage = env
    scan_id = scanned(store, storage, [f"Write to {EMAIL} or {EMAIL.upper()}.\n".encode()])
    vault = Vault(f"sqlite:///{tmp_path / 'vault.db'}", VKEY, 30)
    service = RedactionService(store, storage, Pipeline(), vault=vault)
    approve(service, store, scan_id, style="tokenize")
    service.run_once()
    [file] = service.outputs(scan_id)["files"]
    assert (file["status"], file["reason_code"]) == ("verified", None)
    body = b"".join(service.open_output(scan_id, file["scan_file_id"])[1]).decode()
    tokens = set(__import__("re").findall(r"tok_[A-Z2-7]{26}", body))
    assert len(tokens) == 1 and EMAIL not in body.lower()  # one value, one token
    assert vault.detokenize(tokens.pop(), "alex", "check") == EMAIL
    writer_args = sent[0]
    spans = writer_args[2]
    assert spans and all(s.token.startswith(TOKEN_PREFIX) for s in spans if s.style == "tokenize")
    assert not any(isinstance(arg, (Vault, VaultKey)) for arg in writer_args)
    assert VKEY not in repr(writer_args).encode() and "Vault" not in repr(writer_args)
    vault.close()

    # Without a vault the file is not redacted, and no other style is used instead.
    scan_id = scanned(store, storage, [f"Write to {EMAIL}.\n".encode()])
    service = RedactionService(store, storage, Pipeline())
    approve(service, store, scan_id, style="tokenize")
    service.run_once()
    [file] = service.outputs(scan_id)["files"]
    assert (file["status"], file["reason_code"]) == ("not_redacted", "vault_unavailable")


def _stored(storage) -> set[str]:
    return {p.name for p in storage.root.rglob("*") if p.is_file()}


# gap T26c (TODOS: upload tokenize): an upload's tokens are written to the vault only once its
# copy is verified, on the in-memory and the streaming writer alike. A refused copy leaves no
# row; a copy whose tokens the vault no longer agrees with is deleted.
@pytest.mark.parametrize("streaming", [False, True])
def test_an_upload_writes_vault_rows_only_for_a_verified_copy(env, tmp_path, monkeypatch,  # noqa: F811
                                                              streaming):
    from pii_app.transform import redaction_service

    if streaming:
        monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    store, storage = env
    vault = Vault(f"sqlite:///{tmp_path / 'vault.db'}", VKEY, 30)
    service = RedactionService(store, storage, Pipeline(), vault=vault)
    real = RedactionService._verify_stored

    def run(verify):
        scan_id = scanned(store, storage, [f"Write to {EMAIL}.\n".encode()])
        approve(service, store, scan_id, style="tokenize")
        before = _stored(storage)
        monkeypatch.setattr(RedactionService, "_verify_stored", verify)
        service.run_once()
        [file] = service.outputs(scan_id)["files"]
        return (file["status"], file["reason_code"]), _stored(storage) - before

    # The re-scan refuses the copy: nothing reaches the vault.
    outcome, kept = run(lambda *a, **k: ("not_redacted", "residual_detection"))
    assert outcome == ("not_redacted", "residual_detection") and not kept
    assert _rows(vault) == 0

    # The vault already holds the value; it is erased between the token being chosen and the
    # copy being verified: the erasure stands and the copy holding its token is deleted.
    tokenize(vault, "EMAIL", EMAIL, "scan:earlier")

    def erased_meanwhile(self, *args, **kwargs):
        vault.erase("EMAIL", EMAIL, "dpo", "erasure request 9")
        return real(self, *args, **kwargs)

    outcome, kept = run(erased_meanwhile)
    assert outcome == ("not_redacted", "vault_value_erased") and not kept
    assert _rows(vault) == 0

    # Verified: the copy is kept and its token is in the vault.
    outcome, kept = run(real)
    assert outcome == ("verified", None) and len(kept) == 1
    assert _rows(vault) == 1
    vault.close()


# gap T26c (/review of PR #10): when another run saved a value first, the file is redone once
# with the vault's token and kept; a second refusal is reported. A vault failure other than a
# conflict reads as vault_unavailable, as when the tokens were chosen.
def test_an_upload_is_redone_once_after_a_token_conflict(env, tmp_path, monkeypatch):  # noqa: F811
    store, storage = env
    vault = Vault(f"sqlite:///{tmp_path / 'vault.db'}", VKEY, 30)
    service = RedactionService(store, storage, Pipeline(), vault=vault)
    real = vault_mod.TokenBatch.commit
    failures: list[str] = []

    def commit(self, origin):
        if failures:
            raise VaultError(failures.pop(0))
        return real(self, origin)

    monkeypatch.setattr(vault_mod.TokenBatch, "commit", commit)

    def run(*codes):
        failures[:] = list(codes)
        scan_id = scanned(store, storage, [f"Write to {EMAIL}.\n".encode()])
        approve(service, store, scan_id, style="tokenize")
        before = _stored(storage)
        service.run_once()
        [file] = service.outputs(scan_id)["files"]
        return (file["status"], file["reason_code"]), _stored(storage) - before

    outcome, kept = run("vault_token_conflict")
    assert outcome == ("verified", None) and len(kept) == 1 and _rows(vault) == 1
    outcome, kept = run("vault_token_conflict", "vault_token_conflict")
    assert outcome == ("not_redacted", "vault_token_conflict") and not kept
    outcome, kept = run("vault_key_mismatch")
    assert outcome == ("not_redacted", "vault_unavailable") and not kept
    outcome, kept = run("vault_value_erased", "vault_value_erased")  # never redone
    assert outcome == ("not_redacted", "vault_value_erased") and not kept and len(failures) == 1
    vault.close()


NAMED = {"X-API-Key": API_KEY, "X-PII-CSRF": "1"}
DPO_KEY = "d" * 40


def _client(monkeypatch, tmp_path, vault: bool):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    ring = tmp_path / "keyring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    keys = tmp_path / "api-keys.json"
    keys.write_text(json.dumps({
        hashlib.sha256(API_KEY.encode()).hexdigest(): {"actor": "alex", "role": "admin"},
        hashlib.sha256(DPO_KEY.encode()).hexdigest(): {"actor": "dpo", "role": "viewer",
                                                        "permissions": ["detokenize"]}}))
    variables = {"PII_NER_PROVIDER": "none", "PII_STORE_URL": url, "PII_DATA_DIR": str(tmp_path / "data"),
           "PII_STORAGE_KEY_FILE": str(key_file), "PII_HMAC_KEYRING": str(ring),
           "PII_API_KEYS_FILE": str(keys), "PII_OCR": "off"}
    for name in ("PII_VAULT_KEY_FILE", "PII_VAULT_URL", "PII_VAULT_RETENTION_DAYS",
                 "PII_PSEUDONYM_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    if vault:
        vkey = tmp_path / "vault.key"
        vkey.write_bytes(VKEY)
        vkey.chmod(0o600)
        variables.update(PII_VAULT_KEY_FILE=str(vkey), PII_VAULT_URL=f"sqlite:///{tmp_path / 'vault.db'}",
                   PII_VAULT_RETENTION_DAYS="30")
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return TestClient(api.app)


# gap T26c
def test_the_api_offers_tokenize_and_detokenize_only_with_the_permission(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, vault=True) as client:
        assert "tokenize" in client.get("/v1/limits", headers=NAMED).json()["styles"]
        scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
        assert upload(client, scan_id, "n.txt", f"Email: {EMAIL}\n".encode()).status_code == 201
        assert client.post(f"/v1/upload-scans/{scan_id}/start",
                           json={"pack": "EVERYTHING", "style": "tokenize"},
                           headers=NAMED).status_code == 200
        run_worker()
        preview = client.get(f"/v1/upload-scans/{scan_id}/preview", headers=NAMED).json()
        assert preview["rows"][0]["after"] == "[EMAIL ADDRESS tok_…]"  # no token made yet
        vault = api.app.state.uploads.redactions.vault
        token = tokenize(vault, "EMAIL", EMAIL, "test")

        body = {"token": token, "reason": "support case 12"}
        admin = client.post("/v1/detokenize", json=body, headers=NAMED)
        assert (admin.status_code, admin.json()["detail"]) == (403, "permission_required")
        dpo = {"X-API-Key": DPO_KEY, "X-PII-CSRF": "1"}
        answer = client.post("/v1/detokenize", json=body, headers=dpo)
        assert answer.status_code == 200 and answer.json()["value"] == EMAIL
        assert client.post("/v1/detokenize", json={"token": token, "reason": ""},
                           headers=dpo).status_code == 422
        missing = client.post("/v1/detokenize", json={**body, "token": "tok_X"}, headers=dpo)
        assert missing.status_code == 404
        with vault.engine.connect() as conn:
            results = [r.result for r in conn.execute(sa.select(vault_mod.audit))]
        assert results == ["ok", "token_not_found"]

        # Erasure is for admins; the dpo here is a viewer.
        erase = {"entity": "EMAIL", "value": EMAIL, "reason": "erasure request 7"}
        assert client.post("/v1/vault/erase", json=erase, headers=dpo).status_code == 403
        assert client.post("/v1/vault/erase", json=erase, headers=NAMED).json()["erased"] == 1
        assert client.post("/v1/detokenize", json=body, headers=dpo).status_code == 404


# gap T26c
def test_without_a_vault_tokenize_is_refused_everywhere(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, vault=False) as client:
        assert "tokenize" not in client.get("/v1/limits", headers=NAMED).json()["styles"]
        scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
        upload(client, scan_id, "n.txt", f"Email: {EMAIL}\n".encode())
        refused = client.post(f"/v1/upload-scans/{scan_id}/start",
                              json={"pack": "EVERYTHING", "style": "tokenize"}, headers=NAMED)
        assert (refused.status_code, refused.json()["detail"]) == (409, "vault_not_configured")
        dpo = {"X-API-Key": DPO_KEY, "X-PII-CSRF": "1"}
        assert client.post("/v1/detokenize", json={"token": "tok_X", "reason": "r"},
                           headers=dpo).status_code == 409


# gap T26c (design decision 7): scheduled SQL copies do not tokenize.
def test_sql_copies_refuse_tokenize():
    from pii_app.jobs.jobs import TransformConfig
    from pii_app.transform.sql_copy import TransformError, check_styles

    for config in (TransformConfig(target_url_secret="t", style="tokenize"),
                   TransformConfig(target_url_secret="t", styles={"EMAIL": "tokenize"})):
        with pytest.raises(TransformError, match="tokenize_not_for_sql_copies"):
            check_styles(config)


# gap T26c
def test_the_commands_detokenize_sweep_and_erase(tmp_path, monkeypatch, capsys):
    from pii_app import cli

    vkey = tmp_path / "vault.key"
    vkey.write_bytes(VKEY)
    vkey.chmod(0o600)
    url = f"sqlite:///{tmp_path / 'vault.db'}"
    for name, value in {"PII_NER_PROVIDER": "none", "PII_VAULT_KEY_FILE": str(vkey),
                        "PII_VAULT_URL": url, "PII_VAULT_RETENTION_DAYS": "30"}.items():
        monkeypatch.setenv(name, value)
    vault = Vault(url, VKEY, 30)
    token = tokenize(vault, "EMAIL", EMAIL, "test")

    def run(*argv, stdin=""):
        monkeypatch.setattr(sys, "argv", ["privacy-scan", *argv])
        monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(stdin))
        with pytest.raises(SystemExit) as done:
            cli.main()
        return done.value.code, capsys.readouterr()

    code, out = run("detokenize", "--token", token, "--reason", "support case 12")
    assert code == 0 and out.out.strip() == EMAIL
    with vault.engine.connect() as conn:
        assert conn.execute(sa.select(vault_mod.audit.c.actor)).scalar().startswith("cli:")
    code, out = run("vault", "sweep")
    assert code == 0 and json.loads(out.out) == {"deleted": 0}
    code, out = run("vault", "erase", "--entity", "EMAIL", "--reason", "erasure 7", stdin=EMAIL + "\n")
    assert code == 0 and json.loads(out.out) == {"erased": 1} and EMAIL not in out.out
    code, out = run("detokenize", "--token", token, "--reason", "after")
    assert code == 2 and "token_not_found" in out.err
    vault.close()


NEW_KEY = bytes(range(32, 64))


# gap T52d: rotation keeps every token and value, under the new key only.
def test_rotation_reencrypts_every_row_and_keeps_the_tokens(vault, tmp_path):
    tokens_before = {tokenize(vault, "EMAIL", f"user{n}@example.org", "test") for n in range(3)}
    with vault.engine.connect() as conn:
        before = {row.token: (row.ciphertext, row.lookup)
                  for row in conn.execute(sa.select(vault_mod.tokens))}
    rows, key_id = vault.rotate(NEW_KEY, "cli:alex", "yearly rotation")
    assert rows == 3
    rotated = Vault(f"sqlite:///{tmp_path / 'vault.db'}", NEW_KEY, 30, clock=vault.clock)
    try:
        assert rotated.key_id == key_id != vault.key_id
        with rotated.engine.connect() as conn:
            after = {row.token: (row.ciphertext, row.lookup, row.key_id)
                     for row in conn.execute(sa.select(vault_mod.tokens))}
        assert set(after) == tokens_before == set(before)
        assert all(after[t][0] != before[t][0] and after[t][1] != before[t][1]
                   and after[t][2] == key_id for t in after)
        for n in range(3):  # the same value finds its old token through the new index
            token = tokenize(rotated, "EMAIL", f"user{n}@example.org", "test")
            assert token in tokens_before
            assert rotated.detokenize(token, "alex", "check") == f"user{n}@example.org"
        # The old key reads nothing any more: refused before any row is read.
        with pytest.raises(VaultError, match="vault_key_mismatch"):
            vault.detokenize(next(iter(tokens_before)), "alex", "check")
        with rotated.engine.connect() as conn:
            audited = conn.execute(sa.select(vault_mod.audit.c.action, vault_mod.audit.c.result)
                                   .where(vault_mod.audit.c.action == "rotate")).all()
        assert [tuple(a) for a in audited] == [("rotate", "rotated:3")]
    finally:
        rotated.close()


# gap T52d: refused, changing nothing.
def test_rotation_refusals(vault, tmp_path):
    token = tokenize(vault, "EMAIL", EMAIL, "test")
    with pytest.raises(VaultError, match="vault_key_unchanged"):
        vault.rotate(VKEY, "cli:alex", "again")
    with pytest.raises(VaultError, match="reason_required"):
        vault.rotate(NEW_KEY, "cli:alex", " ")
    wrong = Vault(f"sqlite:///{tmp_path / 'vault.db'}", bytes(32), 30)  # not this vault's key
    try:
        with pytest.raises(VaultError, match="vault_key_mismatch"):
            wrong.rotate(NEW_KEY, "cli:alex", "mistake")
    finally:
        wrong.close()
    assert vault.detokenize(token, "alex", "still readable") == EMAIL


def test_the_rotate_command(tmp_path, monkeypatch, capsys):
    from pii_app import cli

    vkey, new = tmp_path / "vault.key", tmp_path / "new.key"
    vkey.write_bytes(VKEY)
    vkey.chmod(0o600)
    new.write_text(NEW_KEY.hex())
    url = f"sqlite:///{tmp_path / 'vault.db'}"
    for name, value in {"PII_NER_PROVIDER": "none", "PII_VAULT_KEY_FILE": str(vkey),
                        "PII_VAULT_URL": url, "PII_VAULT_RETENTION_DAYS": "30"}.items():
        monkeypatch.setenv(name, value)
    vault = Vault(url, VKEY, 30)
    token = tokenize(vault, "EMAIL", EMAIL, "test")
    vault.close()

    def run():
        monkeypatch.setattr(sys, "argv", ["privacy-scan", "vault", "rotate-key",
                                          "--new-key-file", str(new), "--reason", "yearly"])
        with pytest.raises(SystemExit) as done:
            cli.main()
        return done.value.code, capsys.readouterr()

    new.chmod(0o644)  # readable by others: refused before anything changes
    code, out = run()
    assert code == 2 and "vault_key_insecure" in out.err
    new.chmod(0o600)
    code, out = run()
    assert code == 0 and json.loads(out.out)["rotated"] == 1
    assert token not in out.out + out.err and EMAIL not in out.out + out.err
    rotated = Vault(url, NEW_KEY, 30)
    try:
        assert rotated.detokenize(token, "alex", "check") == EMAIL
    finally:
        rotated.close()


# gap T50b: typing build_vault surfaced a Settings with a URL but no key or retention.
def test_a_vault_url_without_its_key_or_retention_is_refused(tmp_path):
    from pii_app.settings import Settings
    from pii_app.transform.vault import build_vault

    url = f"sqlite:///{tmp_path / 'vault.db'}"
    for settings in (Settings(vault_url=url, vault_retention_days=30),
                     Settings(vault_url=url, vault_key_file=str(tmp_path / "k"))):
        with pytest.raises(VaultError, match="vault_settings_incomplete"):
            build_vault(settings)
    assert build_vault(Settings()) is None


# gap T52d (/review of PR #8): a process still on the old key after a rotation is refused,
# whatever it does, so it never adds rows under that key; a rotation pages through rows; a
# vault from before the active-key row takes its rows' key.
def test_a_process_on_the_old_key_is_refused_after_a_rotation(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(vault_mod, "ROTATE_PAGE", 2)
    url = f"sqlite:///{tmp_path / 'vault.db'}"
    tokens_before = [tokenize(vault, "EMAIL", f"user{n}@example.org", "test") for n in range(5)]
    stale = Vault(url, VKEY, 30)  # e.g. the worker, still running
    rotator = Vault(url, VKEY, 30)
    assert rotator.rotate(NEW_KEY, "cli:alex", "yearly")[0] == 5
    rotator.close()
    with pytest.raises(VaultError, match="vault_key_mismatch"):
        tokenize(stale, "EMAIL", "new.person@example.org", "scan:9")
    with pytest.raises(VaultError, match="vault_key_mismatch"):
        stale.erase("EMAIL", "user1@example.org", "alex", "request 7")
    stale.close()
    rotated = Vault(url, NEW_KEY, 30)
    try:
        assert [rotated.detokenize(t, "alex", "check") for t in tokens_before] == [
            f"user{n}@example.org" for n in range(5)]
        with rotated.engine.connect() as conn:
            assert {row.key_id for row in conn.execute(sa.select(vault_mod.tokens))} == {
                rotated.key_id}
    finally:
        rotated.close()

    old = tmp_path / "old.db"  # rows written before vault_meta existed
    first = Vault(f"sqlite:///{old}", VKEY, 30)
    token = tokenize(first, "EMAIL", EMAIL, "test")
    with first.engine.begin() as conn:
        conn.execute(vault_mod.meta.delete())
    first.close()
    wrong = Vault(f"sqlite:///{old}", NEW_KEY, 30)
    with pytest.raises(VaultError, match="vault_key_mismatch"):
        tokenize(wrong, "EMAIL", EMAIL, "test")
    wrong.close()
    again = Vault(f"sqlite:///{old}", VKEY, 30)
    assert again.detokenize(token, "alex", "check") == EMAIL
    again.close()
