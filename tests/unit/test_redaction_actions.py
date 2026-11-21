"""Hash, pseudonymize and generalize redaction styles (gap T26a; plan R-POL-2, R-POL-3):
what each writes, that hash and pseudonymize are the same for the same value and key,
that they are refused without a key, that the key is never printed or stored, and that
the service, the preview and the API carry them. Invented values only."""

import hashlib
import hmac
import json
import pickle

import pytest
from fastapi.testclient import TestClient
from test_redaction_service import approve, scanned
from test_upload_api import KEY as API_KEY
from test_upload_api import run_worker, upload
from test_worker import env  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.audit.keys import KeyConfigError, PseudonymKey, load_pseudonym_key
from pii_app.extract.core import extract_documents
from pii_app.pipeline import Pipeline
from pii_app.settings import load_settings
from pii_app.store import store as store_mod
from pii_app.store.store import canonical_position
from pii_app.transform.redact import (
    DEFAULT_OPTIONS,
    GENERALIZED,
    KEYED_STYLES,
    STYLES,
    VAULT_STYLES,
    RedactionError,
    Span,
    StyleOptions,
    generalized,
    mask,
    merge_spans,
    redact_txt,
    rescan,
    style_options,
)
from pii_app.transform.redaction_service import RedactionService

KEY = PseudonymKey(bytes(range(32)))
OTHER_KEY = PseudonymKey(bytes(range(1, 33)))
EMAIL = "alex.morgan@example.com"
NAMED = {"X-API-Key": API_KEY, "X-PII-CSRF": "1"}


def _mac(identity: str, key: bytes = KEY) -> str:
    return hmac.new(bytes(key), b"pii-app/redaction-pseudonym/v1\x00" + identity.encode(),
                    hashlib.sha256).hexdigest()


# gap T26a
def test_hash_is_the_keyed_mac_of_the_normalized_value():
    assert mask(EMAIL, "EMAIL", "hash", key=KEY) == _mac(EMAIL)[:16]
    # The same value written another way, in another file or scan: the same output.
    assert mask("Alex.Morgan@Example.COM", "EMAIL", "hash", key=KEY) == _mac(EMAIL)[:16]
    assert mask("+91 98765 43210", "PHONE", "hash", key=KEY) == mask(
        "+91-98765-43210", "PHONE", "hash", key=KEY)
    # Another value or another key: another output.
    assert mask("sam.lee@example.org", "EMAIL", "hash", key=KEY) != _mac(EMAIL)[:16]
    assert mask(EMAIL, "EMAIL", "hash", key=OTHER_KEY) == _mac(EMAIL, OTHER_KEY)[:16] != _mac(EMAIL)[:16]
    # The options of other styles do not change it.
    every = StyleOptions("X", True, "angle", "title", 2, "start")
    assert mask(EMAIL, "EMAIL", "hash", every, 7, KEY) == _mac(EMAIL)[:16]


# gap T26a
def test_pseudonymize_is_the_label_with_a_code_of_the_same_mac():
    code = _mac(EMAIL)[:12].upper()
    assert mask(EMAIL, "EMAIL", "pseudonymize", key=KEY) == f"[EMAIL ADDRESS {code}]"
    options = StyleOptions(label_brackets="angle", label_case="title",
                           label_text=(("PERSON", "Staff"),), label_numbered=True)
    assert mask(EMAIL, "EMAIL", "pseudonymize", options, 3, KEY) == f"<Email Address {code}>"
    name = mask("Alex Morgan", "PERSON", "pseudonymize", options, 3, KEY)
    assert name.startswith("<Staff ") and name.endswith(">") and " 3" not in name
    # The data type is not part of the code: one value found as two types still joins.
    account = mask("4471 2290 1183", "ACCOUNT_IDENTIFIER", "pseudonymize", key=KEY)
    bank = mask("4471 2290 1183", "BANK_ACCOUNT", "pseudonymize", key=KEY)
    assert account.split()[-1] == bank.split()[-1]


# gap T26a: without a key the two styles fail; they never fall back to another style.
def test_keyed_styles_are_refused_without_a_key():
    assert KEYED_STYLES == ("hash", "pseudonymize") and set(KEYED_STYLES) < set(STYLES)
    for style in KEYED_STYLES:
        for key in (b"", PseudonymKey(b"")):
            with pytest.raises(RedactionError) as error:
                mask(EMAIL, "EMAIL", style, DEFAULT_OPTIONS, None, key)
            assert error.value.code == "pseudonym_key_missing"
    with pytest.raises(RedactionError) as error:
        redact_txt(f"Email: {EMAIL}\n".encode(), [Span("text", 7, 7 + len(EMAIL), "EMAIL", "hash")])
    assert error.value.code == "pseudonym_key_missing"
    # The other styles need none (tokenize needs a vault token instead: gap T26c).
    for style in set(STYLES) - set(KEYED_STYLES) - set(VAULT_STYLES):
        assert mask(EMAIL, "EMAIL", style)


# gap T26a
@pytest.mark.parametrize("value, entity, expected", [
    ("12/03/1987", "DATE_OF_BIRTH", "1987"),
    ("3 March 2019", "PRIVATE_DATE", "2019"),
    ("12/03/87", "DATE_OF_BIRTH", None),            # no four-digit year
    ("2019 to 2021", "PRIVATE_DATE", None),          # two years
    ("34", "AGE", "30-39"), ("9", "AGE", "0-9"), ("90", "AGE", "90+"), ("104", "AGE", "90+"),
    ("thirty", "AGE", None),
    ("LS1 1AP", "POSTAL_CODE", "LS1 ***"), ("110001", "POSTAL_CODE", "110***"),
    ("1234", "POSTAL_CODE", None),                   # nothing would be hidden worth the name
    ("10.20.30.44", "IP_ADDRESS", "10.20.30.0"),
    ("2001:db8::1", "IP_ADDRESS", None), ("10.20.30", "IP_ADDRESS", None),
    ("Alex Morgan", "PERSON", None), (EMAIL, "EMAIL", None),
])
def test_generalize_writes_a_coarser_value_or_the_label(value, entity, expected):
    assert generalized(value, entity) == expected
    written = mask(value, entity, "generalize")
    if expected is None:  # no coarser form: the label, never the value
        assert written == mask(value, entity, "label") and value not in written
    else:
        assert written == expected and entity in GENERALIZED
    # Numbering belongs to the label style only.
    assert mask(value, entity, "generalize", StyleOptions(label_numbered=True), 4) == written


# gap T26a: the key is never printed, never part of the stored options.
def test_the_key_is_hidden_and_never_a_style_option():
    assert "PseudonymKey(<hidden>)" == repr(KEY) == str(KEY) == f"{KEY}"
    span = Span("text", 0, 4, "EMAIL", "hash", key=KEY)
    assert "\\x00\\x01" not in repr(span) and "<hidden>" in repr(span)
    assert "key" not in StyleOptions._fields
    with pytest.raises(RedactionError):
        style_options({"key": "00" * 32})
    # Spans reach the writer's child process pickled, with the key. (The bytes unpickled
    # here are the ones this test just made, as between the service and its own child.)
    copy = pickle.loads(pickle.dumps(span))
    assert isinstance(copy.key, PseudonymKey) and copy.key == KEY
    [merged] = merge_spans([dict(locus="text", locus_start=0, locus_end=4, entity="EMAIL",
                                 decision="redact", style="hash")], bytes(KEY))
    assert merged.key == KEY and "<hidden>" in repr(merged)
    assert merge_spans([dict(locus="text", locus_start=0, locus_end=4, entity="EMAIL",
                             decision="redact", style="hash")])[0].key == b""


# gap T26a
def test_the_key_file_is_32_bytes_owner_only_or_refused(tmp_path, monkeypatch):
    assert load_pseudonym_key(None) is None and load_pseudonym_key("") is None
    path = tmp_path / "pseudonym.key"
    path.write_bytes(bytes(range(32)))
    path.chmod(0o600)
    assert load_pseudonym_key(str(path)) == KEY and isinstance(load_pseudonym_key(str(path)), PseudonymKey)
    path.write_text(bytes(range(32)).hex() + "\n")
    assert load_pseudonym_key(str(path)) == KEY

    def code():
        with pytest.raises(KeyConfigError) as error:
            load_pseudonym_key(str(path))
        return error.value.code

    path.chmod(0o640)
    assert code() == "pseudonym_key_insecure"
    path.chmod(0o600)
    for bad in (b"short", b"zz" * 32, bytes(31), ("ab" * 31).encode()):
        path.write_bytes(bad)
        assert code() == "pseudonym_key_invalid"
    path.unlink()
    assert code() == "pseudonym_key_unreadable"  # configured but missing: never "no key"

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.delenv("PII_PSEUDONYM_KEY_FILE", raising=False)
    assert load_settings().pseudonym_key_file is None
    monkeypatch.setenv("PII_PSEUDONYM_KEY_FILE", str(path))
    assert load_settings().pseudonym_key_file == str(path)


LABELLED = (f"Name: Alex Morgan\nEmail: {EMAIL}\nPassport number: L7088743\n"
            "Account number: 4471 2290 1183\nDate of birth: 12/03/1987\n").encode()


# gap T26a: a hash after "Passport number:" reads as a passport number to the rules, so these
# styles are checked by position (the masked form is all that is there), not re-scanned.
@pytest.mark.parametrize("style", ["hash", "pseudonymize", "generalize"])
def test_the_new_styles_verify_on_labelled_fields(style):
    spans = set()
    for document in extract_documents(LABELLED, "a.txt", ocr=False):
        for finding in Pipeline().scan_document(document):
            locus, start, end = canonical_position(finding.anchor.path, finding.start, finding.end)
            spans.add(Span(locus, start, end, finding.entity, style, key=KEY))
    assert {s.entity for s in spans} >= {"EMAIL", "PASSPORT", "DATE_OF_BIRTH"}
    redacted = redact_txt(LABELLED, sorted(spans))
    out = redacted.data.decode()
    assert redacted.masked == len(spans)
    for raw in (EMAIL, "L7088743", "4471 2290 1183", "12/03"):
        assert raw not in out
    assert ("1987" in out) == (style == "generalize")  # the year, and only then
    rescan(redacted, extract_documents(redacted.data, "a.txt", ocr=False),
           Pipeline().scan_document)


# gap T26a: the same value gets the same output in two files of two scans.
def test_the_service_writes_the_same_hash_in_every_file(env):  # noqa: F811
    store, storage = env
    outputs = []
    for contents in (f"Email: {EMAIL}\n".encode(), f"Please write to {EMAIL.upper()} soon.\n".encode()):
        scan_id = scanned(store, storage, [contents])
        service = RedactionService(store, storage, Pipeline(), pseudonym_key=KEY)
        approve(service, store, scan_id, style="hash")
        service.run_once()
        [file] = service.outputs(scan_id)["files"]
        assert (file["status"], file["reason_code"]) == ("verified", None)
        outputs.append(b"".join(service.open_output(scan_id, file["scan_file_id"])[1]).decode())
    assert outputs == [f"Email: {_mac(EMAIL)[:16]}\n", f"Please write to {_mac(EMAIL)[:16]} soon.\n"]

    # A worker without the key says so for the file; nothing is written in another style.
    scan_id = scanned(store, storage, [f"Email: {EMAIL}\n".encode()])
    service = RedactionService(store, storage, Pipeline())
    approve(service, store, scan_id, style="pseudonymize")
    service.run_once()
    [file] = service.outputs(scan_id)["files"]
    assert (file["status"], file["reason_code"]) == ("not_redacted", "pseudonym_key_missing")


def _client(monkeypatch, tmp_path, pseudonym_key: bool):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    api_keys = tmp_path / "api-keys.json"
    api_keys.write_text(json.dumps({hashlib.sha256(API_KEY.encode()).hexdigest(): "alex"}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_STORE_URL": url,
                        "PII_DATA_DIR": str(tmp_path / "data"),
                        "PII_STORAGE_KEY_FILE": str(key_file), "PII_HMAC_KEYRING": str(keyring),
                        "PII_API_KEYS_FILE": str(api_keys), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PII_PSEUDONYM_KEY_FILE", raising=False)
    if pseudonym_key:
        path = tmp_path / "pseudonym.key"
        path.write_bytes(bytes(KEY))
        path.chmod(0o600)
        monkeypatch.setenv("PII_PSEUDONYM_KEY_FILE", str(path))
    return TestClient(api.app)


def _scanned(client, style="label"):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    assert upload(client, scan_id, "notes.txt", f"Email: {EMAIL}\nAge: 34\n".encode()).status_code == 201
    started = client.post(f"/v1/upload-scans/{scan_id}/start",
                          json={"pack": "EVERYTHING", "style": style}, headers=NAMED)
    assert started.status_code == 200, started.text
    run_worker()
    return scan_id


# gap T26a
def test_the_api_previews_the_keyed_styles_when_a_key_is_configured(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, pseudonym_key=True) as client:
        # gap T26b: the server says which styles it can write.
        assert client.get("/v1/limits", headers=NAMED).json()["styles"] == [
            style for style in STYLES if style not in VAULT_STYLES]  # no vault here
        scan_id = _scanned(client, style="hash")
        # web K1: Preview never shows output derived from the value (a code someone with the
        # key could check a guess against); it shows the label. The written copy is unchanged.
        for style in ("hash", "pseudonymize"):
            body = client.get(f"/v1/upload-scans/{scan_id}/preview", params={"style": style},
                              headers=NAMED).json()
            rows = {row["entity"]: row for row in body["rows"]}
            assert rows["EMAIL"]["after"] == "[EMAIL ADDRESS]" and rows["EMAIL"]["style"] == style
            text = json.dumps(body)
            assert EMAIL not in text and bytes(KEY).hex() not in text and _mac(EMAIL)[:12] not in text
        # A per-type choice: ages as a band, the rest hashed (the scan's style).
        put = client.put(f"/v1/upload-scans/{scan_id}/decisions/types/AGE",
                         json={"decision": "redact", "style": "generalize"}, headers=NAMED)
        assert put.status_code == 200, put.text
        rows = {row["entity"]: row for row in client.get(
            f"/v1/upload-scans/{scan_id}/preview", headers=NAMED).json()["rows"]}
        assert rows["AGE"]["after"] == "[AGE]" and rows["EMAIL"]["after"] == "[EMAIL ADDRESS]"


# gap T26a: no key, no keyed style, at every place a style is accepted.
def test_the_api_refuses_the_keyed_styles_without_a_key(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, pseudonym_key=False) as client:
        # gap T26b
        assert client.get("/v1/limits", headers=NAMED).json()["styles"] == [
            style for style in STYLES if style not in KEYED_STYLES + VAULT_STYLES]
        draft = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
        assert upload(client, draft, "notes.txt", f"Email: {EMAIL}\n".encode()).status_code == 201
        refused = client.post(f"/v1/upload-scans/{draft}/start",
                              json={"pack": "EVERYTHING", "style": "hash"}, headers=NAMED)
        assert (refused.status_code, refused.json()["detail"]) == (409, "pseudonym_key_not_configured")

        scan_id = _scanned(client)
        occurrence = client.get(f"/v1/upload-scans/{scan_id}/preview",
                                headers=NAMED).json()["rows"][0]["occurrence_id"]
        hashes = client.get(f"/v1/upload-scans/{scan_id}/preview", headers=NAMED).json()["hashes"]
        for style in KEYED_STYLES:
            calls = [
                client.get(f"/v1/upload-scans/{scan_id}/preview", params={"style": style},
                           headers=NAMED),
                client.put(f"/v1/upload-scans/{scan_id}/decisions/types/EMAIL",
                           json={"decision": "redact", "style": style}, headers=NAMED),
                client.put(f"/v1/upload-scans/{scan_id}/decisions/findings/{occurrence}",
                           json={"decision": "redact", "style": style}, headers=NAMED),
                client.post(f"/v1/upload-scans/{scan_id}/approve",
                            json={"style": style, "hashes": hashes, "confirm": True},
                            headers=NAMED),
            ]
            assert [(c.status_code, c.json()["detail"]) for c in calls] == [
                (409, "pseudonym_key_not_configured")] * 4
        # Generalize needs no key.
        body = client.get(f"/v1/upload-scans/{scan_id}/preview", params={"style": "generalize"},
                          headers=NAMED)
        assert body.status_code == 200 and body.json()["rows"][0]["after"] == "[EMAIL ADDRESS]"
        assert client.get(f"/v1/upload-scans/{scan_id}/preview", params={"style": "rot13"},
                          headers=NAMED).status_code == 422
