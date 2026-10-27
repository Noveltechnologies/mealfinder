"""S3-compatible object storage (MinIO locally, any S3 API in production).

Browsers never send files through the API. They upload straight to storage with a presigned
POST, whose policy makes storage itself refuse the wrong size or content type. The API then
reads the object back to check and re-encode it. Rows store object *keys*, never URLs; URLs
are built from keys when a response is rendered, so the bucket or CDN can move freely.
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

# Uploads that were never finished are deleted after this many days.
STAGING_PREFIX = "uploads/"
STAGING_DAYS = 1
# Re-encoded photos: the only part of the bucket anyone may read without credentials.
PUBLIC_PREFIX = "meals/"


@dataclass(frozen=True)
class PresignedUpload:
    """Where and how a browser uploads one file: POST `fields` plus the file to `url`."""

    url: str
    fields: dict[str, str]


class ObjectStorage(Protocol):
    def presign_upload(
        self, key: str, *, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedUpload: ...

    async def size(self, key: str) -> int | None:
        """The object's size in bytes, or None if there is no such object."""
        ...

    async def get(self, key: str) -> bytes: ...

    async def put(self, key: str, data: bytes, *, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    def public_url(self, key: str) -> str: ...


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        def client(endpoint: str) -> "S3Client":
            return boto3.client(
                "s3",
                endpoint_url=endpoint,
                region_name=settings.s3_region,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
                config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
            )

        self._client = client(settings.s3_endpoint_url)
        # Presigning is offline, so a client configured with the browser-facing endpoint can
        # sign URLs the browser can reach even when the API reaches storage by another name.
        self._presigner = client(settings.s3_public_endpoint_url)
        self._bucket = settings.s3_bucket
        self._public_base = settings.s3_public_base_url.rstrip("/")

    def presign_upload(
        self, key: str, *, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedUpload:
        post = self._presigner.generate_presigned_post(
            Bucket=self._bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=expires_in,
        )
        return PresignedUpload(url=post["url"], fields=dict(post["fields"]))

    async def size(self, key: str) -> int | None:
        try:
            head = await asyncio.to_thread(self._client.head_object, Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return head["ContentLength"]

    async def get(self, key: str) -> bytes:
        response = await asyncio.to_thread(self._client.get_object, Bucket=self._bucket, Key=key)
        return await asyncio.to_thread(response["Body"].read)

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)

    def public_url(self, key: str) -> str:
        return f"{self._public_base}/{key}"


def prepare_bucket(settings: Settings, *, wait_seconds: int = 60) -> None:
    """Create the media bucket if needed and (re)apply its access policy and lifecycle.

    Idempotent; run on every deploy, next to the database migrations. Waits for storage to
    come up, since in docker-compose it may still be starting.
    """
    client = S3Storage(settings)._client
    bucket = settings.s3_bucket
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            client.head_bucket(Bucket=bucket)
            break
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket"):
                raise
            client.create_bucket(Bucket=bucket)
            log.info("created bucket %s", bucket)
            break
        except EndpointConnectionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)

    public_read = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": ["*"]},
                "Action": ["s3:GetObject"],
                "Resource": [f"arn:aws:s3:::{bucket}/{PUBLIC_PREFIX}*"],
            }
        ],
    }
    client.put_bucket_policy(Bucket=bucket, Policy=json.dumps(public_read))
    client.put_bucket_lifecycle_configuration(
        Bucket=bucket,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": "expire-unfinished-uploads",
                    "Status": "Enabled",
                    "Filter": {"Prefix": STAGING_PREFIX},
                    "Expiration": {"Days": STAGING_DAYS},
                }
            ]
        },
    )
    log.info("bucket %s ready: %s public, %s expires", bucket, PUBLIC_PREFIX, STAGING_PREFIX)


@lru_cache
def _s3_storage() -> S3Storage:
    return S3Storage(get_settings())


def get_storage() -> ObjectStorage:
    return _s3_storage()


StorageDep = Annotated[ObjectStorage, Depends(get_storage)]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    prepare_bucket(get_settings())
