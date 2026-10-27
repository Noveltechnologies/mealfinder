"""Meal photos: presigned upload, the re-encode job and its re-checks, and keys (not URLs)
stored. A photo is attached only once the job has written its media objects."""

import io
import uuid

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.modules.catalog.service as catalog
from app.core.outbox import OutboxEvent, dispatch_pending
from app.modules.catalog.models import Meal
from app.modules.catalog.service import MAX_PHOTOS, MAX_UPLOAD_BYTES, PHOTO_UPLOADED
from tests.fakes import MemoryStorage, Presigned
from tests.images import make_image
from tests.integration.catalog.helpers import (
    CATALOG,
    add_photo,
    approved_cook,
    create_listing,
    create_meal,
    problem_code,
    run_photo_jobs,
    start_upload,
    submit_upload,
    upload_key,
)
from tests.integration.conftest import SignIn

Sessionmaker = async_sessionmaker[AsyncSession]


async def _meal(client: AsyncClient, cook: dict[str, str], meal_id: str) -> dict[str, object]:
    meal: dict[str, object] = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    return meal


async def test_upload_is_pending_until_the_job_attaches_the_reencoded_photo(
    client: AsyncClient,
    sign_in: SignIn,
    storage: MemoryStorage,
    sessionmaker: Sessionmaker,
    session: AsyncSession,
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    original = make_image("PNG", size=(2400, 1200), with_gps=True)

    started = await start_upload(client, cook, meal_id, "image/png", len(original))
    assert started.status_code == 201
    body = started.json()
    assert (body["method"], body["headers"]) == ("PUT", {"Content-Type": "image/png"})
    assert (body["max_bytes"], body["expires_in"]) == (5 * 1024 * 1024, 600)
    # The URL is signed for the uploads bucket, this meal, this exact type and size.
    staged = upload_key(meal_id, body["upload_id"])
    assert storage.uploads.presigned[-1] == Presigned(staged, "image/png", len(original))

    storage.uploads.upload(staged, original, "image/png")
    response = await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": body["upload_id"]}, headers=cook
    )
    assert response.status_code == 202, response.text
    assert response.json()["photos"] == []
    assert response.json()["pending_photos"] == [
        {"id": body["upload_id"], "status": "pending", "error": None}
    ]
    assert not storage.media.objects  # nothing written yet, so nothing attached

    await run_photo_jobs(sessionmaker, storage)

    meal = await _meal(client, cook, meal_id)
    assert meal["pending_photos"] == []
    [photo] = meal["photos"]  # type: ignore[misc]
    assert photo["id"] == body["upload_id"]
    key = f"meals/{meal_id}/{photo['id']}.webp"
    thumb_key = f"meals/{meal_id}/{photo['id']}_thumb.webp"
    assert photo["url"] == f"https://media.test/{key}"
    assert photo["thumb_url"] == f"https://media.test/{thumb_key}"
    # The original, EXIF and all, is deleted as soon as the job succeeds.
    assert staged not in storage.uploads.objects

    full_bytes, full_type = storage.media.objects[key]
    full = Image.open(io.BytesIO(full_bytes))
    thumb = Image.open(io.BytesIO(storage.media.objects[thumb_key][0]))
    assert (full.format, full_type, full.size) == ("WEBP", "image/webp", (1600, 800))
    assert not full.getexif()
    assert thumb.size == (400, 200)

    # The row holds the key, never a URL.
    row = await session.scalar(select(Meal).where(Meal.id == uuid.UUID(meal_id)))
    assert row is not None
    assert row.photo_keys == [key]


async def test_the_job_runs_from_the_outbox(
    client: AsyncClient,
    sign_in: SignIn,
    storage: MemoryStorage,
    sessionmaker: Sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    submitted = await submit_upload(client, storage, cook, meal_id, make_image())
    upload_id = submitted.json()["pending_photos"][0]["id"]

    async with sessionmaker() as session:
        events = list(
            await session.scalars(select(OutboxEvent).where(OutboxEvent.topic == PHOTO_UPLOADED))
        )
        assert [e.payload for e in events] == [{"upload_id": upload_id}]
        monkeypatch.setattr(catalog, "get_sessionmaker", lambda: sessionmaker)
        monkeypatch.setattr(catalog, "get_storage", lambda: storage)
        assert await dispatch_pending(session) >= 1

    meal = await _meal(client, cook, meal_id)
    assert [p["id"] for p in meal["photos"]] == [upload_id]  # type: ignore[attr-defined]
    assert meal["pending_photos"] == []


@pytest.mark.parametrize(
    ("data", "stored_type", "error"),
    [
        # A valid JPEG padded past 5 MB, as if a client got around the signed length.
        (make_image() + b"\0" * MAX_UPLOAD_BYTES, "image/jpeg", "too_large"),
        # Stored with a type the URL would never have been signed for.
        (make_image(), "text/html", "unsupported_type"),
        # Bytes that aren't a JPEG/PNG/WebP, whatever type was declared.
        (b"<html>hello</html>", "image/jpeg", "invalid_image"),
        (make_image("GIF"), "image/jpeg", "invalid_image"),
        (b"%PDF-1.7 not really", "image/png", "invalid_image"),
    ],
    ids=["oversized", "html-type", "html-bytes", "gif", "pdf"],
)
async def test_the_job_rechecks_the_untrusted_original(
    client: AsyncClient,
    sign_in: SignIn,
    storage: MemoryStorage,
    sessionmaker: Sessionmaker,
    data: bytes,
    stored_type: str,
    error: str,
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    started = (await start_upload(client, cook, meal_id, "image/jpeg", 1000)).json()
    storage.uploads.upload(upload_key(meal_id, started["upload_id"]), data, stored_type)
    response = await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": started["upload_id"]}, headers=cook
    )
    assert response.status_code == 202

    await run_photo_jobs(sessionmaker, storage)

    meal = await _meal(client, cook, meal_id)
    assert meal["photos"] == []
    assert meal["pending_photos"] == [
        {"id": started["upload_id"], "status": "failed", "error": error}
    ]
    # Refused originals are deleted too, and nothing reached the public bucket.
    assert not storage.uploads.objects
    assert not storage.media.objects


async def test_declared_type_and_size_are_checked_before_signing(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)

    for ct in ("image/gif", "application/pdf", "text/html", "image/svg+xml"):
        assert (await start_upload(client, cook, meal_id, ct)).status_code == 422
    for size in (0, -1):
        assert (await start_upload(client, cook, meal_id, size=size)).status_code == 422
    response = await start_upload(client, cook, meal_id, size=MAX_UPLOAD_BYTES + 1)
    assert response.status_code == 422
    assert problem_code(response) == "too_large"
    assert storage.uploads.presigned == []


async def test_upload_ids_are_bound_to_their_meal_and_submitted_once(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    first = await create_meal(client, cook)
    second = await create_meal(client, cook, name="Second meal")

    body = (await start_upload(client, cook, first)).json()
    storage.uploads.upload(upload_key(first, body["upload_id"]), make_image())
    # Submitting it against another meal finds nothing, as does an id never issued, or one
    # whose file was never uploaded.
    never_uploaded = (await start_upload(client, cook, first)).json()["upload_id"]
    for meal_id, upload_id in (
        (second, body["upload_id"]),
        (first, str(uuid.uuid4())),
        (first, never_uploaded),
    ):
        response = await client.post(
            f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": upload_id}, headers=cook
        )
        assert response.status_code == 404
        assert problem_code(response) == "upload_not_found"

    url = f"{CATALOG}/meals/{first}/photos"
    assert (
        await client.post(url, json={"upload_id": body["upload_id"]}, headers=cook)
    ).status_code == 202
    again = await client.post(url, json={"upload_id": body["upload_id"]}, headers=cook)
    assert again.status_code == 409
    assert problem_code(again) == "upload_already_submitted"
    # The first meal's upload, now pending, is still not visible from the second meal.
    response = await client.post(
        f"{CATALOG}/meals/{second}/photos", json={"upload_id": body["upload_id"]}, headers=cook
    )
    assert response.status_code == 404


async def test_a_listing_cannot_go_active_while_a_photo_is_pending(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage, sessionmaker: Sessionmaker
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    listing_id = await create_listing(client, cook, meal_id)  # a draft is fine
    assert (await submit_upload(client, storage, cook, meal_id, make_image())).status_code == 202

    response = await client.post(f"{CATALOG}/listings/{listing_id}/activate", headers=cook)
    assert response.status_code == 409
    assert problem_code(response) == "photo_processing"

    # Nor straight away, on a new listing for another meal with a pending photo.
    other = await create_meal(client, cook, name="Other meal")
    await submit_upload(client, storage, cook, other, make_image())
    response = await client.post(
        f"{CATALOG}/listings", json={"meal_id": other, "activate": True}, headers=cook
    )
    assert response.status_code == 409
    assert problem_code(response) == "photo_processing"

    await run_photo_jobs(sessionmaker, storage)

    response = await client.post(f"{CATALOG}/listings/{listing_id}/activate", headers=cook)
    assert response.status_code == 200
    assert response.json()["status"] == "active"


async def test_a_failed_photo_does_not_block_activation(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage, sessionmaker: Sessionmaker
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    listing_id = await create_listing(client, cook, meal_id)
    await submit_upload(client, storage, cook, meal_id, b"not an image")
    await run_photo_jobs(sessionmaker, storage)

    response = await client.post(f"{CATALOG}/listings/{listing_id}/activate", headers=cook)
    assert response.status_code == 200


async def test_dismissing_a_pending_upload(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage, sessionmaker: Sessionmaker
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    submitted = await submit_upload(client, storage, cook, meal_id, make_image())
    upload_id = submitted.json()["pending_photos"][0]["id"]

    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/{upload_id}", headers=cook)
    assert response.status_code == 200
    assert response.json()["pending_photos"] == []
    assert not storage.uploads.objects

    # A job that was already queued finds nothing to do and attaches nothing.
    await catalog.process_photo_upload(sessionmaker, storage, uuid.UUID(upload_id))
    assert (await _meal(client, cook, meal_id))["photos"] == []
    assert not storage.media.objects


async def test_dismissed_while_processing_leaves_no_orphans(
    client: AsyncClient,
    sign_in: SignIn,
    storage: MemoryStorage,
    sessionmaker: Sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    submitted = await submit_upload(client, storage, cook, meal_id, make_image())
    upload_id = submitted.json()["pending_photos"][0]["id"]

    # The cook dismisses the photo while the job is re-encoding it.
    reencode = catalog._verified_reencode

    async def dismissed_meanwhile(s: MemoryStorage, key: str):  # type: ignore[no-untyped-def]
        encoded = await reencode(s, key)
        url = f"{CATALOG}/meals/{meal_id}/photos/{upload_id}"
        assert (await client.delete(url, headers=cook)).status_code == 200
        return encoded

    monkeypatch.setattr(catalog, "_verified_reencode", dismissed_meanwhile)
    await catalog.process_photo_upload(sessionmaker, storage, uuid.UUID(upload_id))

    meal = await _meal(client, cook, meal_id)
    assert (meal["photos"], meal["pending_photos"]) == ([], [])
    assert not storage.media.objects
    assert not storage.uploads.objects


async def test_photo_limit_counts_pending_photos_and_delete(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage, sessionmaker: Sessionmaker
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id = await create_meal(client, cook)
    for _ in range(MAX_PHOTOS - 1):
        await add_photo(client, storage, sessionmaker, cook, meal_id)
    await submit_upload(client, storage, cook, meal_id, make_image())  # the fifth, pending
    response = await start_upload(client, cook, meal_id)
    assert response.status_code == 409
    assert problem_code(response) == "too_many_photos"

    await run_photo_jobs(sessionmaker, storage)
    meal = await _meal(client, cook, meal_id)
    assert len(meal["photos"]) == MAX_PHOTOS  # type: ignore[arg-type]

    gone = meal["photos"][0]["id"]  # type: ignore[index]
    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/{gone}", headers=cook)
    assert response.status_code == 200
    assert gone not in [p["id"] for p in response.json()["photos"]]
    assert not [k for k in storage.media.objects if gone in k]  # full and thumbnail deleted
    assert (await start_upload(client, cook, meal_id)).status_code == 201

    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/{gone}", headers=cook)
    assert response.status_code == 404
    response = await client.delete(f"{CATALOG}/meals/{meal_id}/photos/not-a-uuid", headers=cook)
    assert response.status_code == 404
