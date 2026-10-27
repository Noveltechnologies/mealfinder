from typing import Any

from httpx import AsyncClient

from app.core.auth import Role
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


def problem_code(response: Any) -> str:
    return str(response.json()["type"]).rsplit("/", 1)[-1]
