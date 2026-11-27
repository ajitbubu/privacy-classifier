"""web W20 (PRD U6): an object that arrives in pieces over several requests. Each whole block
is sealed as it arrives, a broken request keeps only whole blocks, and the finished object is
exactly what one streamed write makes."""

import hashlib
import os
import uuid

import pytest

from pii_app.store.storage import (
    CHUNK_BYTES,
    HEADER_BYTES,
    EncryptedStorage,
    StorageError,
)

KEY = bytes(range(32))


@pytest.fixture
def storage(tmp_path):
    return EncryptedStorage(tmp_path / "data", KEY)


def send(storage, key, size, data):
    with storage.upload_appender(key, size) as appender:
        appender.write(data)
        stored = appender.finish() if appender.offset == size else None
        return appender.offset, stored


@pytest.mark.parametrize("size", [1, CHUNK_BYTES - 1, CHUNK_BYTES, CHUNK_BYTES + 1,
                                  3 * CHUNK_BYTES, 3 * CHUNK_BYTES + 17])
@pytest.mark.parametrize("pieces", [1, 3])
def test_pieces_make_the_same_object_as_one_write(storage, size, pieces):
    data = os.urandom(size)
    key = storage.begin_upload(str(uuid.uuid4()))
    step = -(-size // pieces)
    offset, stored = 0, None
    while stored is None:
        # Each piece is whole blocks except the last, as the browser sends them.
        end = min(size, offset + max(CHUNK_BYTES, step // CHUNK_BYTES * CHUNK_BYTES))
        offset, stored = send(storage, key, size, data[offset:end])
    assert (stored.size_bytes, stored.sha256) == (size, hashlib.sha256(data).hexdigest())
    assert storage.read_all(key) == data
    with storage.open_reader(key) as reader:
        assert reader.size == size
    with storage.writer(str(uuid.uuid4())) as writer:
        writer.write(data)
    one_write = storage._path(writer.result.storage_key).stat().st_size
    assert storage._path(key).stat().st_size == one_write


def test_a_piece_cut_short_keeps_its_whole_blocks_only(storage):
    size = 4 * CHUNK_BYTES + 5
    data = os.urandom(size)
    key = storage.begin_upload(str(uuid.uuid4()))
    # The connection drops after a block and a half: the half is never written.
    offset, _ = send(storage, key, size, data[:CHUNK_BYTES + CHUNK_BYTES // 2])
    assert offset == storage.upload_offset(key, size) == CHUNK_BYTES
    # A block left half written on disk (the process died mid-write) is cut off on resume.
    part = storage._path(key).with_name(f".{key.split('/')[1]}.part")
    with open(part, "ab") as handle:
        handle.write(b"\x00" * 100)
    assert storage.upload_offset(key, size) == CHUNK_BYTES
    offset, stored = send(storage, key, size, data[CHUNK_BYTES:])
    assert offset == size
    assert storage.read_all(key) == data
    assert stored.sha256 == hashlib.sha256(data).hexdigest()


def test_no_plaintext_reaches_the_disk(storage, tmp_path):
    marker = b"alex.morgan@example.com " * 4000
    key = storage.begin_upload(str(uuid.uuid4()))
    send(storage, key, len(marker) + 10, marker)  # not finished: only the .part exists
    for path in (tmp_path / "data").rglob("*"):
        if path.is_file():
            assert b"alex.morgan" not in path.read_bytes()
            assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_one_appender_at_a_time(storage):
    key = storage.begin_upload(str(uuid.uuid4()))
    with storage.upload_appender(key, 10):
        with pytest.raises(StorageError) as busy:
            with storage.upload_appender(key, 10):
                pass
    assert busy.value.code == "upload_busy"


def test_more_than_the_size_is_refused(storage):
    key = storage.begin_upload(str(uuid.uuid4()))
    with storage.upload_appender(key, 10) as appender:
        with pytest.raises(StorageError) as over:
            appender.write(b"x" * 11)
        with pytest.raises(StorageError) as early:
            appender.finish()
    assert (over.value.code, early.value.code) == ("upload_exceeds_size", "upload_incomplete")


def test_a_finished_or_discarded_upload_cannot_be_added_to(storage):
    key = storage.begin_upload(str(uuid.uuid4()))
    send(storage, key, 3, b"abc")
    with pytest.raises(StorageError) as finished:
        storage.upload_appender(key, 3)
    assert finished.value.code == "upload_part_missing"
    other = storage.begin_upload(str(uuid.uuid4()))
    storage.discard_upload(other)
    storage.discard_upload(other)  # missing is fine
    with pytest.raises(StorageError) as gone:
        storage.upload_offset(other, 3)
    assert gone.value.code == "upload_part_missing"


def test_a_tampered_block_fails_the_finish(storage):
    size = 2 * CHUNK_BYTES + 1
    key = storage.begin_upload(str(uuid.uuid4()))
    send(storage, key, size, os.urandom(2 * CHUNK_BYTES))
    part = storage._path(key).with_name(f".{key.split('/')[1]}.part")
    raw = bytearray(part.read_bytes())
    raw[HEADER_BYTES + 3] ^= 1
    part.write_bytes(bytes(raw))
    with pytest.raises(StorageError) as corrupt:
        send(storage, key, size, b"z")
    assert corrupt.value.code == "storage_object_corrupt"
    assert not storage._path(key).exists()  # never named


def test_the_object_is_bound_to_its_key(storage):
    """The part's subkey comes from its own storage key, as every object's does."""
    scan_id = str(uuid.uuid4())
    key = storage.begin_upload(scan_id)
    send(storage, key, 5, b"hello")
    other = f"{scan_id}/{uuid.uuid4()}"
    os.replace(storage._path(key), storage._path(other))
    with pytest.raises(StorageError):
        storage.read_all(other)
