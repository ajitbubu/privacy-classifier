"""Encrypted upload storage (ui eng D6): round trip, tamper detection, permissions,
key handling and deletion."""

import os
import stat
import uuid

import pytest

from pii_app.settings import load_settings
from pii_app.store.storage import (
    CHUNK_BYTES,
    HEADER_BYTES,
    TAG_BYTES,
    EncryptedStorage,
    StorageError,
    load_key,
)

KEY = bytes(range(32))


@pytest.fixture
def storage(tmp_path):
    return EncryptedStorage(tmp_path / "data", KEY)


def put(storage, data, scan_id=None, pieces=1):
    scan_id = scan_id or str(uuid.uuid4())
    with storage.writer(scan_id) as writer:
        step = max(1, len(data) // pieces)
        for i in range(0, len(data), step):
            writer.write(data[i:i + step])
    return writer.result


@pytest.mark.parametrize("size", [0, 1, CHUNK_BYTES - 1, CHUNK_BYTES, CHUNK_BYTES + 1,
                                  3 * CHUNK_BYTES + 17])
def test_round_trip_at_chunk_boundaries(storage, size):
    data = os.urandom(size)
    stored = put(storage, data, pieces=7)
    assert storage.read_all(stored.storage_key) == data
    assert stored.size_bytes == size
    import hashlib
    assert stored.sha256 == hashlib.sha256(data).hexdigest()


# PRD U8
def test_plaintext_never_on_disk(storage, tmp_path):
    marker = b"Email alex@example.com phone 9876543210"
    stored = put(storage, marker * 100)
    raw = (tmp_path / "data" / stored.storage_key).read_bytes()
    assert b"alex@example.com" not in raw


def _file(tmp_path, stored):
    return tmp_path / "data" / stored.storage_key


def test_tampered_byte_is_rejected(storage, tmp_path):
    stored = put(storage, os.urandom(2 * CHUNK_BYTES + 5))
    path = _file(tmp_path, stored)
    data = bytearray(path.read_bytes())
    data[HEADER_BYTES + 10] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(StorageError) as error:
        storage.read_all(stored.storage_key)
    assert error.value.code == "storage_object_corrupt"


def test_truncated_final_chunk_is_rejected(storage, tmp_path):
    stored = put(storage, os.urandom(2 * CHUNK_BYTES + 5))
    path = _file(tmp_path, stored)
    data = path.read_bytes()
    sealed = CHUNK_BYTES + TAG_BYTES
    # Drop the whole last chunk: the remaining final chunk was sealed as "not last".
    path.write_bytes(data[:HEADER_BYTES + 2 * sealed])
    with pytest.raises(StorageError):
        storage.read_all(stored.storage_key)


def test_reordered_chunks_are_rejected(storage, tmp_path):
    stored = put(storage, os.urandom(2 * CHUNK_BYTES + 5))
    path = _file(tmp_path, stored)
    data = path.read_bytes()
    sealed = CHUNK_BYTES + TAG_BYTES
    head, c0, c1, rest = (data[:HEADER_BYTES], data[HEADER_BYTES:HEADER_BYTES + sealed],
                          data[HEADER_BYTES + sealed:HEADER_BYTES + 2 * sealed],
                          data[HEADER_BYTES + 2 * sealed:])
    path.write_bytes(head + c1 + c0 + rest)
    with pytest.raises(StorageError):
        storage.read_all(stored.storage_key)


def test_swapped_objects_are_rejected(storage, tmp_path):
    scan = str(uuid.uuid4())
    a = put(storage, b"first object", scan_id=scan)
    b = put(storage, b"second object", scan_id=scan)
    _file(tmp_path, a).write_bytes(_file(tmp_path, b).read_bytes())
    with pytest.raises(StorageError):
        storage.read_all(a.storage_key)


def test_wrong_key_is_rejected(storage, tmp_path):
    stored = put(storage, b"secret")
    other = EncryptedStorage(tmp_path / "data", bytes(32))
    with pytest.raises(StorageError):
        other.read_all(stored.storage_key)


def test_permissions_are_owner_only(storage, tmp_path):
    stored = put(storage, b"x")
    path = _file(tmp_path, stored)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700


def test_failed_write_leaves_nothing(storage, tmp_path):
    scan = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        with storage.writer(scan) as writer:
            writer.write(b"partial")
            raise RuntimeError("client disconnected")
    assert list((tmp_path / "data" / scan).iterdir()) == []


@pytest.mark.parametrize("key", ["../etc/passwd", "a/b", "x", f"{uuid.uuid4()}/../x"])
def test_malformed_storage_keys_are_refused(storage, key):
    with pytest.raises(StorageError) as error:
        storage.read_all(key)
    assert error.value.code == "storage_key_malformed"


def test_delete_scan_removes_its_objects_only(storage):
    keep, drop = str(uuid.uuid4()), str(uuid.uuid4())
    kept = put(storage, b"keep", scan_id=keep)
    dropped = put(storage, b"drop", scan_id=drop)
    storage.delete_scan(drop)
    assert storage.read_all(kept.storage_key) == b"keep"
    with pytest.raises(StorageError) as error:
        storage.read_all(dropped.storage_key)
    assert error.value.code == "storage_object_missing"
    assert storage.scan_ids() == [keep]


def test_insecure_data_dir_refuses(tmp_path):
    loose = tmp_path / "loose"
    loose.mkdir(mode=0o755)
    os.chmod(loose, 0o755)
    with pytest.raises(StorageError) as error:
        EncryptedStorage(loose, KEY)
    assert error.value.code == "storage_dir_insecure"


def test_key_file_rules(tmp_path):
    with pytest.raises(StorageError) as error:
        load_key(None)
    assert error.value.code == "storage_key_missing"

    hex_key = tmp_path / "key.hex"
    hex_key.write_text(KEY.hex() + "\n")
    os.chmod(hex_key, 0o600)
    assert load_key(str(hex_key)) == KEY

    os.chmod(hex_key, 0o644)
    with pytest.raises(StorageError) as error:
        load_key(str(hex_key))
    assert error.value.code == "storage_key_insecure"

    short = tmp_path / "short"
    short.write_text("abcd")
    os.chmod(short, 0o600)
    with pytest.raises(StorageError) as error:
        load_key(str(short))
    assert error.value.code == "storage_key_invalid"


def test_retention_setting(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.delenv("PII_RETENTION_DAYS", raising=False)
    assert load_settings().retention_days == 7
    monkeypatch.setenv("PII_RETENTION_DAYS", "30")
    assert load_settings().retention_days == 30
    for bad in ("0", "-1", "seven"):
        monkeypatch.setenv("PII_RETENTION_DAYS", bad)
        with pytest.raises(ValueError):
            load_settings()


# --- seekable reader (Wave 3: random access without plaintext on disk) ---------------

def _stored(storage, data: bytes) -> str:
    return put(storage, data).storage_key


@pytest.mark.parametrize("size", [0, 1, CHUNK_BYTES, CHUNK_BYTES + 1, 3 * CHUNK_BYTES + 17])
def test_reader_matches_a_full_read(tmp_path, size):
    storage = EncryptedStorage(tmp_path / "data", KEY)
    data = bytes(i % 251 for i in range(size))
    key = _stored(storage, data)
    with storage.open_reader(key) as reader:
        assert reader.size == size
        assert reader.read() == data
        assert reader.read() == b""


def test_reader_seeks_anywhere(tmp_path):
    import random

    storage = EncryptedStorage(tmp_path / "data", KEY)
    data = bytes(random.Random(7).randrange(256) for _ in range(5 * CHUNK_BYTES + 99))
    key = _stored(storage, data)
    rng = random.Random(11)
    with storage.open_reader(key) as reader:
        for _ in range(200):
            start = rng.randrange(len(data))
            length = rng.randrange(1, 3 * CHUNK_BYTES)
            reader.seek(start)
            assert reader.read(length) == data[start:start + length]
        reader.seek(-10, 2)
        assert reader.read() == data[-10:]


def test_reader_opens_a_workbook_from_encrypted_storage(tmp_path):
    import io as _io

    import openpyxl

    book = openpyxl.Workbook()
    for row in range(5000):
        book.active.append([f"user{row}@example.com", row])
    buffer = _io.BytesIO()
    book.save(buffer)
    storage = EncryptedStorage(tmp_path / "data", KEY)
    key = _stored(storage, buffer.getvalue())
    with storage.open_reader(key) as reader:
        loaded = openpyxl.load_workbook(reader, read_only=True)
        assert next(loaded.active.iter_rows(min_row=4999, max_row=4999, values_only=True)) == (
            "user4998@example.com", 4998)
        loaded.close()


def test_reader_detects_tampering_and_truncation(tmp_path):
    storage = EncryptedStorage(tmp_path / "data", KEY)
    key = _stored(storage, b"x" * (2 * CHUNK_BYTES + 5))
    path = storage.root / key

    blob = bytearray(path.read_bytes())
    blob[HEADER_BYTES + CHUNK_BYTES + TAG_BYTES + 3] ^= 1  # flip a byte in chunk 1
    path.write_bytes(bytes(blob))
    with storage.open_reader(key) as reader:
        assert reader.read(10) == b"x" * 10  # chunk 0 is intact
        reader.seek(CHUNK_BYTES + 1)
        with pytest.raises(StorageError) as error:
            reader.read(1)
        assert error.value.code == "storage_object_corrupt"

    key2 = _stored(storage, b"y" * (2 * CHUNK_BYTES + 5))
    path2 = storage.root / key2
    path2.write_bytes(path2.read_bytes()[:HEADER_BYTES + 2 * (CHUNK_BYTES + TAG_BYTES)])
    with storage.open_reader(key2) as reader:  # the final chunk was dropped
        reader.seek(CHUNK_BYTES + 1)
        with pytest.raises(StorageError):
            reader.read(1)

    with pytest.raises(StorageError) as error:
        storage.open_reader(f"{uuid.uuid4()}/00000000-0000-4000-8000-000000000000")
    assert error.value.code == "storage_object_missing"


# TODOS.md (from /review of PR #1): parser children were handed the storage
# object, and with it the master key. They now get one object's access only.
def test_object_access_reads_its_object_without_the_master_key(storage):
    import pickle

    first, second = put(storage, b"first object"), put(storage, b"second object")
    access = storage.access(first.storage_key)
    assert access.read_all() == b"first object"
    sent = pickle.dumps(access)  # what a child process receives
    assert KEY not in sent and KEY.hex().encode() not in sent
    assert "subkey" not in repr(access) and access.subkey.hex() not in repr(access)

    # One object's subkey opens nothing else.
    other = storage.access(second.storage_key)
    swapped = type(access)(other.path, other.storage_key, access.subkey)
    with pytest.raises(StorageError) as error:
        swapped.read_all()
    assert error.value.code == "storage_object_corrupt"


def test_object_access_is_read_only_unless_new(storage):
    stored = put(storage, b"original")
    with pytest.raises(StorageError) as error:
        storage.access(stored.storage_key).writer()
    assert error.value.code == "storage_object_read_only"

    fresh = storage.new_access(str(uuid.uuid4()))
    with fresh.writer() as writer:
        writer.write(b"written by a child")
    assert writer.result.storage_key == fresh.storage_key
    assert fresh.read_all() == b"written by a child"
    assert storage.read_all(fresh.storage_key) == b"written by a child"


def test_access_to_a_missing_or_damaged_object_fails_with_a_code(storage):
    with pytest.raises(StorageError) as error:
        storage.access(f"{uuid.uuid4()}/{uuid.uuid4()}")
    assert error.value.code == "storage_object_missing"
    stored = put(storage, b"data")
    path = storage.root / stored.storage_key
    path.write_bytes(b"short")
    with pytest.raises(StorageError) as error:
        storage.access(stored.storage_key)
    assert error.value.code == "storage_object_corrupt"
