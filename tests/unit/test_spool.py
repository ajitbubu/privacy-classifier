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
