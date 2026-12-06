"""S3 and S3-compatible object stores (gap T11). Needs the `s3` extra (boto3).

One asset per object under `bucket`/`prefix`. The change token is the object's
ETag plus size and last-modified time (gap A8), so unchanged objects are not
downloaded. Objects over the extraction size limit fail without downloading.

Credentials: a secret file holding JSON {"access_key_id", "secret_access_key",
"session_token"?}, or none to use boto3's default chain (instance or pod role).
`endpoint_url` points at an S3-compatible store (MinIO, Ceph). boto3 retries
throttling (503 SlowDown) itself with adaptive back-off. Errors carry fixed
codes, never keys, URLs or credentials.
"""

import json
from collections.abc import Iterator
from typing import Any, cast

from ..extract.core import MAX_BYTES, READ_BLOCK
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret

_DENIED = {"AccessDenied", "403", "InvalidAccessKeyId", "SignatureDoesNotMatch",
           "ExpiredToken", "InvalidToken"}


def _code(exc: Exception) -> str:
    return str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))


class S3Connector:
    kind = "s3"

    def __init__(self, bucket: str, prefix: str = "", *, region: str | None = None,
                 endpoint_url: str | None = None, credentials_secret: str | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 client: Any = None):
        # A prefix names a folder: "exports" and "exports/" both mean "exports/",
        # so locators stay "a.csv" (as before) and "exportsX.txt" is not in it.
        self.bucket = bucket
        self.prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
        self.region, self.endpoint_url = region, endpoint_url
        self.credentials_secret = credentials_secret
        self.selection = Selection(include, exclude)
        self.stats = {"skipped_unsupported": 0}
        self._client = client

    def client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import boto3
            from botocore.config import Config
        except ImportError:
            raise SourceError("s3_extra_missing") from None
        kwargs = {}
        if self.credentials_secret:
            try:
                creds = json.loads(read_secret(self.credentials_secret, "s3_credentials_unreadable"))
                kwargs = {"aws_access_key_id": creds["access_key_id"],
                          "aws_secret_access_key": creds["secret_access_key"],
                          "aws_session_token": creds.get("session_token")}
            except (ValueError, KeyError, TypeError):
                raise SourceError("s3_credentials_invalid") from None
        self._client = boto3.client(
            "s3", region_name=self.region, endpoint_url=self.endpoint_url,
            config=Config(retries={"mode": "adaptive", "max_attempts": 8},
                          connect_timeout=10, read_timeout=60), **kwargs)
        return self._client

    def list_assets(self) -> Iterator[AssetRef]:
        client = self.client()  # fails with s3_extra_missing before botocore is imported
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            pages = client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=self.prefix)
            for page in pages:
                for item in page.get("Contents", []):
                    key = item["Key"]
                    if key.endswith("/"):
                        continue  # folder marker
                    # Exactly the key after the prefix: no normalising, so two keys
                    # never share a locator, and prefix + locator is the key again.
                    relative = key[len(self.prefix):]
                    if not self.selection.wanted(relative, self.stats):
                        continue
                    modified_ms = int(item["LastModified"].timestamp() * 1000)
                    yield AssetRef(
                        locator=relative, filename=relative.rsplit("/", 1)[-1],
                        digest=f"{item.get('ETag', '').strip(chr(34))}:{item['Size']}:{modified_ms}",
                        # No key here: metadata is stored, and the key can hold personal
                        # data that the masked locator does not show.
                        metadata={"size_bytes": item["Size"], "modified_ms": modified_ms},
                    )
        except ClientError as exc:
            code = _code(exc)
            if code == "NoSuchBucket":
                raise SourceError("s3_bucket_missing") from None
            if code in _DENIED:
                raise SourceError("s3_access_denied") from None
            raise SourceError("s3_list_failed") from None
        except BotoCoreError:
            raise SourceError("s3_unreachable") from None

    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        client = self.client()
        from botocore.exceptions import BotoCoreError, ClientError

        etag = ref.digest.split(":", 1)[0]  # gap T120: only the version listed, as stream()
        try:
            response = client.get_object(
                Bucket=self.bucket, Key=self.prefix + ref.locator, Range=f"bytes=0-{MAX_BYTES}",
                **({"IfMatch": etag} if etag else {}))
            return cast(bytes, response["Body"].read(MAX_BYTES + 1))
        except ClientError as exc:
            code = _code(exc)
            if code in ("PreconditionFailed", "412"):
                raise AssetReadError("asset_changed") from None
            if code in ("NoSuchKey", "404"):
                raise AssetReadError("asset_vanished") from None
            if code in _DENIED:
                raise AssetReadError("permission_denied") from None
            raise AssetReadError("read_failed") from None
        except BotoCoreError:
            raise AssetReadError("read_failed") from None

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T116: an object past MAX_BYTES a block at a time, for the encrypted spool
        (jobs/files.py): one GET of the whole object, and only of the version listed (If-Match
        its ETag), so a replaced object fails (asset_changed) instead of mixing versions."""
        client = self.client()
        from botocore.exceptions import BotoCoreError, ClientError

        etag = ref.digest.split(":", 1)[0]
        try:
            response = client.get_object(Bucket=self.bucket, Key=self.prefix + ref.locator,
                                         **({"IfMatch": etag} if etag else {}))
            yield from response["Body"].iter_chunks(READ_BLOCK)
        except ClientError as exc:
            code = _code(exc)
            if code in ("PreconditionFailed", "412"):
                raise AssetReadError("asset_changed") from None
            if code in ("NoSuchKey", "404"):
                raise AssetReadError("asset_vanished") from None
            if code in _DENIED:
                raise AssetReadError("permission_denied") from None
            raise AssetReadError("read_failed") from None
        except BotoCoreError:
            raise AssetReadError("read_failed") from None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
