"""Meal photos: presigned upload, server-side checks, re-encoding, and keys (not URLs) stored."""

import io
import uuid

from httpx import AsyncClient, Response
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import Meal
from app.modules.catalog.service import MAX_PHOTOS, MAX_UPLOAD_BYTES
from tests.fakes import MemoryStorage
from tests.images import make_image
from tests.integration.catalog.helpers import CATALOG, approved_cook, create_meal, problem_code
from tests.integration.conftest import SignIn


async def _start(
    client: AsyncClient, cook: dict[str, str], meal_id: str, ct: str = "image/jpeg"
) -> Response:
    return await client.post(
        f"{CATALOG}/meals/{meal_id}/photos/uploads", json={"content_type": ct}, headers=cook
    )


async def _upload(
    client: AsyncClient,
    storage: MemoryStorage,
    cook: dict[str, str],
    meal_id: str,
    data: bytes,
    ct: str = "image/jpeg",
) -> Response:
    """Play the whole flow: presign, "upload" the bytes, finish."""
    started = await _start(client, cook, meal_id, ct)
    assert started.status_code == 201, started.text
    body = started.json()
    storage.upload(body["fields"]["key"], data, ct)
    return await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": body["upload_id"]}, headers=cook
    )


async def test_upload_reencodes_and_stores_keys_not_urls(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage, session: AsyncSession
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)

    started = await _start(client, cook, meal_id, "image/png")
    assert started.status_code == 201
    body = started.json()
    staged = body["fields"]["key"]
    assert staged == f"uploads/{meal_id}/{body['upload_id']}"
    assert (body["max_bytes"], body["expires_in"]) == (5 * 1024 * 1024, 600)
    # Storage is asked to enforce the size limit and the declared type itself.
    assert storage.presigned[-1].max_bytes == MAX_UPLOAD_BYTES
    assert storage.presigned[-1].content_type == "image/png"

    storage.upload(staged, make_image("PNG", size=(2400, 1200), with_gps=True), "image/png")
    response = await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": body["upload_id"]}, headers=cook
    )
    assert response.status_code == 200, response.text
    [photo] = response.json()["photos"]

    key = f"meals/{meal_id}/{photo['id']}.webp"
    thumb_key = f"meals/{meal_id}/{photo['id']}_thumb.webp"
    assert photo["url"] == f"https://media.test/{key}"
    assert photo["thumb_url"] == f"https://media.test/{thumb_key}"
    assert staged not in storage.objects  # the original, EXIF and all, is gone

    full_bytes, full_type = storage.objects[key]
    full = Image.open(io.BytesIO(full_bytes))
    thumb = Image.open(io.BytesIO(storage.objects[thumb_key][0]))
    assert (full.format, full_type, full.size) == ("WEBP", "image/webp", (1600, 800))
    assert not full.getexif()
    assert thumb.size == (400, 200)

    # The row holds the key, never a URL.
    meal = await session.scalar(select(Meal).where(Meal.id == uuid.UUID(meal_id)))
    assert meal is not None
    assert meal.photo_keys == [key]


async def test_oversized_upload_is_refused_and_discarded(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    # A valid JPEG padded past 5 MB, as if a client ignored the presigned policy.
    oversized = make_image() + b"\0" * MAX_UPLOAD_BYTES

    response = await _upload(client, storage, cook, meal_id, oversized)

    assert response.status_code == 422
    assert problem_code(response) == "too_large"
    assert not [k for k in storage.objects if k.startswith("uploads/")]
    meal = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    assert meal["photos"] == []


async def test_non_images_are_refused(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)

    # Declaring a non-image type is refused before any upload URL is issued.
    for ct in ("image/gif", "application/pdf", "text/html", "image/svg+xml"):
        assert (await _start(client, cook, meal_id, ct)).status_code == 422

    # Bytes that aren't a JPEG/PNG/WebP are refused whatever type was declared.
    for data in (b"<html>hello</html>", make_image("GIF"), b"%PDF-1.7 not really"):
        response = await _upload(client, storage, cook, meal_id, data, "image/jpeg")
        assert response.status_code == 422
        assert problem_code(response) == "invalid_image"

    assert not [k for k in storage.objects if k.startswith("uploads/")]
    assert not storage.objects
    meal = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    assert meal["photos"] == []


async def test_upload_ids_are_bound_to_their_meal(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    first = await create_meal(client, cook)
    second = await create_meal(client, cook, name="Second meal")

    body = (await _start(client, cook, first)).json()
    storage.upload(body["fields"]["key"], make_image())
    # Finishing it against another meal finds nothing, as does an id never issued.
    for meal_id, upload_id in ((second, body["upload_id"]), (first, str(uuid.uuid4()))):
        response = await client.post(
            f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": upload_id}, headers=cook
        )
        assert response.status_code == 404
        assert problem_code(response) == "upload_not_found"


async def test_photo_limit_and_delete(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    for _ in range(MAX_PHOTOS):
        assert (await _upload(client, storage, cook, meal_id, make_image())).status_code == 200
    response = await _start(client, cook, meal_id)
    assert response.status_code == 409
    assert problem_code(response) == "too_many_photos"

    meal = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    gone = meal["photos"][0]["id"]
    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/{gone}", headers=cook)
    assert response.status_code == 200
    assert gone not in [p["id"] for p in response.json()["photos"]]
    assert not [k for k in storage.objects if gone in k]  # full and thumbnail deleted
    assert (await _start(client, cook, meal_id)).status_code == 201

    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/{gone}", headers=cook)
    assert response.status_code == 404
