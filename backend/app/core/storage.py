"""S3-compatible object storage: SeaweedFS locally and in CI, Cloudflare R2 (or any S3 API) in
production. Nothing outside this file knows which provider it is talking to.

Two buckets with different trust:

- `uploads` is private and untrusted. Browsers PUT originals into it with a presigned URL
  whose signature covers the content type and exact length, so storage refuses anything
  else. The API still re-checks both before decoding a byte. Objects expire after a day.
- `media` holds only files the API wrote itself (re-encoded photos) and is publicly readable.

Browsers never send files through the API, and secret keys never leave the backend: the
browser gets a short-lived signed URL and public media URLs, nothing else. Rows store object
*keys*, never URLs; URLs are built from keys when a response is rendered, so a bucket or CDN
can move freely.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Annotated, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi import Depends

from app.core.settings import Settings, get_settings

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client

log = logging.getLogger(__name__)

# Originals that were never processed are deleted by a lifecycle rule after this many days.
# Processing deletes them straight away; this is the backstop.
UPLOAD_EXPIRY_DAYS = 1


@dataclass(frozen=True)
class PresignedUpload:
    """How a browser uploads one file: `method` the raw file to `url` with `headers`."""

    url: str
    method: str
    headers: dict[str, str]


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    content_type: str


class Bucket(Protocol):
    def presign_upload(
        self, key: str, *, content_type: str, size: int, expires_in: int
    ) -> PresignedUpload:
        """A URL that accepts one PUT of exactly `size` bytes of `content_type`."""
        ...

    def presign_download(self, key: str, *, expires_in: int) -> str:
        """A short-lived URL for reading a private object."""
        ...

    async def info(self, key: str) -> ObjectInfo | None:
        """The object's size and stored content type, or None if there is no such object."""
        ...

    async def get(self, key: str) -> bytes: ...

    async def put(self, key: str, data: bytes, *, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    def public_url(self, key: str) -> str:
        """The object's permanent public URL. Only the media bucket has one."""
        ...


class ObjectStorage(Protocol):
    @property
    def uploads(self) -> Bucket: ...

    @property
    def media(self) -> Bucket: ...


def _client(settings: Settings, endpoint: str) -> "S3Client":
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


class S3Bucket:
    def __init__(
        self,
        client: "S3Client",
        presigner: "S3Client",
        name: str,
        public_base_url: str | None = None,
    ) -> None:
        self._client = client
        self._presigner = presigner
        self.name = name
        self._public_base = public_base_url.rstrip("/") if public_base_url else None

    def presign_upload(
        self, key: str, *, content_type: str, size: int, expires_in: int
    ) -> PresignedUpload:
        # Both become signed headers: a PUT with another type or length fails the signature.
        url = self._presigner.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self.name,
                "Key": key,
                "ContentType": content_type,
                "ContentLength": size,
            },
            ExpiresIn=expires_in,
        )
        # Browsers set Content-Length from the body themselves and refuse to have it set.
        return PresignedUpload(url=url, method="PUT", headers={"Content-Type": content_type})

    def presign_download(self, key: str, *, expires_in: int) -> str:
        return self._presigner.generate_presigned_url(
            "get_object", Params={"Bucket": self.name, "Key": key}, ExpiresIn=expires_in
        )

    async def info(self, key: str) -> ObjectInfo | None:
        try:
            head = await asyncio.to_thread(self._client.head_object, Bucket=self.name, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return ObjectInfo(size=head["ContentLength"], content_type=head.get("ContentType", ""))

    async def get(self, key: str) -> bytes:
        response = await asyncio.to_thread(self._client.get_object, Bucket=self.name, Key=key)
        return await asyncio.to_thread(response["Body"].read)

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.name,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self.name, Key=key)

    def public_url(self, key: str) -> str:
        if self._public_base is None:
            raise RuntimeError(f"bucket {self.name} is private; use presign_download")
        return f"{self._public_base}/{key}"


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self.client = _client(settings, settings.s3_endpoint_url)
        # Presigning is offline, so a client configured with the browser-facing endpoint can
        # sign URLs the browser can reach even when the API reaches storage by another name.
        presigner = _client(settings, settings.s3_public_endpoint_url)
        self._uploads = S3Bucket(self.client, presigner, settings.s3_uploads_bucket)
        self._media = S3Bucket(
            self.client, presigner, settings.s3_media_bucket, settings.s3_media_public_base_url
        )

    @property
    def uploads(self) -> S3Bucket:
        return self._uploads

    @property
    def media(self) -> S3Bucket:
        return self._media


def _wait_for_bucket(client: "S3Client", bucket: str, *, create: bool, deadline: float) -> None:
    while True:
        try:
            client.head_bucket(Bucket=bucket)
            return
        except ClientError as exc:
            starting = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500
            if starting and time.monotonic() < deadline:
                time.sleep(1)  # up, but its metadata store isn't yet
                continue
            if exc.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket"):
                raise
            if not create:
                raise RuntimeError(f"bucket {bucket} does not exist; create it first") from exc
            client.create_bucket(Bucket=bucket)
            log.info("created bucket %s", bucket)
            return
        except EndpointConnectionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def prepare_storage(settings: Settings, *, wait_seconds: int = 60) -> None:
    """Make the buckets ready: CORS and expiry on uploads and, where we manage the buckets,
    creating them and making media publicly readable.

    Idempotent; run on every deploy, next to the database migrations. Waits for storage to
    come up, since in docker-compose it may still be starting.

    With MF_S3_MANAGE_BUCKETS off (Cloudflare R2), the buckets and the media bucket's public
    access are set up once in the provider's dashboard: R2 has no bucket policies, and a
    bucket-scoped API token can't create buckets.
    """
    client = S3Storage(settings).client
    uploads, media = settings.s3_uploads_bucket, settings.s3_media_bucket
    manage = settings.s3_manage_buckets
    deadline = time.monotonic() + wait_seconds
    for bucket in (uploads, media):
        _wait_for_bucket(client, bucket, create=manage, deadline=deadline)

    # Browsers PUT straight into the uploads bucket, so it needs CORS for our origins.
    client.put_bucket_cors(
        Bucket=uploads,
        CORSConfiguration={
            "CORSRules": [
                {
                    "AllowedOrigins": settings.cors_origins,
                    "AllowedMethods": ["PUT"],
                    "AllowedHeaders": ["content-type"],
                    "MaxAgeSeconds": 3600,
                }
            ]
        },
    )
    client.put_bucket_lifecycle_configuration(
        Bucket=uploads,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": "expire-unprocessed-uploads",
                    "Status": "Enabled",
                    "Filter": {"Prefix": ""},
                    "Expiration": {"Days": UPLOAD_EXPIRY_DAYS},
                }
            ]
        },
    )
    if manage:
        public_read = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"AWS": ["*"]},
                    "Action": ["s3:GetObject"],
                    "Resource": [f"arn:aws:s3:::{media}/*"],
                }
            ],
        }
        client.put_bucket_policy(Bucket=media, Policy=json.dumps(public_read))
    log.info(
        "storage ready: %s private, expires after %sd; %s public",
        uploads,
        UPLOAD_EXPIRY_DAYS,
        media,
    )


@lru_cache
def _s3_storage() -> S3Storage:
    return S3Storage(get_settings())


def get_storage() -> ObjectStorage:
    return _s3_storage()


StorageDep = Annotated[ObjectStorage, Depends(get_storage)]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    prepare_storage(get_settings())
