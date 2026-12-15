"""S3-compatible adapter for Cloudflare R2 (boto3, pinned; ADR 0009).

Uploads use presigned PUT URLs whose signature covers Content-Type and Content-Length, so the
client must send exactly the declared type and size. The worker still re-checks size and content.
Checksum headers are only sent when required: newer boto3 defaults add checksums that
S3-compatible services may not accept.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from phimai.core.config import Settings
from phimai.core.errors import ConfigurationError
from phimai.storage.ports import ObjectInfo, ObjectTooLargeError, SignedRequest, is_valid_key

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

_NOT_FOUND = {"404", "NoSuchKey", "NotFound"}


def _ascii_filename(filename: str) -> str:
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "._-") else "_" for c in filename)
    return safe[:100] or "download"


class S3ObjectStore:
    def __init__(self, client: S3Client, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> S3ObjectStore:
        if (
            settings.storage_endpoint_url is None
            or settings.storage_bucket is None
            or settings.storage_access_key_id is None
            or settings.storage_secret_access_key is None
        ):
            raise ConfigurationError("object storage is not configured")
        client = boto3.client(
            "s3",
            endpoint_url=settings.storage_endpoint_url,
            region_name=settings.storage_region,
            aws_access_key_id=settings.storage_access_key_id.get_secret_value(),
            aws_secret_access_key=settings.storage_secret_access_key.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=30,
                retries={"max_attempts": 3, "mode": "standard"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                s3={"addressing_style": "path"},
            ),
        )
        return cls(client, settings.storage_bucket)

    @staticmethod
    def _check(key: str) -> None:
        if not is_valid_key(key):
            raise ValueError("object key outside the allowed layout")

    def presign_upload(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> SignedRequest:
        self._check(key)
        url = self._client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ContentType": content_type,
                "ContentLength": size_bytes,
            },
            ExpiresIn=ttl_seconds,
            HttpMethod="PUT",
        )
        return SignedRequest(
            method="PUT",
            url=url,
            headers={"Content-Type": content_type},
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )

    def presign_download(
        self, key: str, *, filename: str, content_type: str, ttl_seconds: int
    ) -> SignedRequest:
        self._check(key)
        disposition = (
            f'attachment; filename="{_ascii_filename(filename)}"; '
            f"filename*=UTF-8''{quote(filename[:200], safe='')}"
        )
        url = self._client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": disposition,
                "ResponseContentType": content_type,
                "ResponseCacheControl": "private, no-store",
            },
            ExpiresIn=ttl_seconds,
            HttpMethod="GET",
        )
        return SignedRequest(
            method="GET",
            url=url,
            headers={},
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )

    def head(self, key: str) -> ObjectInfo | None:
        self._check(key)
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _NOT_FOUND:
                return None
            raise
        return ObjectInfo(
            size_bytes=int(response["ContentLength"]), content_type=response.get("ContentType")
        )

    def read(self, key: str, *, max_bytes: int) -> bytes:
        self._check(key)
        # Range request: never download more than max_bytes + 1, whatever was stored.
        response = self._client.get_object(
            Bucket=self._bucket, Key=key, Range=f"bytes=0-{max_bytes}"
        )
        body = response["Body"]
        try:
            data = body.read(max_bytes + 1)
        finally:
            body.close()
        if len(data) > max_bytes:
            raise ObjectTooLargeError(key)
        return data

    def write(self, key: str, data: bytes, *, content_type: str) -> None:
        self._check(key)
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)

    def delete(self, key: str) -> None:
        self._check(key)
        self._client.delete_object(Bucket=self._bucket, Key=key)
