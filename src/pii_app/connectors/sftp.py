"""SFTP servers (gap T11). Needs the `sftp` extra (paramiko).

One asset per regular file under `root`. The change token is size plus
modification time (gap A8), so unchanged files are not downloaded.

Safety:
- The server's host key must be in the `known_hosts_secret` file; unknown or
  changed keys are refused (no trust on first use).
- Authentication is a private key or a password from secret files; no agent,
  no keys from the scanner's home directory.
- Symlinks are never followed, and every path stays under `root`.
- Errors carry fixed codes, never host names, users or paths.
"""

import posixpath
import socket
import stat as stat_mod
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from ..extract.core import MAX_BYTES, READ_BLOCK
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret

CHANNEL_TIMEOUT_SECONDS = 60  # a server that stops answering must not stall every job


class SftpConnector:
    kind = "sftp"

    def __init__(self, host: str, *, username: str, known_hosts_secret: str, root: str = ".",
                 port: int = 22, key_secret: str | None = None,
                 password_secret: str | None = None, include: list[str] | None = None,
                 exclude: list[str] | None = None):
        self.host, self.port, self.username, self.root = host, port, username, root
        self.known_hosts_secret = known_hosts_secret
        self.key_secret, self.password_secret = key_secret, password_secret
        self.selection = Selection(include, exclude)
        self.stats = {"skipped_unsupported": 0, "skipped_symlink": 0, "skipped_unreadable_dir": 0}
        self._client: Any = None
        self._sftp: Any = None

    def sftp(self) -> Any:
        if self._sftp is not None:
            return self._sftp
        try:
            import paramiko
        except ImportError:
            raise SourceError("sftp_extra_missing") from None
        client = paramiko.SSHClient()
        # Through read_secret, so a host key pinned in the UI (web W24) is read from memory.
        known = read_secret(self.known_hosts_secret, "sftp_known_hosts_unreadable")
        try:
            for line in known.splitlines():
                entry = paramiko.hostkeys.HostKeyEntry.from_line(line)
                if entry is not None and entry.key is not None:
                    for name in entry.hostnames:
                        client.get_host_keys().add(name, entry.key.get_name(), entry.key)
        except (paramiko.hostkeys.InvalidHostKey, paramiko.SSHException, ValueError):
            raise SourceError("sftp_known_hosts_unreadable") from None
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        kwargs = {}
        if self.key_secret:
            import io

            text = read_secret(self.key_secret, "sftp_key_unreadable")
            for kind in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
                try:
                    kwargs["pkey"] = kind.from_private_key(io.StringIO(text + "\n"))
                    break
                except (paramiko.SSHException, ValueError):
                    continue
            else:
                raise SourceError("sftp_key_invalid")
        if self.password_secret:
            kwargs["password"] = read_secret(self.password_secret, "sftp_password_unreadable")
        try:
            client.connect(self.host, port=self.port, username=self.username, timeout=15,
                           banner_timeout=15, auth_timeout=15, look_for_keys=False,
                           allow_agent=False, **kwargs)
            self._sftp = client.open_sftp()
            self._sftp.get_channel().settimeout(CHANNEL_TIMEOUT_SECONDS)
        except paramiko.BadHostKeyException:
            client.close()
            raise SourceError("sftp_host_key_mismatch") from None
        except paramiko.AuthenticationException:
            client.close()
            raise SourceError("sftp_auth_failed") from None
        except paramiko.SSHException:
            client.close()  # includes an unknown host key (RejectPolicy)
            raise SourceError("sftp_host_key_unknown_or_ssh_error") from None
        except (OSError, socket.timeout):
            client.close()
            raise SourceError("sftp_unreachable") from None
        self._client = client
        return self._sftp

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
        self._client = self._sftp = None

    def _lost(self) -> bool:
        """The connection is gone (paramiko then raises a plain OSError)."""
        channel = self._sftp.get_channel() if self._sftp is not None else None
        return channel is None or channel.closed

    def _root(self) -> str:
        import paramiko

        sftp = self.sftp()
        try:
            root = sftp.normalize(self.root)
            if not stat_mod.S_ISDIR(sftp.lstat(root).st_mode):
                raise SourceError("source_root_missing")
        except (paramiko.SSHException, EOFError, socket.timeout):
            raise SourceError("sftp_connection_lost") from None
        except OSError:
            raise SourceError("sftp_connection_lost" if self._lost()
                              else "source_root_missing") from None
        return cast(str, root)

    def list_assets(self) -> Iterator[AssetRef]:
        import paramiko

        root = self._root()
        sftp = self.sftp()
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                entries = sorted(sftp.listdir_attr(directory), key=lambda e: e.filename)
            except (paramiko.SSHException, EOFError, socket.timeout):
                raise SourceError("sftp_connection_lost") from None
            except OSError:
                if directory == root:  # nothing could be listed: not an empty source
                    raise SourceError("source_root_unreadable") from None
                self.stats["skipped_unreadable_dir"] += 1
                continue
            for entry in entries:
                path = posixpath.join(directory, entry.filename)
                mode = entry.st_mode or 0
                if stat_mod.S_ISLNK(mode):
                    self.stats["skipped_symlink"] += 1
                    continue
                if stat_mod.S_ISDIR(mode):
                    pending.append(path)
                    continue
                if not stat_mod.S_ISREG(mode):
                    continue
                relative = posixpath.relpath(path, root)
                if not self.selection.wanted(relative, self.stats):
                    continue
                metadata = {"size_bytes": entry.st_size}
                if entry.st_mtime is not None:  # unknown: never stored as 1970
                    metadata["modified_ms"] = int(entry.st_mtime) * 1000
                yield AssetRef(locator=relative, filename=entry.filename,
                               digest=f"{entry.st_size}:{metadata.get('modified_ms', '')}",
                               metadata=metadata)

    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        with self._opened(ref) as handle:
            return cast(bytes, handle.read(MAX_BYTES + 1))

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T116: a file past MAX_BYTES a block at a time, for the encrypted spool
        (jobs/files.py), with read's checks; the spool fails it if its size changed."""
        with self._opened(ref) as handle:
            while chunk := handle.read(READ_BLOCK):
                yield cast(bytes, chunk)

    @contextmanager
    def _opened(self, ref: AssetRef) -> Iterator[Any]:
        root = self._root()
        path = posixpath.normpath(posixpath.join(root, ref.locator))
        if not path.startswith(root.rstrip("/") + "/"):
            raise AssetReadError("path_outside_root")
        import paramiko

        sftp = self.sftp()
        try:
            if stat_mod.S_ISLNK(sftp.lstat(path).st_mode):
                raise AssetReadError("symlink_not_followed")
            # The server's own resolution: catches a folder above the file that was
            # swapped for a link after listing.
            if not sftp.normalize(path).startswith(root.rstrip("/") + "/"):
                raise AssetReadError("path_outside_root")
            with sftp.open(path, "rb") as handle:
                yield handle
        except (paramiko.SSHException, EOFError, socket.timeout):
            # The connection is gone: every later read would fail the same way,
            # so the run ends as failed instead of marking each file.
            raise SourceError("sftp_connection_lost") from None
        except OSError as exc:
            if self._lost():
                raise SourceError("sftp_connection_lost") from None
            if isinstance(exc, FileNotFoundError):
                raise AssetReadError("asset_vanished") from None
            if isinstance(exc, PermissionError):
                raise AssetReadError("permission_denied") from None
            raise AssetReadError("read_failed") from None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
