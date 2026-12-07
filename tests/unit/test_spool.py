"""The encrypted spool a scheduled run reads a large remote file through (gap T116; the scale
plan's S6, infra R9, R39): sealed under a key held only in memory, seekable, removed when done,
and a stream that is shorter or longer than the listed size fails the file. Invented bytes only."""

import glob
import os

import pytest

from pii_app.extract.spool import spooled
from pii_app.schema import ScanError


def chunks(data, size=7):
    return (data[i:i + size] for i in range(0, len(data), size))


def test_the_spool_reads_back_what_was_streamed_and_seeks(tmp_path):
    data = bytes(range(256)) * 1000 + b"name,email\nAsha Rao,asha.rao@example.com\n"
    with spooled(chunks(data, 4096), len(data), 10 ** 9, directory=str(tmp_path)) as reader:
        assert reader.size == len(data) and reader.read() == data
        reader.seek(len(data) - 41)
        assert reader.read(10) == b"name,email"
    assert os.listdir(tmp_path) == []  # removed when done


def test_no_plaintext_is_written_to_disk(tmp_path):
    secret = b"asha.rao@example.com " * 5000
    seen = []
    with spooled(chunks(secret, 1000), len(secret), 10 ** 9, directory=str(tmp_path)) as reader:
        for path in glob.glob(f"{tmp_path}/**/*", recursive=True):
            if os.path.isfile(path):
                seen.append(open(path, "rb").read())
        assert reader.read(9) == b"asha.rao@"
    assert seen and all(b"asha.rao" not in body for body in seen)


@pytest.mark.parametrize("given", [b"x" * 99, b"x" * 101])
def test_a_file_that_changed_since_listing_fails_never_cut_short(tmp_path, given):
    with pytest.raises(ScanError) as error, \
            spooled(chunks(given), 100, 10 ** 9, directory=str(tmp_path)):
        pass
    assert error.value.code == "asset_size_changed"
    assert os.listdir(tmp_path) == []


def test_a_file_over_the_limit_is_refused_before_it_is_read(tmp_path):
    def never():
        raise AssertionError("read")
        yield b""

    with pytest.raises(ScanError) as error, spooled(never(), 101, 100, directory=str(tmp_path)):
        pass
    assert error.value.code == "file_size_limit"


def test_the_spool_directory_is_private(tmp_path):
    with spooled([b"abc"], 3, 10, directory=str(tmp_path)):
        [root] = os.listdir(tmp_path)
        assert root.startswith("pii-spool-")
        assert os.stat(tmp_path / root).st_mode & 0o077 == 0


def test_the_spool_goes_where_pii_spool_dir_says(tmp_path, monkeypatch):
    """gap T116: PII_SPOOL_DIR (a disk, where /tmp is memory) holds the spool; made if missing."""
    place = tmp_path / "spool" / "here"
    monkeypatch.setenv("PII_SPOOL_DIR", str(place))
    data = b"x" * 5000
    with spooled(chunks(data, 1000), len(data), 10 ** 9) as reader:
        assert [p.name.startswith("pii-spool-") for p in place.iterdir()] == [True]
        assert reader.read() == data
    assert list(place.iterdir()) == []
    assert oct(place.stat().st_mode & 0o777) == "0o700"


def test_a_spool_that_cannot_be_written_fails_the_file(tmp_path, monkeypatch):
    """gap T116: a spool folder that cannot be made, or a disk that fills, fails the file as
    spool_unavailable; the connector's own error stays its own."""
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setenv("PII_SPOOL_DIR", str(blocked / "spool"))
    with pytest.raises(ScanError) as error, spooled(chunks(b"x" * 10), 10, 10 ** 9):
        pass
    assert error.value.code == "spool_unavailable"
    monkeypatch.delenv("PII_SPOOL_DIR")

    def full(self, data):
        raise OSError(28, "No space left on device")

    from pii_app.store.storage import ObjectWriter

    monkeypatch.setattr(ObjectWriter, "write", full)
    with pytest.raises(ScanError) as error, \
            spooled(chunks(b"x" * 10), 10, 10 ** 9, directory=str(tmp_path)):
        pass
    assert error.value.code == "spool_unavailable"
    assert [p for p in tmp_path.iterdir() if p.name.startswith("pii-spool-")] == []
    monkeypatch.undo()

    def broken():
        yield b"x" * 5
        raise ConnectionResetError("the source dropped")

    with pytest.raises(ConnectionResetError), \
            spooled(broken(), 10, 10 ** 9, directory=str(tmp_path)):
        pass
