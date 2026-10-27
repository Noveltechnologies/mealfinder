import uuid
from typing import Any

from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.auth import Role
from app.modules.catalog.models import MealPhotoUpload, PhotoUploadStatus
from app.modules.catalog.service import process_photo_upload
from tests.fakes import MemoryStorage
from tests.images import make_image
from tests.integration.conftest import SignIn
from tests.integration.cooks.helpers import add_address, apply, decide

CATALOG = "/api/v1/catalog"
MEALS = "/api/v1/meals"

MEAL: dict[str, Any] = {
    "name": "Gongura mutton",
    "description": "Slow-cooked mutton with sorrel leaves",
    "cuisine": "andhra",
    "diet": "non_veg",
    "allergens": ["mustard"],
    "price": "249.00",
}


async def approved_cook(
    client: AsyncClient, sign_in: SignIn, phone: str, name: str = "Amma's Kitchen"
) -> tuple[dict[str, str], str]:
    """Sign a cook in, apply, add an address and have an admin approve them."""
    # One admin per cook: signing the same number in twice would hit the OTP resend limit.
    admin = await sign_in(f"+9197{phone[-8:]}", Role.ADMIN)
    cook = await sign_in(phone)
    cook_id = await apply(client, cook, name)
    await add_address(client, cook)
    await decide(client, admin, cook_id, "approve")
    return cook, cook_id


async def create_meal(client: AsyncClient, cook: dict[str, str], **overrides: Any) -> str:
    response = await client.post(f"{CATALOG}/meals", json={**MEAL, **overrides}, headers=cook)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def create_listing(
    client: AsyncClient, cook: dict[str, str], meal_id: str, *, activate: bool = False
) -> str:
    response = await client.post(
        f"{CATALOG}/listings", json={"meal_id": meal_id, "activate": activate}, headers=cook
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def listed_meal(
    client: AsyncClient, cook: dict[str, str], *, activate: bool = True, **overrides: Any
) -> tuple[str, str]:
    """A new meal with a listing (active by default). Returns (meal_id, listing_id)."""
    meal_id = await create_meal(client, cook, **overrides)
    return meal_id, await create_listing(client, cook, meal_id, activate=activate)


async def start_upload(
    client: AsyncClient,
    cook: dict[str, str],
    meal_id: str,
    ct: str = "image/jpeg",
    size: int = 1000,
) -> Response:
    return await client.post(
        f"{CATALOG}/meals/{meal_id}/photos/uploads",
        json={"content_type": ct, "size_bytes": size},
        headers=cook,
    )


async def submit_upload(
    client: AsyncClient,
    storage: MemoryStorage,
    cook: dict[str, str],
    meal_id: str,
    data: bytes,
    ct: str = "image/jpeg",
) -> Response:
    """Presign, "upload" the bytes as the browser would, and submit. The job hasn't run."""
    started = await start_upload(client, cook, meal_id, ct, len(data))
    assert started.status_code == 201, started.text
    body = started.json()
    storage.uploads.upload(f"{meal_id}/{body['upload_id']}", data, ct)
    return await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": body["upload_id"]}, headers=cook
    )


async def run_photo_jobs(
    sessionmaker: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    """Run the re-encode job for every pending upload, as the worker would."""
    async with sessionmaker() as session:
        pending = list(
            await session.scalars(
                select(MealPhotoUpload.id).where(
                    MealPhotoUpload.status == PhotoUploadStatus.PENDING.value
                )
            )
        )
    for upload_id in pending:
        await process_photo_upload(sessionmaker, storage, upload_id)


async def add_photo(
    client: AsyncClient,
    storage: MemoryStorage,
    sessionmaker: async_sessionmaker[AsyncSession],
    cook: dict[str, str],
    meal_id: str,
    data: bytes | None = None,
    ct: str = "image/jpeg",
) -> dict[str, Any]:
    """The whole flow, job included. Returns the meal as the cook then sees it."""
    submitted = await submit_upload(client, storage, cook, meal_id, data or make_image(), ct)
    assert submitted.status_code == 202, submitted.text
    await run_photo_jobs(sessionmaker, storage)
    meal: dict[str, Any] = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    return meal


def upload_key(meal_id: str, upload_id: str | uuid.UUID) -> str:
    return f"{meal_id}/{upload_id}"


def problem_code(response: Any) -> str:
    return str(response.json()["type"]).rsplit("/", 1)[-1]
