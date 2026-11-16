"""SFTP servers (plan T11). Needs the `sftp` extra (paramiko).

One asset per regular file under `root`. The change token is size plus
modification time (plan A8), so unchanged files are not downloaded.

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

from ..extract import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret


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
        self._client = None
        self._sftp = None

    def sftp(self):
        if self._sftp is not None:
            return self._sftp
        try:
            import paramiko
        except ImportError:
            raise SourceError("sftp_extra_missing") from None
        client = paramiko.SSHClient()
        try:
            client.load_host_keys(self.known_hosts_secret)
        except OSError:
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

    def _root(self) -> str:
        sftp = self.sftp()
        try:
            root = sftp.normalize(self.root)
            if not stat_mod.S_ISDIR(sftp.lstat(root).st_mode):
                raise SourceError("source_root_missing")
        except OSError:
            raise SourceError("source_root_missing") from None
        return root

    def list_assets(self) -> Iterator[AssetRef]:
        root = self._root()
        sftp = self.sftp()
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                entries = sorted(sftp.listdir_attr(directory), key=lambda e: e.filename)
            except OSError:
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
                modified_ms = int(entry.st_mtime or 0) * 1000
                yield AssetRef(locator=relative, filename=entry.filename,
                               digest=f"{entry.st_size}:{modified_ms}",
                               metadata={"size_bytes": entry.st_size, "modified_ms": modified_ms})

    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        root = self._root()
        path = posixpath.normpath(posixpath.join(root, ref.locator))
        if not path.startswith(root.rstrip("/") + "/"):
            raise AssetReadError("path_outside_root")
        sftp = self.sftp()
        try:
            if stat_mod.S_ISLNK(sftp.lstat(path).st_mode):
                raise AssetReadError("symlink_not_followed")
            with sftp.open(path, "rb") as handle:
                return handle.read(MAX_BYTES + 1)
        except FileNotFoundError:
            raise AssetReadError("asset_vanished") from None
        except PermissionError:
            raise AssetReadError("permission_denied") from None
        except OSError:
            raise AssetReadError("read_failed") from None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
