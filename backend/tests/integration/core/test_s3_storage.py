"""S3Storage against a real S3-compatible server (SeaweedFS in CI and docker-compose).

Skipped unless MF_TEST_S3_ENDPOINT_URL is set. These prove what the in-memory fake can't:
that storage itself enforces the signed type and length, that the bucket setup makes media
public while uploads stay private, and that browsers from our origin (only) may upload.
"""

import os
import uuid
from collections.abc import Iterator

import httpx
import pytest

from app.core.settings import Settings
from app.core.storage import S3Storage, prepare_storage
from tests.images import make_image

ENDPOINT = os.environ.get("MF_TEST_S3_ENDPOINT_URL", "")
ORIGIN = "http://localhost:3000"

pytestmark = pytest.mark.skipif(not ENDPOINT, reason="set MF_TEST_S3_ENDPOINT_URL")


@pytest.fixture(scope="module")
def storage() -> Iterator[S3Storage]:
    run = uuid.uuid4().hex[:8]
    media = f"mf-test-media-{run}"
    settings = Settings(
        s3_endpoint_url=ENDPOINT,
        s3_public_endpoint_url=ENDPOINT,
        s3_uploads_bucket=f"mf-test-uploads-{run}",
        s3_media_bucket=media,
        s3_media_public_base_url=f"{ENDPOINT}/{media}",
        cors_origins=[ORIGIN],
    )
    prepare_storage(settings)
    prepare_storage(settings)  # idempotent
    yield S3Storage(settings)


async def _put(
    storage: S3Storage, key: str, data: bytes, *, signed_type: str, signed_size: int, **headers: str
) -> httpx.Response:
    presigned = storage.uploads.presign_upload(
        key, content_type=signed_type, size=signed_size, expires_in=60
    )
    assert presigned.method == "PUT"
    async with httpx.AsyncClient() as http:
        return await http.put(presigned.url, content=data, headers={**presigned.headers, **headers})


async def test_presigned_upload_within_signature_is_stored(storage: S3Storage) -> None:
    key = f"{uuid.uuid4()}/{uuid.uuid4()}"
    data = make_image()
    response = await _put(storage, key, data, signed_type="image/jpeg", signed_size=len(data))
    assert response.status_code == 200, response.text
    info = await storage.uploads.info(key)
    assert info is not None
    assert (info.size, info.content_type) == (len(data), "image/jpeg")
    assert await storage.uploads.get(key) == data
    await storage.uploads.delete(key)
    assert await storage.uploads.info(key) is None


async def test_storage_refuses_a_length_other_than_the_signed_one(storage: S3Storage) -> None:
    key = f"{uuid.uuid4()}/{uuid.uuid4()}"
    data = make_image()
    response = await _put(
        storage, key, data + b"\0" * 1024, signed_type="image/jpeg", signed_size=len(data)
    )
    assert response.status_code == 403
    assert await storage.uploads.info(key) is None


async def test_storage_refuses_a_content_type_other_than_the_signed_one(
    storage: S3Storage,
) -> None:
    key = f"{uuid.uuid4()}/{uuid.uuid4()}"
    data = b"<script>alert(1)</script>"
    response = await _put(
        storage,
        key,
        data,
        signed_type="image/png",
        signed_size=len(data),
        **{"Content-Type": "text/html"},
    )
    assert response.status_code == 403
    assert await storage.uploads.info(key) is None


async def test_media_is_public_and_uploads_private(storage: S3Storage) -> None:
    photo, original = f"meals/{uuid.uuid4()}.webp", f"{uuid.uuid4()}/{uuid.uuid4()}"
    await storage.media.put(photo, b"webp-bytes", content_type="image/webp")
    await storage.uploads.put(original, b"original", content_type="image/jpeg")

    async with httpx.AsyncClient() as http:
        public = await http.get(storage.media.public_url(photo))
        private = await http.get(f"{ENDPOINT}/{storage.uploads.name}/{original}")
        signed = await http.get(storage.uploads.presign_download(original, expires_in=60))
    assert public.status_code == 200
    assert public.content == b"webp-bytes"
    assert public.headers["content-type"] == "image/webp"
    assert private.status_code == 403
    # Private objects are readable only through a short-lived signed URL.
    assert signed.status_code == 200
    assert signed.content == b"original"
    with pytest.raises(RuntimeError):
        storage.uploads.public_url(original)


async def test_browsers_may_upload_from_our_origin_only(storage: S3Storage) -> None:
    url = f"{ENDPOINT}/{storage.uploads.name}/{uuid.uuid4()}"

    async def preflight(origin: str) -> httpx.Response:
        async with httpx.AsyncClient() as http:
            return await http.options(
                url,
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "PUT",
                    "Access-Control-Request-Headers": "content-type",
                },
            )

    ours = await preflight(ORIGIN)
    assert ours.status_code == 200
    assert ours.headers["access-control-allow-origin"] == ORIGIN
    assert "PUT" in ours.headers["access-control-allow-methods"]
    theirs = await preflight("https://evil.example")
    assert "access-control-allow-origin" not in theirs.headers
