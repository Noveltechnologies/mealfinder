"""S3Storage against a real S3-compatible server (MinIO in CI and docker-compose).

Skipped unless MF_TEST_S3_ENDPOINT_URL is set. These prove what the in-memory fake can't:
that storage itself enforces the presigned policy, and that the bucket setup makes photos
public while uploads stay private.
"""

import os
import uuid
from collections.abc import Iterator

import httpx
import pytest

from app.core.settings import Settings
from app.core.storage import S3Storage, prepare_bucket
from tests.images import make_image

ENDPOINT = os.environ.get("MF_TEST_S3_ENDPOINT_URL", "")
MAX_BYTES = 5 * 1024 * 1024

pytestmark = pytest.mark.skipif(not ENDPOINT, reason="set MF_TEST_S3_ENDPOINT_URL")


@pytest.fixture(scope="module")
def storage() -> Iterator[S3Storage]:
    bucket = f"mf-test-{uuid.uuid4().hex[:8]}"
    settings = Settings(
        s3_endpoint_url=ENDPOINT,
        s3_public_endpoint_url=ENDPOINT,
        s3_public_base_url=f"{ENDPOINT}/{bucket}",
        s3_bucket=bucket,
    )
    prepare_bucket(settings)
    prepare_bucket(settings)  # idempotent
    yield S3Storage(settings)


async def _post(storage: S3Storage, key: str, data: bytes, content_type: str) -> httpx.Response:
    presigned = storage.presign_upload(
        key, content_type=content_type, max_bytes=MAX_BYTES, expires_in=60
    )
    async with httpx.AsyncClient() as http:
        return await http.post(
            presigned.url,
            data={**presigned.fields, "Content-Type": content_type},
            files={"file": ("photo", data, content_type)},
        )


async def test_presigned_upload_within_policy_is_stored(storage: S3Storage) -> None:
    key = f"uploads/{uuid.uuid4()}"
    data = make_image()
    response = await _post(storage, key, data, "image/jpeg")
    assert response.status_code == 204, response.text
    assert await storage.size(key) == len(data)
    assert await storage.get(key) == data
    await storage.delete(key)
    assert await storage.size(key) is None


async def test_storage_refuses_oversized_uploads(storage: S3Storage) -> None:
    key = f"uploads/{uuid.uuid4()}"
    response = await _post(storage, key, b"\0" * (MAX_BYTES + 1), "image/jpeg")
    assert response.status_code == 400
    assert "EntityTooLarge" in response.text
    assert await storage.size(key) is None


async def test_storage_refuses_a_content_type_other_than_the_signed_one(
    storage: S3Storage,
) -> None:
    key = f"uploads/{uuid.uuid4()}"
    presigned = storage.presign_upload(
        key, content_type="image/png", max_bytes=MAX_BYTES, expires_in=60
    )
    async with httpx.AsyncClient() as http:
        response = await http.post(
            presigned.url,
            data={**presigned.fields, "Content-Type": "text/html"},
            files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")},
        )
    assert response.status_code == 403
    assert await storage.size(key) is None


async def test_photos_are_public_and_uploads_private(storage: S3Storage) -> None:
    photo, staged = f"meals/{uuid.uuid4()}.webp", f"uploads/{uuid.uuid4()}"
    await storage.put(photo, b"webp-bytes", content_type="image/webp")
    await storage.put(staged, b"original", content_type="image/jpeg")

    async with httpx.AsyncClient() as http:
        public = await http.get(storage.public_url(photo))
        private = await http.get(storage.public_url(staged))
    assert public.status_code == 200
    assert public.content == b"webp-bytes"
    assert public.headers["content-type"] == "image/webp"
    assert private.status_code == 403
